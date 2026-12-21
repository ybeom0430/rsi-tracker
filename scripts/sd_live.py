"""RSI supply/demand zones (TradingView "RSI Based Automatic Supply and Demand") - daily scan for the tracker.
Zone: RSI(len) below 30 for N bars in a row -> on the N-th bar, that bar's low..high is a DEMAND zone; above 70 -> SUPPLY.
One zone at a time per (bar, setting): a new zone of either kind replaces the old one. Settings 7/3, 14/3, 21/5, 28/3.
Weekly/monthly bars still in progress are left out. A zone stops being usable when it is replaced, when a daily close
goes below bottom -2% (the stop), or after D120 / W250 / M750 trading days.
Buy setups (same as the backtest):
  NOW    demand zone confirmed today -> buy at today's close
  RETEST demand zone; a close above the top first, then the day's low comes back to the top -> buy at min(open, top)
  FLIP   supply zone; a close above the top (breakout), then the low comes back to the top -> buy at min(open, top)
  BREAK  any zone; the first daily close above the top -> buy at that close; the top is the defense line (stop: close below top -2%)
States for the board: 오늘 매수 신호 / 되돌림 대기 (armed, waiting for the touch) / 돌파 대기 (not yet closed above the top) /
매수 후 진행 중 (the touch already happened).
Outcome of a logged signal: +10% at the high before a close below the stop, within 120 trading days; else 120-day close."""
import numpy as np, pandas as pd

AGE = {'D': 120, 'W': 250, 'M': 750}
SETS = [(7, 3), (14, 3), (21, 3), (28, 3)]
TF_KO = {'D': '일봉', 'W': '주봉', 'M': '월봉'}
SU_KO = {'NOW': '과매도 확정 즉시', 'RETEST': '수요존 되돌림', 'FLIP': '공급존 돌파 후 되돌림', 'BREAK': '상단 돌파'}
HOW = {'target': '+10% 도달', 'stop': '손절', 'time': '120일 정리', 'open': '진행 중'}

def rsi(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn)

def bars(df, tf):
    if tf == 'D': return df
    rule = 'W-FRI' if tf == 'W' else 'ME'
    o = df.resample(rule).agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last'}).dropna()
    last = df['Close'].resample(rule).apply(lambda s: s.index[-1] if len(s) else pd.NaT).dropna()
    o.index = pd.DatetimeIndex(last.loc[o.index].values)
    ld = df.index[-1]; nxt = ld + pd.offsets.BDay(1)
    done = (nxt.isocalendar()[1] != ld.isocalendar()[1]) if tf == 'W' else (nxt.month != ld.month)
    return o if done else o.iloc[:-1]

def zones(df, tf, n, N):
    b = bars(df, tf)
    if len(b) < n + N + 5: return []
    r = rsi(b.Close, n).values; lo = b.Low.values; hi = b.High.values
    out = []; cos = cob = 0
    for i in range(len(b)):
        cos = cos + 1 if r[i] < 30 else 0
        cob = cob + 1 if r[i] > 70 else 0
        if cos == N: out.append(('D', b.index[i], float(lo[i]), float(hi[i])))
        if cob == N: out.append(('S', b.index[i], float(lo[i]), float(hi[i])))
    return out

def outcome(h, c, t, px, stop):
    """from entry day t (price px, the stop checked from day t): ('target'|'stop'|'time'|'open', return, days)"""
    n = len(c)
    for j in range(t, min(n, t + 121)):
        if c[j] < stop: return 'stop', c[j] / px - 1, j - t
        if h[j] >= px * 1.10 and not (j == t and c[j] < px): return 'target', 0.10, j - t
    if t + 120 < n: return 'time', c[t + 120] / px - 1, 120
    return 'open', c[n - 1] / px - 1, n - 1 - t

