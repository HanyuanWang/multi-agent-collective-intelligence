"""Inspect current official tab paths without navigating or copying credentials."""
import json,urllib.request,urllib.parse
from browser_cdp import BASE,probe_manual_resume
with urllib.request.urlopen(BASE+'/json/list',timeout=5) as response:tabs=json.load(response)
pages=[{'id':t['id'],'path':urllib.parse.urlsplit(t.get('url','')).path} for t in tabs if t.get('type')=='page' and urllib.parse.urlsplit(t.get('url','')).hostname in ['www.xiaohongshu.com','www.rednote.com']]
print(json.dumps({'pages':pages,'verification':probe_manual_resume()},ensure_ascii=False),flush=True)
