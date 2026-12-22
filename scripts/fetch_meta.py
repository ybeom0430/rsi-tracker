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

def kosdaq_top(n=150):
    out = []
    for page in range(1, 6):
        t = get(f'https://finance.naver.com/sise/sise_market_sum.naver?sosok=1&page={page}')
        for code, name in re.findall(r'/item/main\.naver\?code=(\d{6})" class="tltle">([^<]+)</a>', t):
            if '스팩' in name or code in [c for c, _ in out]: continue
            out.append((code, name.strip()))
        if len(out) >= n: break
    return out[:n]

def naver_item(code):
    t = get(f'https://finance.naver.com/item/main.naver?code={code}')
    up = re.search(r'type=upjong&(?:amp;)?no=(\d+)"[^>]*>([^<]+)</a>', t)
    sh = re.search(r'상장주식수</th>\s*<td>\s*<em>([\d,]+)</em>', t)
    return dict(upjong=up.group(2).strip() if up else None, upjong_no=int(up.group(1)) if up else None,
                shares=int(sh.group(1).replace(',', '')) if sh else None)

def main():
    kr_names = json.load(open(os.path.join(HERE, 'kr_universe.json')))
    kq = kosdaq_top(150)
    kr = {c: dict(name=n, mkt='코스피') for c, n in kr_names.items()}
    for c, n in kq: kr.setdefault(c, dict(name=n, mkt='코스닥'))
    with ThreadPoolExecutor(6) as ex:
        for c, info in zip(list(kr), ex.map(naver_item, list(kr))): kr[c].update(info)
    sp = pd.read_html(io.StringIO(get('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies', enc='utf-8')))[0]
    us = {s.replace('.', '-'): dict(name=n, sector=g, sub=sb) for s, n, g, sb in zip(sp.Symbol, sp.Security, sp['GICS Sector'], sp['GICS Sub-Industry'])}
    import yfinance as yf
    def shares(t):
        try: return int(yf.Ticker(t).fast_info['shares'])
        except Exception: return None
    with ThreadPoolExecutor(6) as ex:
        for t, s in zip(list(us), ex.map(shares, list(us))): us[t]['shares'] = s
    out = dict(asof=dt.date.today().isoformat(), kq150=[c for c, _ in kq], kr=kr, us=us)
    ok_kr = sum(1 for v in kr.values() if v.get('upjong')); ok_us = sum(1 for v in us.values() if v.get('shares'))
    print(json.dumps(dict(kosdaq=len(kq), kr=len(kr), kr_with_upjong=ok_kr, us=len(us), us_with_shares=ok_us), ensure_ascii=False))
    if len(kq) < 120 or ok_kr < 700 or len(us) < 450:
        raise SystemExit('meta NOT written: too little data')
    json.dump(out, open(os.path.join(HERE, 'meta.json'), 'w'), ensure_ascii=False, separators=(',', ':'))

if __name__ == '__main__':
    main()
