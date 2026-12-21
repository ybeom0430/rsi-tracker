"""Shared logic for the divergence-zone tracker (training and daily run).
Zone ("box"): from a bullish RSI(14) divergence on daily / weekly / monthly bars.
  bottom = lower of the two pivot lows, top = highest high between the two pivots.
  Settings: std = pivot 5/5, compare with the previous pivot; loose = pivot 3/2, compare with any earlier pivot within 60 bars.
The box is usable after the divergence is confirmed, becomes 'armed' once a daily close is above the top,
and is dropped after a daily close below bottom*0.98 (stop) or after D120 / W250 / M750 trading days.
A stock is IN the zone on a day when the box is armed and that day's low reaches the top while the close stays above the stop.
Weekly/monthly bars still in progress are left out. Entry = first in-zone day of a box. Outcome from a day's close: +10% (intraday high) before a close below the stop,
within 120 trading days (stop wins ties); else 'time' at day 120."""
import numpy as np, pandas as pd

AGE = {'D': 120, 'W': 250, 'M': 750}
SPECS = {'std': (5, 5, False), 'loose': (3, 2, True)}
TF_KO = {'D': '일봉', 'W': '주봉', 'M': '월봉'}
SPEC_KO = {'std': '표준', 'loose': '느슨'}

def rsi(c, n=14):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn)

def resample(df, tf):
    if tf == 'D': return df
    rule = 'W-FRI' if tf == 'W' else 'ME'
    o = df.resample(rule).agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}).dropna()
    last = df['Close'].resample(rule).apply(lambda s: s.index[-1] if len(s) else pd.NaT).dropna()
    o.index = pd.DatetimeIndex(last.loc[o.index].values)
    return o

def boxes(df, tf, spec):
    L, R, anyprev = SPECS[spec]
    b = resample(df, tf)
    if tf != 'D' and len(b):
        # drop a weekly/monthly bar that is still in progress (it can change before it closes)
        last_day = df.index[-1]; nxt = last_day + pd.offsets.BDay(1)
        done = (nxt.isocalendar()[1] != last_day.isocalendar()[1]) if tf == 'W' else (nxt.month != last_day.month)
        if not done: b = b.iloc[:-1]
    if len(b) < 30: return []
    r = rsi(b.Close).values; lo = b.Low.values; hi = b.High.values; n = len(b)
    win = pd.Series(r).rolling(L + R + 1).min().shift(-R).values
    piv = [i for i in range(L, n - R) if not np.isnan(r[i]) and r[i] == win[i]]
    out = []
    for k, c in enumerate(piv):
        if k == 0: continue
        cands = piv[:k][::-1] if anyprev else [piv[k - 1]]
        for a in cands:
            if c - a > 60: break
            if c - a < (3 if anyprev else 5): continue
            if lo[c] < lo[a] and r[c] > r[a]:
                e = c + R
                if e < n:
                    out.append(dict(tf=tf, spec=spec, conf=b.index[e], piv1=b.index[a], piv2=b.index[c],
                                    zb=float(min(lo[a], lo[c])), zt=float(hi[a:c + 1].max()), rsi1=float(r[a]), rsi2=float(r[c])))
                break
    return out

def outcome(h, c, j, stop, n):
    """from close of day j: ('target'|'stop'|'time'|'open', return, days)"""
    px = c[j]
    for t in range(j + 1, min(n, j + 121)):
        if c[t] < stop: return 'stop', c[t] / px - 1, t - j
        if h[t] >= px * 1.10: return 'target', 0.10, t - j
    if j + 120 < n: return 'time', c[j + 120] / px - 1, 120
    return 'open', c[n - 1] / px - 1, n - 1 - j

