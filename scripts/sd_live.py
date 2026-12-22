"""RSI supply/demand zones (TradingView "RSI Based Automatic Supply and Demand") - daily scan for the tracker.
Zone (exactly as the Pine script): count consecutive bars with RSI above 70 or below 30; from the N-th such bar on, every bar
of the run moves the zone to its own low..high, so the zone is the last bar of the run (DEMAND if its RSI < 30, SUPPLY if > 70).
One zone at a time per (bar, setting). Settings RSI 7/14/21/28, 3 confirmation bars (the script shows only RSI 14 by default).
Weekly/monthly bars still in progress are left out. A zone stops being usable when it is replaced, when a daily close
goes below bottom -2% (the stop), or after D120 / W250 / M750 trading days.
Buy setups (same as the backtest):
  NOW    demand zone confirmed today -> buy at today's close
  RETEST demand zone; a close above the top first, then the day's low comes back to the top -> buy at min(open, top)
  FLIP   supply zone; a close above the top (breakout), then the low comes back to the top -> buy at min(open, top)
  BREAK  any zone; the first daily close above the top -> buy at that close; the top is the defense line (stop: close below top -2%)
  ENTER  the script's own alert "Price Enters S/D Zone": the first close inside the zone after a close outside it -> buy at that close
States for the board: 오늘 매수 신호 / 되돌림 대기 (armed, waiting for the touch) / 돌파 대기 (not yet closed above the top) /
매수 후 진행 중 (the touch already happened).
Outcome of a logged signal: +10% at the high before a close below the stop, within 120 trading days; else 120-day close."""
import numpy as np, pandas as pd

AGE = {'D': 120, 'W': 250, 'M': 750}
SETS = [(7, 3), (14, 3), (21, 3), (28, 3)]
TF_KO = {'D': '일봉', 'W': '주봉', 'M': '월봉'}
SU_KO = {'NOW': '과매도 확정 즉시', 'RETEST': '수요존 되돌림', 'FLIP': '공급존 돌파 후 되돌림', 'BREAK': '상단 돌파', 'ENTER': '존 진입 (알림)', 'SPRING': '스프링 (이탈 후 회복)'}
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
    """As in the TradingView script (RSI S/D, Lij_MC v4): count consecutive bars with RSI above 70 OR below 30;
    from the N-th such bar on, EVERY bar of the run sets the zone to its own low..high (the last bar of the run wins).
    Each zone: (kind, bar date, low, high, first) - kind 'S' if that bar's RSI > 70 else 'D'; first = it is the N-th bar."""
    b = bars(df, tf)
    if len(b) < n + N + 5: return []
    r = rsi(b.Close, n).values; lo = b.Low.values; hi = b.High.values
    out = []; cnt = 0
    for i in range(len(b)):
        up, dn = r[i] > 70, r[i] < 30
        cnt = cnt + 1 if (up or dn) else 0
        if cnt >= N: out.append(('S' if up else 'D', b.index[i], float(lo[i]), float(hi[i]), cnt == N))
    return out

def outcome(h, c, t, px, stop):
    """from entry day t (price px, the stop checked from day t): ('target'|'stop'|'time'|'open', return, days)"""
    n = len(c)
    for j in range(t, min(n, t + 121)):
        if c[j] < stop: return 'stop', c[j] / px - 1, j - t
        if h[j] >= px * 1.10 and not (j == t and c[j] < px): return 'target', 0.10, j - t
    if t + 120 < n: return 'time', c[t + 120] / px - 1, 120
    return 'open', c[n - 1] / px - 1, n - 1 - t

LIMIT_SETUPS = None   # set below, after SU_KO

