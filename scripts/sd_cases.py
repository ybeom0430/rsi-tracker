"""Per-stock case charts for the TradingView RSI supply/demand zones ("종목 차트로 보기" on the site).
For every stock: the last ~3 years of daily bars, every zone (RSI 7/14/21/28 x daily/weekly/monthly) that was usable in that
window, and every buy signal of the five setups in it with its outcome, using exactly the backtest rules (sd.py, sd_break.py):
  target +10% at the high, stop on a close below the stop line (the stop wins ties), else exit at the close of day 120.
  NOW / ENTER / BREAK buy at a close, so exits are checked from the next day; RETEST / FLIP buy during the day.
Each signal also gets 3 random days of the same stock (bought at the close, same stop distance, same exits) as a control,
so the page can show whether the signals did better than buying the same stock on any day.
  write(px, names, mk, outdir)  ->  outdir/<mk>/<code>.json and outdir/<mk>_index.json"""
import json, os
import numpy as np, pandas as pd
from sd_live import zones, AGE, SETS

YEARS = 3
COST = {'kr': 0.30, 'kq': 0.30, 'us': 0.10}

def trade(h, c, t, px, stop):
    for j in range(t, min(len(c), t + 121)):
        if c[j] < stop: return c[j] / px - 1, 'stop', j
        if h[j] >= px * 1.10 and not (j == t and c[j] < px): return 0.10, 'target', j
    if t + 120 < len(c): return c[t + 120] / px - 1, 'time', t + 120
    return c[-1] / px - 1, 'open', len(c) - 1

def stock(df, mk, code):
    df = df[(df.Close > 0) & (df.Low > 0)]
    d = df.index; o, h, l, c = (df[k].values for k in ['Open', 'High', 'Low', 'Close']); n = len(df)
    w0 = d.searchsorted(d[-1] - pd.DateOffset(years=YEARS))
    if n - w0 < 60: return None
    rng = np.random.default_rng(int.from_bytes(code.encode()[:8].ljust(8, b'0'), 'little') % 2**32)
    zl, tl = [], []
    for tf in 'DWM':
        for ln, N in SETS:
            zs = zones(df, tf, ln, N)
            for k, (kind, when, zb, zt, first) in enumerate(zs):
                st = d.searchsorted(when, side='right')
                nxt = d.searchsorted(zs[k + 1][1], side='left') if k + 1 < len(zs) else n
                end = min(n, st + AGE[tf], nxt)
                stop = zb * 0.98
                cc, ll = (c[st:end], l[st:end]) if st < end else (c[:0], l[:0])
                broke = np.nonzero(cc < stop)[0]; lim = broke[0] if len(broke) else len(cc)
                zend = st + lim   # last usable day + 1 (stop close, replacement, age or today)
                if zend <= w0 and st - 1 < w0: continue
                zi = len(zl)
                zl.append([tf, ln, kind, int(max(st - 1, w0) - w0), int(max(zend - 1, st - 1, w0) - w0), round(float(zb), 4), round(float(zt), 4),
                           pd.Timestamp(when).strftime('%Y-%m-%d'), int(zend >= n and lim == len(cc))])
                sig = []   # (setup, t, px, stop, first day the exit is checked)
                if kind == 'D' and first and st - 1 >= w0 and c[st - 1] > stop:
                    sig.append(('NOW', st - 1, c[st - 1], stop, st))
                if len(cc):
                    prev_out = np.r_[not (zb <= c[st - 1] <= zt), ~((cc[:-1] >= zb) & (cc[:-1] <= zt))]
                    ins = np.nonzero((cc >= zb) & (cc <= zt) & prev_out)[0]
                    if len(ins) and c[st + ins[0]] > stop:
                        t = st + ins[0]; sig.append(('ENTER', t, c[t], stop, t + 1))
                above = np.nonzero(cc[:lim] > zt)[0]
                if kind == 'D' and len(above):   # SPRING: box formed under the broken bottom of the previous run's demand box
                    j0 = k
                    while j0 > 0 and not zs[j0][4]: j0 -= 1
                    a = j0 - 1
                    if a >= 0 and zs[a][0] == 'D':
                        sa = d.searchsorted(zs[a][1], side='right'); ab = zs[a][2]
                        if sa >= st - AGE[tf] and zb < ab and (c[sa:st] < ab).any():
                            t = st + above[0]; sig.append(('SPRING', t, c[t], stop, t + 1))
                if len(above):
                    t = st + above[0]; sig.append(('BREAK', t, c[t], zt * 0.98, t + 1))
                    touch = np.nonzero(ll[above[0] + 1:lim] <= zt)[0]
                    if len(touch):
                        t = st + above[0] + 1 + touch[0]; px = min(o[t], zt)
                        if px > stop: sig.append(('RETEST' if kind == 'D' else 'FLIP', t, px, stop, t))
                for su, t, px, sp, t1 in sig:
                    if t < w0: continue
                    if t1 >= n:   # bought at today's close: nothing to check yet
                        how, ret, je = 'open', 0.0, t
                    else:
                        ret, how, je = trade(h, c, t1, px, sp)
                    sd = sp / px - 1; cr = []
                    if n > 160:
                        for _ in range(3):
                            tt = int(rng.integers(30, n - 1))
                            r_, how_, _ = trade(h, c, tt + 1, c[tt], c[tt] * (1 + sd))
                            if how_ != 'open': cr.append(r_)
                    tl.append([su, zi, int(t - w0), round(float(px), 4), round(float(sp), 4), int(je - w0), how,
                               round(float(ret) * 100 - (0 if how == 'open' else COST[mk]), 2),
                               round(float(np.mean(cr)) * 100 - COST[mk], 2) if cr else None,
                               round(float(np.mean([x >= 0.0999 for x in cr])), 3) if cr else None])
    dec = 0 if mk in ('kr', 'kq') else 2
    rnd = (lambda v: [int(round(x)) for x in v]) if dec == 0 else (lambda v: [round(float(x), 2) for x in v])
    return dict(code=code, d0=d[w0].strftime('%Y-%m-%d'), dates=[x.strftime('%y%m%d') for x in d[w0:]],
                o=rnd(o[w0:]), h=rnd(h[w0:]), l=rnd(l[w0:]), c=rnd(c[w0:]),
                zones=zl, trades=tl,
                zone_cols=['tf', 'rsi_len', 'kind', 'i_start', 'i_end', 'bottom', 'top', 'zone_date', 'alive'],
                trade_cols=['setup', 'zone', 'i_buy', 'px', 'stop', 'i_exit', 'how', 'ret', 'ctrl_ret', 'ctrl_hit'])

