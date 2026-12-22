"""Stock facts used for 업종 / 시가총액 and the KOSDAQ list (run on GitHub, weekly; writes scripts/meta.json).
  KOSDAQ: the 150 largest KOSDAQ companies by market cap on Naver (stand-in for the official KOSDAQ 150, whose list is only on
          the KRX site, which refuses overseas servers), SPACs left out.
  Korea:  for every KOSPI stock in kr_universe.json and those KOSDAQ stocks, Naver's industry (업종) and listed shares.
  US:     GICS sector / sub-industry from the Wikipedia S&P 500 list, shares outstanding from Yahoo.
Market cap on a given day = listed shares (today) x that day's price."""
import json, os, re, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import io, requests, pandas as pd

H = {'User-Agent': 'Mozilla/5.0'}
HERE = os.path.dirname(os.path.abspath(__file__))

def get(url, enc='euc-kr', tries=3):
    for i in range(tries):
        try:
            r = requests.get(url, headers=H, timeout=30)
            r.encoding = enc
            if r.status_code == 200: return r.text
        except Exception:
            pass
        time.sleep(1 + i)
    return ''

def kosdaq_top_mobile(n=150):
    """Naver mobile API (JSON), list by market value."""
    out = []
    for page in range(1, 4):
        try:
            j = requests.get(f'https://m.stock.naver.com/api/stocks/marketValue/KOSDAQ?page={page}&pageSize=100', headers=H, timeout=30).json()
        except Exception as e:
            print('mobile list failed:', e); break
        for it in j.get('stocks', []):
            code, name = it.get('itemCode'), it.get('stockName', '')
            if not code or '스팩' in name or it.get('stockEndType', 'stock') not in ('stock', None): continue
            out.append((code, name))
        if len(out) >= n: break
    return out[:n]

def kosdaq_top_yahoo(n=150):
    try:
        import yfinance as yf
        from yfinance import EquityQuery
        r = yf.screen(EquityQuery('eq', ['exchange', 'KOE']), sortField='intradaymarketcap', sortAsc=False, size=250)
        out = [(q['symbol'].split('.')[0], q.get('shortName') or q.get('longName') or q['symbol']) for q in r.get('quotes', []) if q['symbol'].endswith('.KQ')]
        return out[:n]
    except Exception as e:
        print('yahoo screen failed:', e); return []

def kosdaq_top(n=150):
    out = []
    for page in range(1, 6):
        t = get(f'https://finance.naver.com/sise/sise_market_sum.naver?sosok=1&page={page}')
        for code, name in re.findall(r'/item/main\.naver\?code=(\d{6})" class="tltle">([^<]+)</a>', t):
            if '스팩' in name or code in [c for c, _ in out]: continue
            out.append((code, name.strip()))
        if len(out) >= n: break
    return out[:n]

def naver_mobile(code):
    """Naver mobile API: industry and listed shares."""
    out = dict(upjong=None, upjong_no=None, shares=None, mcap_eok=None)
    try:
        j = requests.get(f'https://m.stock.naver.com/api/stock/{code}/integration', headers=H, timeout=30).json()
    except Exception:
        return out
    out['upjong_no'] = j.get('industryCode')
    cap_eok, last = None, None
    for it in j.get('totalInfos', []) or []:
        k, v, cd = it.get('key', ''), str(it.get('value', '')), it.get('code', '')
        if '상장주식' in k or cd == 'listedStockCnt':
            try: out['shares'] = int(re.sub(r'[^0-9]', '', v))
            except ValueError: pass
        if cd == 'marketValue' or k == '시총':   # e.g. "1,162조 8,654억" -> 억원
            jo = re.search(r'([\d,]+)조', v); eok = re.search(r'([\d,]+)억', v)
            cap_eok = (int(jo.group(1).replace(',', '')) * 10000 if jo else 0) + (int(eok.group(1).replace(',', '')) if eok else 0)
        if cd == 'lastClosePrice':
            try: last = float(v.replace(',', ''))
            except ValueError: pass
    out['mcap_eok'] = cap_eok
    if not out['shares'] and cap_eok and last: out['shares'] = int(cap_eok * 1e8 / last)
    try:
        b = requests.get(f'https://m.stock.naver.com/api/stock/{code}/basic', headers=H, timeout=30).json()
        out['upjong'] = b.get('industryCodeName') or b.get('industryName') or (b.get('stockItemTotalInfos') and None)
    except Exception:
        pass
    return out

