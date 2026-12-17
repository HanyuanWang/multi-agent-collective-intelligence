import urllib.request,json
from pathlib import Path
with urllib.request.urlopen('http://127.0.0.1:18777/api/coverage',timeout=10) as r:d=json.load(r)
Path(__file__).with_name('runtime').joinpath('live-pg-health.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
print('Live API verified, raw notes:',d['counts']['raw_notes'])