RECENT_DAYS = 260   # about a year of trading days for the "recent cases" list of the sell-timing tab

def _rsi14(c):
    c = np.asarray(c, float); d = np.diff(c, prepend=c[0])
    up = pd.Series(np.clip(d, 0, None)).ewm(alpha=1 / 14, adjust=False).mean().values
    dn = pd.Series(np.clip(-d, 0, None)).ewm(alpha=1 / 14, adjust=False).mean().values
    return 100 - 100 / (1 + up / np.where(dn == 0, 1e-12, dn))

def recent_rows(r):
    """Hindsight peak of every buy signal of the last RECENT_DAYS trading days in one case file: the highest high from the
    first day the trade could be sold to the stop close / day 120 / today. One row per stock, day, setup and timeframe
    (the RSI settings that gave it are listed)."""
    d, h, c = r['dates'], r['h'], r['c']; n = len(d); rs = _rsi14(c); first = max(0, n - RECENT_DAYS)
    out = {}
    for t in r['trades']:
        su, zi, ib, px, stop, ie, how, ret = t[:8]
        if ib < first: continue
        z = r['zones'][zi]; s0 = ib if su in ('RETEST', 'FLIP') else ib + 1
        end = min(n, ib + 121)
        if how == 'stop': end = min(end, ie + 1)
        if s0 >= end: pk, j = None, None
        else:
            j = s0 + int(np.argmax(h[s0:end])); pk = h[j]
        key = (su, z[0], ib)
        if key in out: out[key][3].append(z[1]); continue
        out[key] = [su, z[0], d[ib], [z[1]], px, d[j] if j is not None else None, pk, round((pk / px - 1) * 100, 2) if pk else None,
                    (j - ib) if j is not None else None, round(float(rs[j]), 1) if j is not None else None, how, ret, n - ib - 1]
    return list(out.values())

def write(px, names, mk, outdir):
    os.makedirs(os.path.join(outdir, mk), exist_ok=True)
    idx, recent = [], []
    last = max(df.index[-1] for df in px.values())
    for code, df in px.items():
        if df.index[-1] != last: continue
        r = stock(df, mk, code)
        if r is None: continue
        r['name'] = names.get(code, code)
        with open(os.path.join(outdir, mk, f'{code}.json'), 'w') as f:
            json.dump(r, f, ensure_ascii=False, separators=(',', ':'))
        recent.extend([[code, r['name']] + x for x in recent_rows(r)])
        tr = [t for t in r['trades'] if t[6] != 'open']
        idx.append([code, r['name'], len(r['trades']), sum(t[6] == 'target' for t in tr), len(tr)])
    with open(os.path.join(outdir, f'{mk}_index.json'), 'w') as f:
        json.dump(dict(asof=last.strftime('%Y-%m-%d'), cols=['code', 'name', 'signals', 'hits', 'done'], rows=idx),
                  f, ensure_ascii=False, separators=(',', ':'))
    with open(os.path.join(outdir, f'{mk}_recent.json'), 'w') as f:
        json.dump(dict(asof=last.strftime('%Y-%m-%d'), cols=['code', 'name', 'setup', 'tf', 'date', 'rsi', 'px', 'peak_date', 'peak',
                       'peak_ret', 'peak_day', 'peak_rsi', 'how', 'ret', 'age'], rows=recent), f, ensure_ascii=False, separators=(',', ':'))
    return len(idx)