def zone_days(df, idx_close, market, sample_every=5, want='train', since=None):
    """Yield in-zone day records for one stock.
    want='train': entry days + every `sample_every`-th zone day, with labels (needs 120 days after).
    want='live' : records for the last day only (and whether it is a new entry)."""
    df = df[df.Close > 0]
    d = df.index; o, h, l, c = (df[k].values for k in ['Open', 'High', 'Low', 'Close']); n = len(df)
    if n < 120: return []
    r14 = rsi(df.Close).values
    ma200 = df.Close.rolling(200).mean().values
    im = idx_close.reindex(d, method='ffill'); ima = im.rolling(200).mean()
    idx_up = (im > ima).values
    recs = []
    for tf in 'DWM':
        for spec in SPECS:
            for z in boxes(df, tf, spec):
                st = d.searchsorted(z['conf'], side='right'); end = min(n, st + AGE[tf])
                if st >= end: continue
                stop = z['zb'] * 0.98
                ab = np.nonzero(c[st:end] > z['zt'])[0]
                if not len(ab): continue
                a0 = st + ab[0]
                br = np.nonzero(c[st:a0 + 1] < stop)[0]
                if len(br): continue
                entry = None
                for j in range(a0 + 1, end):
                    if c[j] < stop: break
                    if l[j] > z['zt']: continue
                    first = entry is None
                    if first: entry = j
                    days_in = j - entry
                    if want == 'train':
                        if not (first or days_in % sample_every == 0): continue
                        if j + 120 >= n: continue
                    elif want == 'entries':
                        if not first or d[j] < since: continue
                    else:
                        if j != n - 1: continue
                    height = z['zt'] / z['zb'] - 1
                    rec = dict(market=market, tf=tf, spec=spec, date=d[j], conf=z['conf'], zb=z['zb'], zt=z['zt'],
                               close=c[j], is_entry=first, entry_date=d[entry], days_in=days_in,
                               pos=float(np.clip((c[j] - z['zb']) / (z['zt'] - z['zb']), -0.2, 1.5)) if z['zt'] > z['zb'] else 0.0,
                               stop_dist=stop / c[j] - 1, height=height, rsi=r14[j], rsi_pivot=z['rsi2'],
                               ret20=c[j] / c[j - 20] - 1 if j >= 20 else np.nan,
                               above200=float(c[j] > ma200[j]) if not np.isnan(ma200[j]) else np.nan,
                               idx_up=float(idx_up[j]), age=j - st)
                    if want in ('train', 'entries'):
                        how, ret, days = outcome(h, c, j, stop, n)
                        rec.update(hit=1 if how == 'target' else 0, how=how, ret=ret, days=days)
                    recs.append(rec)
    if recs:
        x = pd.DataFrame(recs)
        x['n_tf'] = x.groupby('date').tf.transform('nunique')
        x['stop'] = x.zb * 0.98
        return x.to_dict('records')
    return recs

FEATURES = ['pos', 'stop_dist', 'height', 'rsi', 'rsi_pivot', 'ret20', 'above200', 'idx_up', 'days_in', 'n_tf',
            'tf_W', 'tf_M', 'loose', 'us']

def design(df):
    X = pd.DataFrame({
        'pos': df.pos.clip(-0.2, 1.5), 'stop_dist': df.stop_dist.clip(-0.6, 0), 'height': np.log1p(df.height.clip(0, 3)),
        'rsi': df.rsi.fillna(50) / 100, 'rsi_pivot': df.rsi_pivot.fillna(40) / 100, 'ret20': df.ret20.fillna(0).clip(-0.6, 0.6),
        'above200': df.above200.fillna(0.5), 'idx_up': df.idx_up.fillna(0.5), 'days_in': np.log1p(df.days_in.clip(0, 120)),
        'n_tf': df.n_tf.clip(1, 3), 'tf_W': (df.tf == 'W').astype(float), 'tf_M': (df.tf == 'M').astype(float),
        'loose': (df.spec == 'loose').astype(float), 'us': (df.market == 'us').astype(float)})
    return X[FEATURES]

def predict(model, df):
    X = design(df).values
    z = (X - np.array(model['mean'])) / np.array(model['scale'])
    s = z @ np.array(model['coef']) + model['intercept']
    p = 1 / (1 + np.exp(-s))
    # isotonic-style calibration table
    cal = model.get('calibration')
    if cal:
        p = np.interp(p, cal['x'], cal['y'])
    return p
