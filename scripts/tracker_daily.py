"""Daily run of the RSI divergence-zone tracker.
  python tracker_daily.py --out OUT [--log PREV_LOG.json] [--backfill-since 2025-07-01] [--cache DIR]
Fetches KOSPI (Naver) and S&P500 (Yahoo) daily prices, finds stocks inside armed divergence zones today,
predicts P(+10% before stop) with model.json, appends new zone entries to the log, and updates open log entries.
Writes OUT/current.json, OUT/log.json, OUT/summary.json (each {rows, meta} or a dict)."""
import argparse, io, json, os, re, sys, time, datetime as dt
import numpy as np, pandas as pd, requests
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tracker_core import zone_days, predict, outcome, TF_KO, SPEC_KO
import sd_live

H = {'User-Agent': 'Mozilla/5.0'}
MK_KO = {'kr': '코스피', 'kq': '코스닥150', 'us': '미국 S&P500'}

def clean(df, limit):
    """keep only the history after the last impossible one-day jump (a broken price adjustment)"""
    r = df.Close.pct_change().abs()
    bad = r[r > limit]
    return df[df.index >= bad.index[-1]] if len(bad) else df

def naver(code, tries=3):
    u = f'https://fchart.stock.naver.com/sise.nhn?timeframe=day&count=3000&requestType=0&symbol={code}'
    for _ in range(tries):
        try:
            rows = re.findall(r'data="([^"]+)"', requests.get(u, headers=H, timeout=30).text)
            if not rows: return None
            df = pd.DataFrame([r.split('|') for r in rows], columns=['Date', 'Open', 'High', 'Low', 'Close', 'Volume'])
            df['Date'] = pd.to_datetime(df.Date); df = df.set_index('Date').astype(float)
            return df[(df.Open > 0) & (df.High > 0) & (df.Low > 0) & (df.Close > 0)]
        except Exception:
            time.sleep(1)
    return None

NXT_START = pd.Timestamp('2025-03-04')

def krx_fix(nv, yh):
    """Naver's daily high/low/close include Nextrade (NXT) trading outside regular hours since 2025-03-04, so they differ
    from the KRX regular-session prices that TradingView's KRX chart shows. For those dates, on every day where Yahoo's
    KRX bar has the same open (same day, same price scale), take Yahoo's high/low/close. Older history stays Naver's."""
    if yh is None or not len(yh): return nv
    j = nv.loc[NXT_START:].join(yh[['Open', 'High', 'Low', 'Close']].add_suffix('_y'), how='left')
    ok = (j.Open - j.Open_y).abs() < 1e-6
    if not ok.any(): return nv
    nv = nv.copy(); idx = j.index[ok]
    for k in ('High', 'Low', 'Close'): nv.loc[idx, k] = j.loc[idx, k + '_y'].values
    return nv

def yahoo_kr(codes, suffix='.KS'):
    import yfinance as yf
    out = {}
    for i in range(0, len(codes), 100):
        b = [c + suffix for c in codes[i:i + 100]]
        try:
            d = yf.download(b, start=str(NXT_START.date()), progress=False, auto_adjust=False, group_by='ticker', threads=True)
        except Exception:
            continue
        for s in b:
            try:
                x = d[s][['Open', 'High', 'Low', 'Close', 'Volume']].dropna()
                x = x[(x.Volume > 0) & (x.Close > 0)]
                if len(x): out[s[:-3]] = x
            except KeyError: pass
    return out

def fetch_kr():
    try:   # KRX listing; if KRX can't be reached (e.g. from an overseas server), use the saved list next to this script
        import FinanceDataReader as fdr
        ls = fdr.StockListing('KOSPI'); ls = ls[ls.Code.str.endswith('0') & ~ls.Name.str.contains('스팩')]
        names = dict(zip(ls.Code, ls.Name))
        if len(names) < 500: raise ValueError('short listing')
    except Exception:
        names = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kr_universe.json')))
    px = {}
    with ThreadPoolExecutor(8) as ex:
        for c, df in zip(names, ex.map(naver, names)):
            if df is not None:
                df = clean(df, 0.35)   # KOSPI daily limit is +-30%
                if len(df) >= 120: px[c] = df
    px, _ = drop_unfinished(px, pd.Series(dtype=float), 'Asia/Seoul', (15, 52))
    try:   # KRX regular-session high/low/close since NXT began (see krx_fix)
        yh = yahoo_kr(list(px)); px = {c: krx_fix(df, yh.get(c)) for c, df in px.items()}
        print('krx_fix: yahoo bars for', len(yh), 'of', len(px))
    except Exception as e:
        print('krx_fix skipped:', e)
    _, idx = drop_unfinished({}, naver('KOSPI').Close, 'Asia/Seoul', (15, 52))
    return {c: x for c, x in px.items() if len(x) >= 120}, names, idx