def scan_stock(df, mk, code, name):
    df = df[(df.Close > 0) & (df.Low > 0)]
    d = df.index; o, h, l, c = (df[k].values for k in ['Open', 'High', 'Low', 'Close']); n = len(df)
    if n < 120: return []
    rows = []
    for tf in 'DWM':
        for ln, N in SETS:
            zs = zones(df, tf, ln, N)
            if not zs: continue
            k = len(zs) - 1
            kind, when, zb, zt = zs[k]
            st = d.searchsorted(when, side='right')
            if n - st >= AGE[tf]: continue
            stop = zb * 0.98
            cc, ll = c[st:], l[st:]
            if (cc < stop).any(): continue
            prev_mid = (zs[k - 1][2] + zs[k - 1][3]) / 2 if k else np.nan
            base = dict(market=mk, code=code, name=name, tf=TF_KO[tf], setting=f'RSI {ln}·{N}봉', rsi_len=ln, conf=N,
                        kind='수요존' if kind == 'D' else '공급존', zone_date=pd.Timestamp(when).strftime('%Y-%m-%d'),
                        zone_bottom=round(zb, 2), zone_top=round(zt, 2), stop=round(stop, 2), close=round(float(c[-1]), 2),
                        stairs=bool(k and (zb + zt) / 2 > prev_mid), date=d[-1].strftime('%Y-%m-%d'),
                        to_top=round((zt / c[-1] - 1) * 100, 2))
            setup = 'RETEST' if kind == 'D' else 'FLIP'
            above = np.nonzero(cc > zt)[0]
            if len(above):   # BREAK: first close above the top; the top -2% is the stop
                jb = st + above[0]; bstop = zt * 0.98
                brow = dict(base, setup=SU_KO['BREAK'], stop=round(bstop, 2), entry=round(float(c[jb]), 2),
                            entry_date=d[jb].strftime('%Y-%m-%d'), stop_dist=round((bstop / c[jb] - 1) * 100, 2))
                if jb == n - 1:
                    rows.append(dict(brow, state='오늘 매수 신호'))
                else:
                    how, ret, days = outcome(h, c, jb + 1, float(c[jb]), bstop)
                    if how == 'open': rows.append(dict(brow, state='매수 후 진행 중', ret_now=round(ret * 100, 2), days_held=int(days)))
            if kind == 'D' and st == n:   # zone confirmed on today's bar
                rows.append(dict(base, setup=SU_KO['NOW'], state='오늘 매수 신호', entry=round(float(c[-1]), 2),
                                 stop_dist=round((stop / c[-1] - 1) * 100, 2), entry_date=base['date']))
                continue
            if not len(above):
                rows.append(dict(base, setup=SU_KO[setup], state='돌파 대기', entry=None,
                                 stop_dist=round((stop / zt - 1) * 100, 2), entry_date=None))
                continue
            touch = np.nonzero(ll[above[0] + 1:] <= zt)[0]
            if not len(touch):
                rows.append(dict(base, setup=SU_KO[setup], state='되돌림 대기', entry=None,
                                 stop_dist=round((stop / zt - 1) * 100, 2), entry_date=None))
                continue
            t = st + above[0] + 1 + touch[0]
            px = float(min(o[t], zt))
            if px <= stop: continue
            st_name = '오늘 매수 신호' if t == n - 1 else '매수 후 진행 중'
            how, ret, days = outcome(h, c, t, px, stop)
            if st_name == '매수 후 진행 중' and how != 'open': continue   # that trade is finished; the zone is used up
            rows.append(dict(base, setup=SU_KO[setup], state=st_name, entry=round(px, 2), entry_date=d[t].strftime('%Y-%m-%d'),
                             stop_dist=round((stop / px - 1) * 100, 2), ret_now=round(ret * 100, 2), days_held=int(days)))
    return rows

def update_log(log, px_by_market):
    """refresh outcomes of logged signals that are still open"""
    for e in log.values():
        if e['status'] != '진행 중': continue
        df = px_by_market.get(e['market'], {}).get(e['code'])
        if df is None: continue
        d = df.index; t = d.searchsorted(pd.Timestamp(e['entry_date']))
        if t >= len(d) or d[t] != pd.Timestamp(e['entry_date']): continue
        start = t + 1 if e['setup'] in (SU_KO['NOW'], SU_KO['BREAK']) else t   # NOW and BREAK buy at the close, so exits start the next day
        if start >= len(d): continue
        how, ret, days = outcome(df.High.values, df.Close.values, start, e['entry'], e['stop'])
        e['status'] = HOW[how]; e['result_ret'] = round(ret * 100, 2); e['result_days'] = int(days)