# Korean industries (Naver) grouped into the 11 GICS sectors, so Korea and the US use the same sector names
_KR_SEC = {
  '정보기술': ['반도체와반도체장비', '전자장비와기기', 'IT서비스', '통신장비', '소프트웨어', '핸드셋', '디스플레이장비및부품', '전자제품', '디스플레이패널', '컴퓨터와주변기기', '사무용전자제품'],
  '커뮤니케이션': ['방송과엔터테인먼트', '게임엔터테인먼트', '양방향미디어와서비스', '무선통신서비스', '광고', '출판', '다각화된통신서비스'],
  '경기소비재': ['자동차부품', '자동차', '섬유,의류,신발,호화품', '백화점과일반상점', '호텔,레스토랑,레저', '가구', '가정용기기와용품', '교육서비스', '레저용장비와제품', '전문소매', '인터넷과카탈로그소매'],
  '필수소비재': ['식품', '화장품', '음료', '식품과기본식료품소매', '가정용품', '담배'],
  '헬스케어': ['제약', '생물공학', '건강관리장비와용품', '생명과학도구및서비스', '건강관리업체및서비스', '건강관리기술'],
  '금융': ['증권', '은행', '손해보험', '생명보험', '창업투자', '카드', '기타금융'],
  '산업재': ['기계', '건설', '전기장비', '전기제품', '조선', '복합기업', '우주항공과국방', '항공화물운송과물류', '상업서비스와공급품', '해운사', '항공사', '무역회사와판매업체', '도로와철도운송', '운송인프라', '건축제품', '판매업체', '문구류'],
  '소재': ['화학', '철강', '건축자재', '비철금속', '포장재', '종이와목재'],
  '에너지': ['에너지장비및서비스', '석유와가스'],
  '유틸리티': ['가스유틸리티', '전기유틸리티', '복합유틸리티'],
  '부동산': ['부동산']}
KR_SECTOR = {ind: sec for sec, inds in _KR_SEC.items() for ind in inds}
US_SECTOR = {'Information Technology': '정보기술', 'Communication Services': '커뮤니케이션', 'Consumer Discretionary': '경기소비재',
             'Consumer Staples': '필수소비재', 'Health Care': '헬스케어', 'Financials': '금융', 'Industrials': '산업재', 'Materials': '소재',
             'Energy': '에너지', 'Utilities': '유틸리티', 'Real Estate': '부동산'}

def sector_of(market, m):
    """11-sector group for a meta.json entry (Korea: Naver industry, US: GICS sector)."""
    if not m: return None
    return US_SECTOR.get(m.get('sector')) if market == '미국 S&P500' else KR_SECTOR.get(m.get('upjong'))

FEAT = ['trend_ok', 'vol_ratio', 'rsi14', 'ret20', 'ret60', 'off_high60', 'gap', 'idx_trend', 'ov_old', 'sector', 'industry', 'mcap']   # stored with every signal

def _rsi14_last(c, t):
    """Wilder RSI(14) of closes c[:t+1] (same smoothing as Pine rsi())."""
    x = c[max(0, t - 300):t + 1]
    if len(x) < 30: return None
    d = np.diff(x); up = pd.Series(np.clip(d, 0, None)).ewm(alpha=1 / 14, adjust=False).mean().values[-1]
    dn = pd.Series(np.clip(-d, 0, None)).ewm(alpha=1 / 14, adjust=False).mean().values[-1]
    return round(float(100 - 100 / (1 + up / dn)) if dn > 0 else 100.0, 1)