def align_last(px):
    """The market's last day = the last day most stocks have. Yahoo sometimes returns the newest bar with a blank close for
    almost every stock; taking the newest day of any single stock then threw all the others away. Bars after it are cut."""
    last = pd.Series([df.index[-1] for df in px.values()]).mode().iloc[-1]
    return {c: (df[df.index <= last] if df.index[-1] > last else df) for c, df in px.items()}, last

def load_meta():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'meta.json')
    return json.load(open(p)) if os.path.exists(p) else None

def fetch_kq():
    """KOSDAQ: the 150 largest KOSDAQ companies (list in meta.json, refreshed weekly), same steps as fetch_kr."""
    meta = load_meta()
    if not meta or not meta.get('kq150'): return None
    names = {c: meta['kr'].get(c, {}).get('name', c) for c in meta['kq150']}
    px = {}
    with ThreadPoolExecutor(8) as ex:
        for c, df in zip(names, ex.map(naver, names)):
            if df is not None:
                df = clean(df, 0.35)
                if len(df) >= 120: px[c] = df
    px, _ = drop_unfinished(px, pd.Series(dtype=float), 'Asia/Seoul', (15, 52))
    try:
        yh = yahoo_kr(list(px), '.KQ'); px = {c: krx_fix(df, yh.get(c)) for c, df in px.items()}
        print('krx_fix kosdaq: yahoo bars for', len(yh), 'of', len(px))
    except Exception as e:
        print('krx_fix kosdaq skipped:', e)
    _, idx = drop_unfinished({}, naver('KOSDAQ').Close, 'Asia/Seoul', (15, 52))
    return {c: x for c, x in px.items() if len(x) >= 120}, names, idx

