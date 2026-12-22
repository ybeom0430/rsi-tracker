"""Intraday scan of RSI supply/demand zones for KOSPI (provisional signals; the first sighting of each one also goes into its own intraday record, sd_ilog.json).
  python sd_intraday.py --out OUT [--prev PREV_INTRADAY.json] [--stats sd_stats.json]
Takes the KOSPI daily bars from Naver including today's bar still in progress, runs the same zone rules as the daily
tracker (sd_live.scan_stock) and keeps the stocks whose state is a buy signal today:
  수요존 되돌림 / 공급존 돌파 후 되돌림 : today's low so far has reached the zone top (buy level = min(open, top))
  과매도 확정 즉시 : the daily RSI has been under 30 for N bars counting today's unfinished bar (can still change by the close)
Weekly/monthly zones only use finished bars, so for them only the touch is intraday.
first_seen keeps the time and price at which a signal first showed up today (carried over from --prev of the same day).
Writes OUT/sd_intraday.json as {rows, meta}."""
import argparse, json, os, re, sys, time, datetime as dt
import numpy as np, pandas as pd, requests
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sd_live

H = {'User-Agent': 'Mozilla/5.0'}

def clean(df, limit):
    r = df.Close.pct_change().abs(); bad = r[r > limit]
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

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--out', required=True); ap.add_argument('--prev'); ap.add_argument('--stats'); ap.add_argument('--ilog')
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    kst = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    today = kst.strftime('%Y-%m-%d'); now = kst.strftime('%H:%M')
    try:   # KRX listing; if KRX can't be reached (e.g. from an overseas server), use the saved list next to this script
        import FinanceDataReader as fdr
        ls = fdr.StockListing('KOSPI'); ls = ls[ls.Code.str.endswith('0') & ~ls.Name.str.contains('스팩')]
        names = dict(zip(ls.Code, ls.Name))
        if len(names) < 500: raise ValueError('short listing')
    except Exception:
        names = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kr_universe.json')))
    mkt = {c: '코스피' for c in names}
    meta = {'kr': {}}
    try:   # KOSDAQ: the 150 largest (meta.json)
        meta = json.load(open(os.path.join(here, 'meta.json')))
        for c in meta.get('kq150', []): names.setdefault(c, meta['kr'].get(c, {}).get('name', c)); mkt.setdefault(c, '코스닥150')
    except Exception:
        pass
    px = {}
    with ThreadPoolExecutor(8) as ex:
        for c, df in zip(names, ex.map(naver, names)):
            if df is not None:
                df = clean(df, 0.35)
                if len(df) >= 120: px[c] = df
    fresh = {c: df for c, df in px.items() if df.index[-1].strftime('%Y-%m-%d') == today}
    stats = {r['key']: r for r in json.load(open(a.stats or f'{here}/sd_stats.json'))}
    prev = {}
    if a.prev and os.path.exists(a.prev):
        p = json.load(open(a.prev))
        if p.get('date') == today: prev = {r['id']: r for r in p['rows']}
    rows = []
    for code, df in fresh.items():
        for r in sd_live.scan_stock(df, mkt.get(code, '코스피'), code, names.get(code, code)):
            if r['state'] != '오늘 매수 신호': continue
            st = stats.get(f"{r['market']}|{r['setup']}|{r['tf']}|{r['setting']}", {})
            al = stats.get(f"{r['market']}|{r['setup']}|{r['tf']}|합산", {})
            r.update(bt_n=st.get('n'), bt_hit=st.get('hit'), bt_ret=st.get('ret'), bt_verdict_all=al.get('verdict2'),
                     price_now=r['close'], change_from_entry=round((r['close'] / r['entry'] - 1) * 100, 2) if r.get('entry') else None,
                     provisional='종가 전에는 바뀔 수 있음' if r['setup'] == '과매도 확정 즉시' else '터치 확인됨(종가 전 손절 가능)')
            r['id'] = f"{r['market']}|{code}|{r['tf']}|{r['setting']}|{r['setup']}"
            try:
                mm = meta['kr'].get(code, {}); r['sector'] = sd_live.sector_of(r['market'], mm); r['industry'] = mm.get('upjong')
                r['mcap'] = round(mm['shares'] * float(r.get('entry') or r['close']) / 1e8, 1) if mm.get('shares') else None
            except Exception:
                pass
            old = prev.get(r['id'])
            r['first_seen'] = old['first_seen'] if old else now
            r['first_price'] = old['first_price'] if old else r['close']
            rows.append(r)
    # intraday record: the first time each signal shows up today, at the price of that moment (limit-order setups: their buy level)
    ilog = {}
    if a.ilog and os.path.exists(a.ilog): ilog = {r['id']: r for r in json.load(open(a.ilog))['rows']}
    LIMIT = (sd_live.SU_KO['RETEST'], sd_live.SU_KO['FLIP'])
    for r in rows:
        lid = f"{r['market']}|{r['code']}|{r['tf']}|{r['setting']}|{today}|{r['setup']}|장중"
        if lid in ilog: continue
        ent = float(r['entry']) if r['setup'] in LIMIT and r.get('entry') else float(r['first_price'])
        ilog[lid] = dict(id=lid, market=r['market'], code=r['code'], name=r['name'], tf=r['tf'], setting=r['setting'], setup=r['setup'],
                         entry_date=today, first_seen=r['first_seen'], entry=round(ent, 2), stop=r['stop'], stop_dist=round((r['stop'] / ent - 1) * 100, 2),
                         zone_bottom=r['zone_bottom'], zone_top=r['zone_top'], bt_hit=r.get('bt_hit'), bt_verdict=r.get('bt_verdict_all'),
                         **{k: r.get(k) for k in sd_live.FEAT}, vol_partial=True,
                         source='장중', confirmed=None, status='진행 중', result_ret=0.0, result_days=0, logged_at=f'{today} {now} KST')
    if a.ilog:
        json.dump(dict(rows=list(ilog.values())), open(f'{a.out}/sd_ilog.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    gone = [dict(v, state='사라짐', last_seen=v.get('last_seen', v['first_seen'])) for k, v in prev.items()
            if k not in {r['id'] for r in rows} and v.get('state') != '사라짐']
    gone += [v for k, v in prev.items() if v.get('state') == '사라짐' and k not in {r['id'] for r in rows}]
    for r in rows: r['last_seen'] = now
    out = {'date': today, 'scanned_at': now, 'stocks_scanned': len(fresh), 'rows': rows + gone,
           'meta': [{'label': '기준', 'value': f'{today} {now} KST 장중 시세 기준 잠정 신호 (코스피·코스닥150 {len(fresh)}종목). 처음 잡힌 시각·가격은 장중 기록(sd_ilog.json)에 따로 쌓음.'},
                    {'label': 'sd_intraday.py', 'value': open(__file__).read(), 'type': 'code', 'lang': 'python'}]}
    json.dump(out, open(f'{a.out}/sd_intraday.json', 'w'), ensure_ascii=False)
    print(json.dumps({'date': today, 'scanned_at': now, 'stocks': len(fresh), 'signals': len(rows),
                      'signal_stocks': len({r['code'] for r in rows}), 'gone': len(gone)}, ensure_ascii=False))

if __name__ == '__main__':
    main()