def pro_fields(df, date, setup):
    """What the market looked like on the buy day (tab ② conditions and the "공통점 분석" tab).
    trend_ok = close above its 200-day average; vol_ratio = that day's volume / the previous 20 days' average;
    rsi14, ret20/ret60 = % change over 20/60 trading days, off_high60 = % below the 60-day high, gap = % open vs previous close.
    Limit-order setups RETEST/FLIP buy during the day, so they use the day before and have no volume or gap."""
    d = df.index; t = d.searchsorted(pd.Timestamp(date))
    if t >= len(d): t = len(d) - 1
    lim = setup in (SU_KO['RETEST'], SU_KO['FLIP'])
    tt = t - 1 if lim else t
    c = df.Close.values; h = df.High.values; o = df.Open.values
    out = dict(trend_ok=None, vol_ratio=None, ma200=None, rsi14=None, ret20=None, ret60=None, off_high60=None, gap=None)
    if tt < 1: return out
    if tt >= 199:
        ma = float(c[tt - 199:tt + 1].mean()); out.update(trend_ok=bool(c[tt] > ma), ma200=round(ma, 2))
    if not lim and t >= 20 and 'Volume' in df:
        v = df.Volume.values; a = float(v[t - 20:t].mean())
        if a > 0: out['vol_ratio'] = round(float(v[t]) / a, 2)
    out['rsi14'] = _rsi14_last(c, tt)
    if tt >= 20: out['ret20'] = round((c[tt] / c[tt - 20] - 1) * 100, 1)
    if tt >= 60: out['ret60'] = round((c[tt] / c[tt - 60] - 1) * 100, 1)
    if tt >= 59: out['off_high60'] = round((c[tt] / h[tt - 59:tt + 1].max() - 1) * 100, 1)
    if not lim: out['gap'] = round((o[t] / c[t - 1] - 1) * 100, 2)
    return out

def old_overlap(zs, k, d):
    """True if zone k sits at the price level of an older box (the box ending an earlier RSI run, not the run right before,
    formed within 250 trading days before this run started). Backtest: such boxes did worse."""
    j0 = k
    while j0 > 0 and not zs[j0][4]: j0 -= 1
    start = d.searchsorted(zs[j0][1]); zb, zt = zs[k][2], zs[k][3]
    m = j0 - 1; runs = 0
    while m >= 0:
        if m + 1 < len(zs) and not zs[m + 1][4] and m + 1 != j0: m -= 1; continue   # not the last box of its run
        runs += 1
        if d.searchsorted(zs[m][1]) < start - 250: break
        if runs >= 2 and zs[m][2] <= zt and zs[m][3] >= zb: return True
        while m > 0 and not zs[m][4]: m -= 1   # jump to the start of that run
        m -= 1
    return False