def naver_item(code):
    m = naver_mobile(code)
    if m.get('upjong') and m.get('shares'): return m
    t = get(f'https://finance.naver.com/item/main.naver?code={code}')
    up = re.search(r'type=upjong&(?:amp;)?no=(\d+)"[^>]*>([^<]+)</a>', t)
    sh = re.search(r'상장주식수</th>\s*<td>\s*<em>([\d,]+)</em>', t)
    r = dict(upjong=up.group(2).strip() if up else m.get('upjong'), upjong_no=int(up.group(1)) if up else m.get('upjong_no'),
             shares=int(sh.group(1).replace(',', '')) if sh else m.get('shares'), mcap_eok=m.get('mcap_eok'))
    return r

def yahoo_kr(code, suffix):
    try:
        import yfinance as yf
        t = yf.Ticker(code + suffix); i = {}
        try: i = t.info or {}
        except Exception: pass
        sh = None
        try: sh = int(t.fast_info['shares'])
        except Exception: sh = i.get('sharesOutstanding')
        return dict(y_sector=i.get('sector'), y_industry=i.get('industry'), y_shares=sh)
    except Exception:
        return dict(y_sector=None, y_industry=None, y_shares=None)

def main():
    kr_names = json.load(open(os.path.join(HERE, 'kr_universe.json')))
    # debug: what each source answers for one stock
    try:
        print('mobile integration sample:', str(requests.get('https://m.stock.naver.com/api/stock/005930/integration', headers=H, timeout=30).text)[:600])
        print('mobile basic sample:', str(requests.get('https://m.stock.naver.com/api/stock/005930/basic', headers=H, timeout=30).text)[:600])
    except Exception as e: print('mobile sample failed', e)
    kq = kosdaq_top(150)
    print('kosdaq desktop:', len(kq))
    if len(kq) < 120: kq = kosdaq_top_mobile(150); print('kosdaq mobile:', len(kq))
    if len(kq) < 120: kq = kosdaq_top_yahoo(150); print('kosdaq yahoo:', len(kq))
    kr = {c: dict(name=n, mkt='코스피') for c, n in kr_names.items()}
    for c, n in kq: kr.setdefault(c, dict(name=n, mkt='코스닥'))
    with ThreadPoolExecutor(6) as ex:
        for c, info in zip(list(kr), ex.map(naver_item, list(kr))): kr[c].update(info)
    # industry names for Naver's industry numbers
    names = {}
    for no in sorted({v.get('upjong_no') for v in kr.values() if v.get('upjong_no')}):
        nm = None
        for url in (f'https://m.stock.naver.com/api/stocks/industry/{no}?page=1&pageSize=1',):
            try:
                j = requests.get(url, headers=H, timeout=30).json()
                g = j.get('groupInfo') or {}
                nm = g.get('name') or j.get('industryName') or j.get('name')
                if not names: print('industry sample:', str(j)[:400])
            except Exception as e:
                print('industry name failed', no, e)
            if nm: break
        names[no] = nm
    for v in kr.values():
        if v.get('upjong_no') and not v.get('upjong'): v['upjong'] = names.get(v['upjong_no'])
    print('kr sample:', list(kr.items())[:2])
    sp = pd.read_html(io.StringIO(get('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies', enc='utf-8')))[0]
    us = {s.replace('.', '-'): dict(name=n, sector=g, sub=sb) for s, n, g, sb in zip(sp.Symbol, sp.Security, sp['GICS Sector'], sp['GICS Sub-Industry'])}
    import yfinance as yf
    def shares(t):
        for i in range(3):
            try: return int(yf.Ticker(t).fast_info['shares'])
            except Exception: time.sleep(2 + 2 * i)
        return None
    with ThreadPoolExecutor(3) as ex:
        for t, s in zip(list(us), ex.map(shares, list(us))): us[t]['shares'] = s
    out = dict(asof=dt.date.today().isoformat(), kq150=[c for c, _ in kq], kr=kr, us=us)
    ok_kr = sum(1 for v in kr.values() if v.get('upjong') and v.get('shares')); ok_us = sum(1 for v in us.values() if v.get('shares'))
    print(json.dumps(dict(kosdaq=len(kq), kr=len(kr), kr_with_upjong=ok_kr, us=len(us), us_with_shares=ok_us), ensure_ascii=False))
    if len(kq) < 120 or ok_kr < 700 or len(us) < 450 or ok_us < 400:
        raise SystemExit('meta NOT written: too little data')
    json.dump(out, open(os.path.join(HERE, 'meta.json'), 'w'), ensure_ascii=False, separators=(',', ':'))

if __name__ == '__main__':
    main()
