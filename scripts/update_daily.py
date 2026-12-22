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
try:   # a data source that returns an older last day than we already show (e.g. Yahoo's blank bar for the last day) must not move the page back
    prev = json.load(open(os.path.join(D, 'summary.json')))['rows'][0]
    back = [k for k in ('asof_kr', 'asof_us', 'asof_kq') if prev.get(k) and s.get(k) and s[k] < prev[k]]
    if back:
        print('NOT UPDATED: last day went back', {k: (prev[k], s[k]) for k in back}); sys.exit(1)
except (OSError, KeyError, IndexError, ValueError):
    pass
if os.path.exists(os.path.join(out, 'sd_ilog.json')): shutil.copy(os.path.join(out, 'sd_ilog.json'), os.path.join(D, 'sd_ilog.json'))
for src, dst in [('current.json', 'current.json'), ('log.json', 'log.json'), ('summary_rows.json', 'summary.json'),
                 ('calibration_live.json', 'calibration_live.json'), ('sd_current.json', 'sd_current.json'), ('sd_log.json', 'sd_log.json')]:
    shutil.copy(os.path.join(out, src), os.path.join(D, dst))
if cases:
    ci = {mk: json.load(open(os.path.join(out, 'cases', f'{mk}_index.json'))) for mk in ('kr', 'us')}
    if len(ci['kr']['rows']) >= 600 and len(ci['us']['rows']) >= 400:
        shutil.rmtree(os.path.join(D, 'cases'), ignore_errors=True); shutil.copytree(os.path.join(out, 'cases'), os.path.join(D, 'cases'))
    else: print('cases NOT updated: too few stocks')
print(json.dumps(s, ensure_ascii=False))