def add_pro(df, rows):
    df = df[(df.Close > 0) & (df.Low > 0)]
    for r in rows:
        r.update(pro_fields(df, r.get('entry_date') or r['date'], r['setup']))
    return rows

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
            kind, when, zb, zt, first = zs[k]
            st = d.searchsorted(when, side='right')
            if n - st >= AGE[tf]: continue
            stop = zb * 0.98
            cc, ll = c[st:], l[st:]
            if (cc < stop).any(): continue
            prev_mid = (zs[k - 1][2] + zs[k - 1][3]) / 2 if k else np.nan
            base = dict(market=mk, code=code, name=name, tf=TF_KO[tf], setting=f'RSI {ln}·{N}봉', rsi_len=ln, conf=N,
                        kind='수요존' if kind == 'D' else '공급존', zone_date=pd.Timestamp(when).strftime('%Y-%m-%d'),
                        zone_bottom=round(zb, 2), zone_top=round(zt, 2), stop=round(stop, 2), close=round(float(c[-1]), 2), ov_old=old_overlap(zs, k, d),
                        stairs=bool(k and (zb + zt) / 2 > prev_mid), date=d[-1].strftime('%Y-%m-%d'),
                        to_top=round((zt / c[-1] - 1) * 100, 2))
            setup = 'RETEST' if kind == 'D' else 'FLIP'
            above = np.nonzero(cc > zt)[0]
            # ENTER: first close inside the zone after a close outside it (the script's alert)
            if st < n:
                inside = (cc >= zb) & (cc <= zt)
                prev_out = np.r_[not (zb <= c[st - 1] <= zt), ~inside[:-1]]
                ins = np.nonzero(inside & prev_out)[0]
                if len(ins):
                    je = st + ins[0]
                    erow = dict(base, setup=SU_KO['ENTER'], entry=round(float(c[je]), 2), entry_date=d[je].strftime('%Y-%m-%d'),
                                stop_dist=round((stop / c[je] - 1) * 100, 2))
                    if je == n - 1:
                        rows.append(dict(erow, state='오늘 매수 신호'))
                    else:
                        how, ret, days = outcome(h, c, je + 1, float(c[je]), stop)
                        if how == 'open': rows.append(dict(erow, state='매수 후 진행 중', ret_now=round(ret * 100, 2), days_held=int(days)))
            if len(above):   # BREAK: first close above the top; the top -2% is the stop
                jb = st + above[0]; bstop = zt * 0.98
                brow = dict(base, setup=SU_KO['BREAK'], stop=round(bstop, 2), entry=round(float(c[jb]), 2),
                            entry_date=d[jb].strftime('%Y-%m-%d'), stop_dist=round((bstop / c[jb] - 1) * 100, 2))
                if jb == n - 1:
                    rows.append(dict(brow, state='오늘 매수 신호'))
                else:
                    how, ret, days = outcome(h, c, jb + 1, float(c[jb]), bstop)
                    if how == 'open': rows.append(dict(brow, state='매수 후 진행 중', ret_now=round(ret * 100, 2), days_held=int(days)))
            if kind == 'D':   # SPRING: this demand box formed under the bottom of the previous run's demand box after a close below it
                j0 = k
                while j0 > 0 and not zs[j0][4]: j0 -= 1          # first box of this run
                a = j0 - 1
                if a >= 0 and zs[a][0] == 'D':
                    sa = d.searchsorted(zs[a][1], side='right'); ab = zs[a][2]
                    if sa >= st - AGE[tf] and zb < ab and (c[sa:st] < ab).any():
                        srow = dict(base, setup=SU_KO['SPRING'], spring_from=pd.Timestamp(zs[a][1]).strftime('%Y-%m-%d'), spring_level=round(ab, 2))
                        if not len(above):
                            rows.append(dict(srow, state='돌파 대기', entry=None, stop_dist=round((stop / zt - 1) * 100, 2), entry_date=None))
                        else:
                            js = st + above[0]
                            srow.update(entry=round(float(c[js]), 2), entry_date=d[js].strftime('%Y-%m-%d'), stop_dist=round((stop / c[js] - 1) * 100, 2))
                            if js == n - 1:
                                rows.append(dict(srow, state='오늘 매수 신호'))
                            else:
                                how, ret, days = outcome(h, c, js + 1, float(c[js]), stop)
                                if how == 'open': rows.append(dict(srow, state='매수 후 진행 중', ret_now=round(ret * 100, 2), days_held=int(days)))
            if kind == 'D' and st == n and first:   # zone confirmed on today's bar (N-th oversold bar)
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
    return add_pro(df, rows)

def update_log(log, px_by_market):
    """refresh outcomes of logged signals that are still open"""
    for e in log.values():
        if e['status'] != '진행 중': continue
        df = px_by_market.get(e['market'], {}).get(e['code'])
        if df is None: continue
        d = df.index; t = d.searchsorted(pd.Timestamp(e['entry_date']))
        if t >= len(d) or d[t] != pd.Timestamp(e['entry_date']): continue
        start = t + 1 if e['setup'] in (SU_KO['NOW'], SU_KO['BREAK'], SU_KO['ENTER'], SU_KO['SPRING']) else t   # NOW and BREAK buy at the close, so exits start the next day
        if e.get('source') == '장중': start = t   # bought during the day: that day's close already counts
        if start >= len(d): continue
        how, ret, days = outcome(df.High.values, df.Close.values, start, e['entry'], e['stop'])
        e['status'] = HOW[how]; e['result_ret'] = round(ret * 100, 2); e['result_days'] = int(days)
