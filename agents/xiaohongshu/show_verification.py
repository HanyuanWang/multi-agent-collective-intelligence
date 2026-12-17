import json,urllib.request,urllib.parse
from browser_cdp import CDP,BASE
with urllib.request.urlopen(BASE+'/json/list',timeout=5) as r:tabs=json.load(r)
for tab in tabs:
 url=tab.get('url','')
 if tab.get('type')=='page' and any(x in url for x in ['/captcha','/website-login','/security']):
  c=CDP(tab)
  try:c.call('Page.bringToFront');print('Verification page brought forward:',urllib.parse.urlsplit(url).netloc+urllib.parse.urlsplit(url).path,flush=True)
  finally:c.ws.close()
  break
else:print('No visible verification target located; open dedicated Chrome to inspect the stopped source',flush=True)
