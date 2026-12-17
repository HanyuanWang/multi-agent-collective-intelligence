"""Visible browser navigation from Yuanbao results; no private interfaces."""
import sys,re,json,hashlib
from pathlib import Path
import wi_db as db
import wi_channels as channels
from wi_acquisition import parse_document
from wi_collection_ui import body_admission_reason
from wechat_yuanbao_import import canonical_url

def save_from_search(account,item,start,end,evidence):
 root=db.ROOT.parent/'wechat-collector-core'
 url=canonical_url(item['original_url'])
 old=db.one('SELECT id,title,document FROM articles WHERE url IN (%s,%s)',(url,url.replace('https:','http:',1)))
 if old and not body_admission_reason(old['title'],(old['document'] or {}).get('markdown','')):
  return {'status':'EXISTING','article_id':old['id']}
 # Browser requests obey the same host hold and budget as the HTTP collector.
 try:channels.consume_request('public_wechat',host='mp.weixin.qq.com')
 except channels.ChannelBlocked as e:return {'status':e.channel_state,'error':channels.sanitize(str(e)),'request_sent':False}
 sys.path.insert(0,str(root/'test-deps'))
 from playwright.sync_api import sync_playwright
 from urllib.parse import urlsplit
 discovery=item.get('discovery_url','')
 if urlsplit(discovery).hostname not in ('so.qq.com','www.so.qq.com'):
  return {'status':'FETCH_FAILED','error':'缺少元宝公开结果页链接'}
 with sync_playwright() as p:
  chrome=next(Path(r'C:\Users\23597\AppData\Local\ms-playwright\chromium-1243').rglob('chrome.exe'))
  browser=p.chromium.launch(executable_path=str(chrome),headless=True)
  try:
   page=browser.new_page();page.goto(discovery,wait_until='domcontentloaded',timeout=30000)
   page.wait_for_selector('main a[data-log]',timeout=20000)
   links=page.locator('main a[data-log]');match=None
   for i in range(links.count()):
    a=links.nth(i)
    try:
     if json.loads(a.get_attribute('data-log') or '{}').get('linkid')=='title' and canonical_url(a.get_attribute('href') or '')==url:match=a;break
    except ValueError:continue
   if match is None:return {'status':'MATCH_UNCERTAIN','error':'当前元宝结果页未找到同一原文链接，未替换为其他文章'}
   match.evaluate("a => a.target='_self'");match.click();page.wait_for_load_state('domcontentloaded',timeout=30000)
   try:page.wait_for_selector('#js_content',timeout=10000)
   except Exception:pass
   html=page.content();doc=parse_document(html,page.url,source_kind='wechat')
   if doc['integrity_status']=='ACCESS_RESTRICTED' or re.search('环境异常|完成验证|安全验证|验证码',page.locator('body').inner_text()[:1200]):
    channels.set_state('public_wechat','AUTH_REQUIRED','普通浏览器打开元宝原文后遇到微信验证；暂停采集')
    return {'status':'AUTH_REQUIRED','error':'原文浏览器页面要求验证，未获取正文'}
   norm=lambda s:re.sub(r'\W','',s or '').casefold()
   if norm(doc.get('title'))!=norm(item['title']) or norm(doc.get('publisher'))!=norm(item['account_name']):return {'status':'MATCH_UNCERTAIN','error':'原文标题或公众号与结果不一致'}
   if body_admission_reason(doc.get('title',''),doc.get('markdown','')):return {'status':'FETCH_FAILED','error':'页面没有可用正文，未入库'}
   published=str(doc.get('published_at') or '')[:10]
   if not published or not start<=published<=end:return {'status':'OUT_OF_RANGE','error':'原文日期缺失或与选定日期不符，未入库'}
   doc['url']=url;doc.setdefault('metadata',{}).update(content_source='YUANBAO_LINK_BROWSER',discovery_url=discovery,directory_evidence=evidence)
   out=root/'runtime/yuanbao-body-browser';out.mkdir(parents=True,exist_ok=True)
   path=out/(hashlib.sha256(url.encode()).hexdigest()+'.json');path.write_text(json.dumps(doc,ensure_ascii=False),encoding='utf-8')
   saved=db.save_article(doc)
   return {'status':'SAVED','article_id':saved['id'] if isinstance(saved,dict) else saved}
  finally:browser.close()