def drop_unfinished(px, idx, tz, close_hm):
    """A run can start while that market is still trading (GitHub's scheduled runs are often late): drop today's bar
    until 15 minutes after the close, so a signal is never taken on a price that can still move."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    now = dt.datetime.now(ZoneInfo(tz)); today = pd.Timestamp(now.date())
    if (now.hour, now.minute) >= close_hm: return px, idx
    cut = lambda x: x[x.index.normalize() < today] if len(x) and x.index[-1].normalize() >= today else x
    print('unfinished bar dropped:', tz, now.strftime('%Y-%m-%d %H:%M'))
    return {c: cut(x) for c, x in px.items()}, cut(idx)

def fetch_us():
    import yfinance as yf
    sp = pd.read_html(io.StringIO(requests.get('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies', headers=H, timeout=30).text))[0]
    tick = [s.replace('.', '-') for s in sp.Symbol]; names = dict(zip(tick, sp.Security))
    px = {}
    for i in range(0, len(tick), 100):
        b = tick[i:i + 100]
        d = yf.download(b, start='2012-01-01', progress=False, auto_adjust=True, group_by='ticker', threads=True)
        for s in b:
            try:
                x = d[s][['Open', 'High', 'Low', 'Close', 'Volume']].dropna()
                if len(x) >= 120: px[s] = x
            except KeyError: pass
    g = yf.download('^GSPC', start='2012-01-01', progress=False, auto_adjust=True)
    g.columns = g.columns.get_level_values(0)
    px, gc = drop_unfinished(px, g.Close, 'America/New_York', (16, 15))
    return px, names, gc

def load_cache(cache):
    out = {}
    for mk in ('kr', 'us'):
        p = pd.read_parquet(f'{cache}/{mk}.parquet')
        if mk == 'kr':
            idx = pd.read_parquet(f'{cache}/kospi_index.parquet').Close
            u = pd.read_csv(f'{cache}/kr_universe.csv', dtype={'code': str})
            u = u[~u.delisted]; names = dict(zip(u.code, u.name))
        else:
            idx = p.loc['^GSPC'].Close; p = p.drop('^GSPC', level=0)
            u = pd.read_csv(f'{cache}/us_universe.csv'); names = dict(zip(u.Symbol.str.replace('.', '-', regex=False), u.Security))
        px = {c: g.droplevel(0).sort_index() for c, g in p.groupby(level=0) if c in names}
        out[mk] = (px, names, idx)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True); ap.add_argument('--log'); ap.add_argument('--backfill-since')
    ap.add_argument('--cache'); ap.add_argument('--pkl'); ap.add_argument('--sdlog'); ap.add_argument('--cases'); ap.add_argument('--ilog'); a = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    model = json.load(open(f'{here}/model.json')); base = {r['key']: r for r in json.load(open(f'{here}/base_rates.json'))}
    os.makedirs(a.out, exist_ok=True)
    if a.pkl:
        import pickle
        kp, kn, ki, up, un, ui = pickle.load(open(a.pkl, 'rb'))
        kp = {c: clean(x, 0.35) for c, x in kp.items()}; kp = {c: x for c, x in kp.items() if len(x) >= 120}
        data = {'kr': (kp, kn, ki), 'us': (up, un, ui)}
    else:
        data = load_cache(a.cache) if a.cache else {'kr': fetch_kr(), 'us': fetch_us()}
        if not a.cache:
            kq = fetch_kq()
            if kq and len(kq[0]) >= 100: data['kq'] = kq
    data = {mk: (align_last(px)[0], names, idx) for mk, (px, names, idx) in data.items()}
    prev = json.load(open(a.log))['rows'] if a.log and os.path.exists(a.log) else []
    log = {r['id']: r for r in prev if r.get('source') == '실시간'}
    bt = {}
    KEEP = ['id', 'market', 'code', 'name', 'spec', 'tf', 'conf', 'date', 'close', 'zone_bottom', 'zone_top', 'stop', 'target',
            'pos', 'stop_dist', 'n_tf', 'p', 'breakeven', 'base_hit', 'source', 'status', 'result_ret', 'result_days', 'logged_at']
    current, new_entries, asof = [], [], {}
    run_at = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M KST')
    for mk, (px, names, idx) in data.items():
        last = max(df.index[-1] for df in px.values()); asof[mk] = last.strftime('%Y-%m-%d')
        if mk == 'kq': continue   # tab ③ (divergence model) covers KOSPI and the US only
        for code, df in px.items():
            if df.index[-1] != last: continue
            recs = zone_days(df, idx, mk, want='live')
            if a.backfill_since:
                recs += [dict(r, _bf=True) for r in zone_days(df, idx, mk, want='entries', since=pd.Timestamp(a.backfill_since))
                         if r['date'] < last]
            if not recs: continue
            R = pd.DataFrame(recs); R['p'] = predict(model, R)
            for r in R.to_dict('records'):
                half = '하단 절반' if r['pos'] < 0.5 else '상단 절반'
                b = base.get(f"{mk}|{r['spec']}|{r['tf']}|{half}", {})
                row = dict(market=MK_KO[mk], code=code, name=names.get(code, code), spec=SPEC_KO[r['spec']], tf=TF_KO[r['tf']],
                           date=pd.Timestamp(r['date']).strftime('%Y-%m-%d'), conf=pd.Timestamp(r['conf']).strftime('%Y-%m-%d'),
                           entry_date=pd.Timestamp(r['entry_date']).strftime('%Y-%m-%d'), days_in=int(r['days_in']),
                           close=round(float(r['close']), 2), zone_bottom=round(float(r['zb']), 2), zone_top=round(float(r['zt']), 2),
                           stop=round(float(r['zb']) * 0.98, 2), target=round(float(r['close']) * 1.10, 2),
                           pos=round(float(r['pos']), 3), stop_dist=round(float(r['stop_dist']), 4), height=round(float(r['height']), 4),
                           rsi=round(float(r['rsi']), 1), n_tf=int(r['n_tf']), above200=r['above200'], idx_up=r['idx_up'],
                           p=round(float(r['p']), 4), breakeven=round(-float(r['stop_dist']) / (0.10 - float(r['stop_dist'])), 4),
                           base_hit=round(b.get('hit', np.nan), 4) if b else None, base_ret=round(b.get('ret', np.nan), 4) if b else None,
                           base_n=int(b.get('n', 0)) if b else 0, position='하단 절반' if r['pos'] < 0.5 else '상단 절반')
                row['id'] = f"{mk}|{code}|{r['spec']}|{r['tf']}|{row['conf']}"
                if r.get('_bf') is True:
                    if row['id'] not in bt:
                        how, ret = r['how'], r['ret']
                        bt[row['id']] = dict(row, source='백테스트', status={'target': '+10% 도달', 'stop': '손절', 'time': '120일 정리', 'open': '진행 중'}[how],
                                              result_ret=round(float(ret), 4), result_days=int(r['days']), logged_at=row['date'])
                    continue
                current.append(row)
                if r['is_entry'] and row['id'] in log and log[row['id']].get('date') == row['date']:
                    # the same day computed again (a later run of the same day): keep the record's price in step with the latest data
                    log[row['id']].update({k_: v_ for k_, v_ in row.items() if k_ in ('close', 'stop', 'stop_dist', 'zone_bottom', 'zone_top', 'target', 'p', 'breakeven')})
                if r['is_entry'] and row['id'] not in log:
                    log[row['id']] = {k_: v_ for k_, v_ in dict(row, source='실시간', status='진행 중', result_ret=0.0, result_days=0, logged_at=run_at).items() if k_ in KEEP}
                    new_entries.append(row['id'])
        # update open entries of this market
        for lid, e in log.items():
            if e['market'] != MK_KO[mk] or e['status'] != '진행 중' or e['code'] not in px: continue
            df = px[e['code']]; d = df.index
            j = d.searchsorted(pd.Timestamp(e['date']))
            if j >= len(d) or d[j] != pd.Timestamp(e['date']): continue
            how, ret, days = outcome(df.High.values, df.Close.values, j, e['stop'], len(d))
            e['status'] = {'target': '+10% 도달', 'stop': '손절', 'time': '120일 정리', 'open': '진행 중'}[how]
            e['result_ret'] = round(float(ret), 4); e['result_days'] = int(days)
    cur = pd.DataFrame(current)
    if len(cur):
        cur['new_today'] = cur.id.isin(new_entries)
        cur = cur.sort_values(['market', 'p'], ascending=[True, False])
    L = pd.DataFrame(list(log.values()), columns=KEEP)
    if bt:
        B = pd.DataFrame(list(bt.values()))[KEEP]
        json.dump({'rows': json.loads(B.to_json(orient='records', force_ascii=False)),
                   'meta': [{'label': '백테스트', 'value': f'{a.backfill_since} 이후 구간 진입을 같은 규칙과 모델로 되짚어 본 기록. 모델 보정에 2025년 이후 데이터를 썼으므로 완전한 실전 기록은 아님.'}]},
                  open(f'{a.out}/backtest.json', 'w'), ensure_ascii=False)
        L = pd.concat([L, B]) if len(L) else B
    meta_common = [{'label': '기준', 'value': f'실행 {run_at} · 코스피 {asof.get("kr")} 종가 · 미국 {asof.get("us")} 종가'}]
    meta_common += [{'label': f_, 'value': open(f'{here}/{f_}').read(), 'type': 'code', 'lang': 'python'} for f_ in ('tracker_core.py', 'tracker_daily.py')]
    json.dump({'rows': json.loads(cur.to_json(orient='records', force_ascii=False)) if len(cur) else [], 'meta': meta_common},
              open(f'{a.out}/current.json', 'w'), ensure_ascii=False)
    LL = L[L.source == '실시간'] if len(L) else L
    json.dump({'rows': json.loads(LL.to_json(orient='records', force_ascii=False)) if len(LL) else [], 'meta': meta_common},
              open(f'{a.out}/log.json', 'w'), ensure_ascii=False)
    # RSI supply/demand zones
    sdstats = {r['key']: r for r in json.load(open(f'{here}/sd_stats.json'))}
    sdprev = json.load(open(a.sdlog))['rows'] if a.sdlog and os.path.exists(a.sdlog) else []
    sdlog = {r['id']: r for r in sdprev}
    sdrows = []
    for mk, (px, names, idx) in data.items():
        last = max(df.index[-1] for df in px.values())
        for code, df in px.items():
            if df.index[-1] != last: continue
            sdrows += sd_live.scan_stock(df, MK_KO[mk], code, names.get(code, code))
    idx_ma = {}   # market index above its 200-day average on each day (공통점 분석)
    for mk, (px, names, idx) in data.items():
        ii = idx.dropna(); idx_ma[MK_KO[mk]] = (ii > ii.rolling(200).mean()).where(ii.rolling(200).mean().notna())
    def idx_trend(market, date):
        sr = idx_ma.get(market)
        if sr is None or not len(sr): return None
        v = sr.asof(pd.Timestamp(date)) if pd.Timestamp(date) >= sr.index[0] else None
        return None if v is None or pd.isna(v) else bool(v)
    FEATS = sd_live.FEAT
    meta = load_meta() or {}
    def sector_cap(r):   # industry (Naver for Korea, GICS for the US) and market cap = listed shares x price
        m = (meta.get('us') if r['market'] == '미국 S&P500' else meta.get('kr') or {}) or {}
        m = m.get(str(r['code']), {})
        sec = sd_live.sector_of(r['market'], m); ind = m.get('sub') if r['market'] == '미국 S&P500' else m.get('upjong')
        p = r.get('entry') or r.get('close'); sh = m.get('shares')
        cap = round(sh * p / (1e9 if r['market'] == '미국 S&P500' else 1e8), 1) if sh and p else None   # US $B, Korea 억원
        return sec, ind, cap
    for r in sdrows:
        r['idx_trend'] = idx_trend(r['market'], r.get('entry_date') or r['date'])
        r['sector'], r['industry'], r['mcap'] = sector_cap(r)
    for r in sdrows:
        st = sdstats.get(f"{r['market']}|{r['setup']}|{r['tf']}|{r['setting']}", {})
        al = sdstats.get(f"{r['market']}|{r['setup']}|{r['tf']}|합산", {})
        r.update(bt_n=st.get('n'), bt_hit=st.get('hit'), bt_breakeven=st.get('breakeven'), bt_ret=st.get('ret'), bt_diff=st.get('diff2'),
                 bt_verdict=st.get('verdict2'), bt_verdict_all=al.get('verdict2'), bt_ret_all=al.get('ret'))
        r['id'] = f"{r['market']}|{r['code']}|{r['tf']}|{r['setting']}"
        if r['state'] == '오늘 매수 신호':
            lid = f"{r['market']}|{r['code']}|{r['tf']}|{r['setting']}|{r['entry_date']}|{r['setup']}"   # one record per buy method
            if lid in sdlog and sdlog[lid]['status'] == '진행 중' and sdlog[lid]['entry_date'] == r['date']:
                # the same day computed again: keep the entry price in step with the latest (final) data
                sdlog[lid].update(entry=r['entry'], stop=r['stop'], stop_dist=r['stop_dist'], zone_bottom=r['zone_bottom'], zone_top=r['zone_top'],
                                  **{k: r.get(k) for k in FEATS})
            if lid not in sdlog:
                sdlog[lid] = dict(id=lid, market=r['market'], code=r['code'], name=r['name'], tf=r['tf'], setting=r['setting'], setup=r['setup'],
                                  entry_date=r['entry_date'], entry=r['entry'], stop=r['stop'], stop_dist=r['stop_dist'], zone_bottom=r['zone_bottom'],
                                  zone_top=r['zone_top'], bt_hit=r['bt_hit'], bt_verdict=r['bt_verdict'], status='진행 중', result_ret=0.0,
                                  result_days=0, logged_at=run_at, **{k: r.get(k) for k in FEATS})
    if a.cases:   # per-stock case charts (weekly)
        import sd_cases
        for mk, (px, names, _) in data.items(): print('cases', mk, sd_cases.write(px, names, mk, a.cases))
    sd_live.update_log(sdlog, {MK_KO[mk]: v[0] for mk, v in data.items()})
    pxm = {MK_KO[mk]: v[0] for mk, v in data.items()}
    def backfill_pro(L):   # trend / volume on the buy day for records made before these fields existed (tab ④)
        for e in L.values():
            if 'rsi14' in e and 'idx_trend' in e: continue
            df = pxm.get(e['market'], {}).get(e['code'])
            if df is None: continue
            df = df[(df.Close > 0) & (df.Low > 0)]
            if pd.Timestamp(e['entry_date']) not in df.index: continue
            e.update({k: v for k, v in sd_live.pro_fields(df, e['entry_date'], e['setup']).items() if k != 'ma200'})
            e['idx_trend'] = idx_trend(e['market'], e['entry_date']); e.setdefault('ov_old', None)
        for e in L.values():
            if e.get('sector') is None or e.get('mcap') is None or 'industry' not in e:
                sec, ind, cap = sector_cap(dict(e, close=e.get('entry')))
                e['sector'] = e.get('sector') or sec; e['industry'] = e.get('industry') or ind; e['mcap'] = e.get('mcap') or cap
    backfill_pro(sdlog)
    if a.ilog and os.path.exists(a.ilog):   # intraday record: grade it the same way, and mark whether the close confirmed each signal
        ilog = {r['id']: r for r in json.load(open(a.ilog))['rows']}
        sd_live.update_log(ilog, {MK_KO[mk]: v[0] for mk, v in data.items()})
        backfill_pro(ilog)
        last = asof.get('kr')
        for e in ilog.values():
            if e.get('confirmed') is None and last and e['entry_date'] <= last:
                e['confirmed'] = e['id'].rsplit('|', 1)[0] in sdlog
        json.dump(dict(rows=list(ilog.values())), open(f'{a.out}/sd_ilog.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    sdmeta = meta_common[:1] + [{'label': 'sd_live.py', 'value': open(f'{here}/sd_live.py').read(), 'type': 'code', 'lang': 'python'}]
    json.dump({'rows': sdrows, 'meta': sdmeta}, open(f'{a.out}/sd_current.json', 'w'), ensure_ascii=False)
    json.dump({'rows': list(sdlog.values()), 'meta': sdmeta}, open(f'{a.out}/sd_log.json', 'w'), ensure_ascii=False)
    # summary
    summ = dict(run_at=run_at, asof_kr=asof.get('kr'), asof_us=asof.get('us'), asof_kq=asof.get('kq'), in_zone=int(len(cur)),
                kr_stocks=len(data['kr'][0]), us_stocks=len(data['us'][0]), kq_stocks=len(data['kq'][0]) if 'kq' in data else 0,
                in_zone_stocks=int(cur.code.nunique()) if len(cur) else 0, new_today=len(new_entries),
                sd_stocks=len({r['code'] for r in sdrows}), sd_signals=sum(r['state'] == '오늘 매수 신호' for r in sdrows),
                sd_signal_stocks=len({r['code'] for r in sdrows if r['state'] == '오늘 매수 신호'}))
    rows = []
    if len(L):
        for src in ('실시간', '백테스트'):
            x = L[(L.source == src) & (L.status != '진행 중')]
            x = x.assign(_k=x.market + x.code + x.tf + x.date + x.stop.round(2).astype(str)).drop_duplicates('_k')
            if not len(x): continue
            x = x.assign(bucket=pd.cut(x.p, [0, .4, .5, .6, .7, 1.0], labels=['40% 미만', '40~50%', '50~60%', '60~70%', '70% 이상']))
            for bk, g in x.groupby('bucket', observed=True):
                rows.append(dict(id=f'{src}|{bk}', source=src, bucket=str(bk), n=int(len(g)), pred=round(float(g.p.mean()), 4),
                                 actual=round(float((g.status == '+10% 도달').mean()), 4), ret=round(float(g.result_ret.mean()), 4)))
    json.dump({'rows': [r_ for r_ in rows if r_['source'] == '실시간'], 'meta': meta_common}, open(f'{a.out}/calibration_live.json', 'w'), ensure_ascii=False)
    if bt: json.dump({'rows': [r_ for r_ in rows if r_['source'] == '백테스트'], 'meta': meta_common}, open(f'{a.out}/calibration_bt.json', 'w'), ensure_ascii=False)
    json.dump(summ, open(f'{a.out}/summary.json', 'w'), ensure_ascii=False)
    json.dump({'rows': [summ], 'meta': meta_common}, open(f'{a.out}/summary_rows.json', 'w'), ensure_ascii=False)
    print(json.dumps(summ, ensure_ascii=False))

if __name__ == '__main__':
    main()
