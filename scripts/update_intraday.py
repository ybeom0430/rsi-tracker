"""Intraday update (KOSPI market hours): recompute provisional RSI supply/demand signals into data/sd_intraday.json.
  python scripts/update_intraday.py     (exits 2 without writing on a market holiday)"""
import json, os, subprocess, sys, tempfile, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'data'); S = os.path.join(ROOT, 'scripts')
import datetime as dt
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
if now.weekday() >= 5 or not ((9, 0) <= (now.hour, now.minute) <= (15, 40)):   # a late scheduled run outside market hours
    print('NOT UPDATED: outside KOSPI market hours', now.strftime('%H:%M')); sys.exit(2)
out = tempfile.mkdtemp()
r = subprocess.run([sys.executable, os.path.join(S, 'sd_intraday.py'), '--out', out, '--prev', os.path.join(D, 'sd_intraday.json'),
                    '--stats', os.path.join(S, 'sd_stats.json'), '--ilog', os.path.join(D, 'sd_ilog.json')], check=True, capture_output=True, text=True)
info = json.loads(r.stdout.strip().splitlines()[-1]); print(json.dumps(info, ensure_ascii=False))
if info['stocks'] < 500:
    print('NOT UPDATED: market closed or no prices'); sys.exit(2)
shutil.copy(os.path.join(out, 'sd_intraday.json'), os.path.join(D, 'sd_intraday.json'))
if os.path.exists(os.path.join(out, 'sd_ilog.json')): shutil.copy(os.path.join(out, 'sd_ilog.json'), os.path.join(D, 'sd_ilog.json'))
