"""SPRING (Wyckoff spring on RSI supply/demand zones), per timeframe and RSI setting:
  A = the box of an earlier RSI-oversold run (demand zone, the last box of that run).
  Price later CLOSES below A's bottom (A breaks), and a new oversold run makes a new demand box B whose bottom is under A's bottom.
  While B is the current box, the first close above B's top (price is back above the new box, next to the broken support) -> buy at that close.
  Stop: close below B bottom -2%.  Target +10% at the high, else day-120 close (exits checked from the next day). One signal per run.
  A must have formed at most AGE[tf] trading days before B.
For comparison, PLAIN = the same entry (first close above the top, stop B bottom -2%) on demand boxes that were NOT preceded by a broken demand box.
Controls: same stock 3 random days (ctrl), same date 3 other stocks (ctrl_date), same stop distance.
  python sd_spring.py kr|us  -> data/spr_<mk>.parquet"""
import sys, numpy as np, pandas as pd
from multiprocessing import Pool
sys.path.insert(0, 'tracker')
from sd_live import zones, SETS, AGE
COST = {'kr': 0.30, 'us': 0.10}

def trade(h, c, t, px, stop):
    for j in range(t, min(len(c), t + 121)):
        if c[j] < stop: return c[j] / px - 1, 'stop', j - t + 1
        if h[j] >= px * 1.10 and not (j == t and c[j] < px): return 0.10, 'target', j - t + 1
    if t + 120 < len(c): return c[t + 120] / px - 1, 'time', 121
    return np.nan, 'open', len(c) - t

def signals(df, tf, ln, N):
    """yields (setup, t, px, stop, a_date, b_date, a_bottom, b_bottom, b_top)"""
    d = df.index; c = df.Close.values; n = len(df)
    zs = zones(df, tf, ln, N)
    if not zs: return
    run = np.cumsum([1 if z[4] else 0 for z in zs])               # run id of each box
    last = [k + 1 == len(zs) or zs[k + 1][4] for k in range(len(zs))]
    st_of = [d.searchsorted(z[1], side='right') for z in zs]
    done = set()
    for k, (kind, when, zb, zt, first) in enumerate(zs):
        if kind != 'D' or run[k] in done: continue
        st = st_of[k]
        if st >= n: continue
        end = min(n, st + AGE[tf], d.searchsorted(zs[k + 1][1], side='left') if k + 1 < len(zs) else n)
        # previous run's last box
        j0 = k
        while j0 > 0 and run[j0 - 1] == run[k]: j0 -= 1
        a = j0 - 1
        spring = False
        if a >= 0 and last[a] and zs[a][0] == 'D' and st_of[a] >= st - AGE[tf]:
            ab = zs[a][2]
            seg = c[st_of[a]:st]          # closes from A's start to B's formation bar
            spring = bool(len(seg) and (seg < ab).any() and zb < ab)   # A broke, and B sits lower than A's bottom
        L = zt   # back above the new box's top (the line that lines up with A's bottom on the chart)
        stop = zb * 0.98
        cc = c[st:end]
        if not len(cc): continue
        brk = np.nonzero(cc < stop)[0]; lim = brk[0] if len(brk) else len(cc)
        up = np.nonzero(cc[:lim] > L)[0]
        if not len(up): continue
        t = st + up[0]; done.add(run[k])
        yield ('SPRING' if spring else 'PLAIN', t, c[t], stop, zs[a][1] if spring else None, when, zs[a][2] if spring else None, zb, zt)

def run_stock(args):
    code, df, mk = args
    rng = np.random.default_rng(abs(hash(code)) % 2**32)
    d = df.index; h, c = df.High.values, df.Close.values; n = len(df)
    rows = []
    for tf in 'DWM':
        for ln, N in SETS:
            for su, t, px, sp, ad, bd, ab, bb, bt in signals(df, tf, ln, N):
                if t + 1 >= n: continue
                ret, how, days = trade(h, c, t + 1, px, sp)
                sd = sp / px - 1; cr = []
                for _ in range(3):
                    tt = int(rng.integers(30, max(31, n - 122)))
                    r_, _h, _d = trade(h, c, tt + 1, c[tt], c[tt] * (1 + sd)); cr.append(r_)
                rows.append(dict(code=code, market=mk, setup=su, tf=tf, rsi_len=ln, date=d[t], a_date=ad, zone_date=bd, a_bottom=ab,
                                 b_bottom=bb, b_top=bt, px=px, stop_dist=sd * 100, how=how, days=days,
                                 ret=ret * 100 - COST[mk], ctrl=np.nanmean(cr) * 100 - COST[mk]))
    return rows

def clean(df, limit):
    r = df.Close.pct_change().abs(); bad = r[r > limit]
    return df[df.index >= bad.index[-1]] if len(bad) else df

def main(mk):
    px = pd.read_parquet(f'data/{mk}.parquet')
    if mk == 'us': px = px.drop('^GSPC', level=0)
    jobs, P = [], {}
    for code, df in px.groupby(level=0):
        df = df.droplevel(0).sort_index(); df = df[(df.Close > 0) & (df.Low > 0)]
        if mk == 'kr': df = clean(df[df.index >= '2014-09-01'], 0.35)
        if len(df) < 400: continue
        jobs.append((code, df, mk)); P[code] = df
    rows = []
    with Pool(2) as p:
        for r in p.imap_unordered(run_stock, jobs, chunksize=8): rows += r
    out = pd.DataFrame(rows)
    rng = np.random.default_rng(7); codes = list(P); dc = []
    for r in out.itertuples():
        v = []
        for _ in range(12):
            if len(v) == 3: break
            o = codes[rng.integers(len(codes))]
            if o == r.code: continue
            df = P[o]; t = df.index.searchsorted(r.date)
            if t >= len(df) or df.index[t] != r.date or t + 1 >= len(df): continue
            c0 = df.Close.values[t]
            x, how, _ = trade(df.High.values, df.Close.values, t + 1, c0, c0 * (1 + r.stop_dist / 100))
            if how != 'open': v.append(x)
        dc.append(np.mean(v) * 100 - COST[mk] if v else np.nan)
    out['ctrl_date'] = dc
    out.to_parquet(f'data/spr_{mk}.parquet'); print(mk, len(out), out.setup.value_counts().to_dict())

if __name__ == '__main__':
    main(sys.argv[1])
