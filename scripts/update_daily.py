"""Daily update (run after the close, e.g. 07:43 KST Tue-Sat): recompute both trackers and write the site's data files.
  python scripts/update_daily.py
Reads the running logs from data/log.json and data/sd_log.json, writes new data/*.json, and refuses to write if a check fails."""
import json, os, subprocess, sys, datetime as dt, shutil, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'data')
out = tempfile.mkdtemp()
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
cases = (now.weekday() == 5 or '--cases' in sys.argv or not os.path.exists(os.path.join(D, 'cases', 'kr_index.json')))   # Saturday morning run (both markets closed for the week)
cmd = [sys.executable, os.path.join(ROOT, 'scripts', 'tracker_daily.py'), '--out', out,
       '--log', os.path.join(D, 'log.json'), '--sdlog', os.path.join(D, 'sd_log.json'), '--ilog', os.path.join(D, 'sd_ilog.json')]
if cases: cmd += ['--cases', os.path.join(out, 'cases')]
subprocess.run(cmd, check=True)
s = json.load(open(os.path.join(out, 'summary.json')))
today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
def n(p): return len(json.load(open(p))['rows'])
bad = []
for k in ('asof_kr', 'asof_us'):
    if (today - dt.date.fromisoformat(s[k])).days > 5: bad.append(f'{k} {s[k]} is old')
if s['in_zone'] <= 0 or s['sd_stocks'] <= 0: bad.append('no zones found')
if s['kr_stocks'] < 700 or s['us_stocks'] < 450: bad.append(f"too few stocks kr {s['kr_stocks']} us {s['us_stocks']}")
if n(os.path.join(out, 'log.json')) < n(os.path.join(D, 'log.json')): bad.append('log got shorter')
if n(os.path.join(out, 'sd_log.json')) < n(os.path.join(D, 'sd_log.json')): bad.append('sd_log got shorter')
if bad:
    print('NOT UPDATED:', '; '.join(bad)); sys.exit(1)
def carry_over(out, D):
    """A market whose data came back older than what the page already shows (Yahoo's blank newest US bar in the Korean
    afternoon), or did not come at all, keeps yesterday's good rows and records; the other markets still update."""
    try: prev = json.load(open(os.path.join(D, 'summary.json')))['rows'][0]
    except (OSError, KeyError, IndexError, ValueError): return []
    sm = json.load(open(os.path.join(out, 'summary_rows.json'))); new = sm['rows'][0]
    KO = {'asof_kr': '코스피', 'asof_us': '미국 S&P500', 'asof_kq': '코스닥150'}
    back = [k for k in KO if prev.get(k) and (not new.get(k) or new[k] < prev[k])]
    if not back: return []
    mk = {KO[k] for k in back}
    for f in ('current.json', 'log.json', 'sd_current.json', 'sd_log.json'):
        j = json.load(open(os.path.join(out, f))); o = json.load(open(os.path.join(D, f)))
        j['rows'] = [r for r in j['rows'] if r['market'] not in mk] + [r for r in o['rows'] if r['market'] in mk]
        json.dump(j, open(os.path.join(out, f), 'w'), ensure_ascii=False)
    cur = json.load(open(os.path.join(out, 'current.json')))['rows']; sd = json.load(open(os.path.join(out, 'sd_current.json')))['rows']
    sig = [r for r in sd if r['state'] == '오늘 매수 신호']
    new.update({k: prev[k] for k in back})
    new.update(in_zone=len(cur), in_zone_stocks=len({r['code'] for r in cur}), sd_stocks=len({r['code'] for r in sd}),
               sd_signals=len(sig), sd_signal_stocks=len({r['code'] for r in sig}))
    json.dump(sm, open(os.path.join(out, 'summary_rows.json'), 'w'), ensure_ascii=False)
    print('CARRIED OVER (source gave older data):', {k: prev[k] for k in back})
    return back
carry_over(out, D)
have = {r['market'] for r in json.load(open(os.path.join(out, 'sd_current.json')))['rows']}
if not {'코스피', '미국 S&P500'} <= have:
    print('NOT UPDATED: a whole market is missing', have); sys.exit(1)
if os.path.exists(os.path.join(out, 'sd_ilog.json')): shutil.copy(os.path.join(out, 'sd_ilog.json'), os.path.join(D, 'sd_ilog.json'))
for src, dst in [('current.json', 'current.json'), ('log.json', 'log.json'), ('summary_rows.json', 'summary.json'),
                 ('calibration_live.json', 'calibration_live.json'), ('sd_current.json', 'sd_current.json'), ('sd_log.json', 'sd_log.json')]:
    shutil.copy(os.path.join(out, src), os.path.join(D, dst))
if cases:   # chart files, market by market: replace only with a full set that is not older
    for mk, least in (('kr', 600), ('kq', 100), ('us', 400)):
        f = os.path.join(out, 'cases', f'{mk}_index.json'); g = os.path.join(D, 'cases', f'{mk}_index.json')
        if not os.path.exists(f): print('cases NOT updated:', mk, 'missing'); continue
        j = json.load(open(f)); old = json.load(open(g))['asof'] if os.path.exists(g) else ''
        if len(j['rows']) < least or j['asof'] < old: print('cases NOT updated:', mk, len(j['rows']), j['asof'], old); continue
        shutil.rmtree(os.path.join(D, 'cases', mk), ignore_errors=True)
        shutil.copytree(os.path.join(out, 'cases', mk), os.path.join(D, 'cases', mk))
        for x in ('index', 'recent'): shutil.copy(os.path.join(out, 'cases', f'{mk}_{x}.json'), os.path.join(D, 'cases', f'{mk}_{x}.json'))
        print('cases updated:', mk, j['asof'])
    # weekly refresh of industries, share counts and the KOSDAQ list, after the prices so its requests cannot slow them down
    try: subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', 'fetch_meta.py')], timeout=1200)
    except subprocess.TimeoutExpired: print('meta NOT refreshed: timed out (last week\'s file stays)')
print(json.dumps(s, ensure_ascii=False))
