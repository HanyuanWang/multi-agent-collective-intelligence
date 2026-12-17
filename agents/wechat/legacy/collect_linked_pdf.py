"""Persist and execute one explicit missing linked document through normal guards."""
import sys,json,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_worker as worker
from bs4 import BeautifulSoup
from urllib.parse import urlsplit,urljoin

parent=db.one('SELECT * FROM articles WHERE id=%s',('c476381ac0114a8a913ba066cb6dc81a',))
if not parent or parent['document'].get('metadata',{}).get('content_storage_allowed') is not True:
    raise RuntimeError('缺少原页面及存储权限')
node=BeautifulSoup(parent['document'].get('html',''),'html.parser').select_one('[data-pdf-url]')
if not node:raise RuntimeError('原页面未保留明确的PDF链接')
url=urljoin(parent['url'],node['data-pdf-url'])
if urlsplit(url).scheme!='https' or urlsplit(url).hostname!='lsvp.com' or not urlsplit(url).path.endswith('.pdf'):
    raise RuntimeError('PDF不是原页面同源的普通HTTPS文件，未请求')
source=db.one("SELECT source_id FROM jobs WHERE result->>'article_id'=%s ORDER BY updated_at DESC LIMIT 1",(parent['id'],))
job=db.enqueue('acquire',{'url':url,'source_kind':'official','store_content':True,'allow_model':False,
    'parent_article_id':parent['id'],'source_link_type':'explicit_data_pdf_url',
    'parent_html_sha256':hashlib.sha256(parent['document']['html'].encode()).hexdigest()},
    'linked-public-pdf:'+hashlib.sha256(url.encode()).hexdigest(),(source or {}).get('source_id'))
claimed=db.one("""UPDATE jobs SET status='running',attempts=attempts+1,worker_token=%s,
    lease_until=now()+interval '5 minutes',updated_at=now() WHERE id=%s AND NOT paused
    AND status IN ('queued','retry_wait') AND attempts<max_attempts RETURNING *""",(worker.WORKER_TOKEN,job['id']))
if claimed:worker.run_job(claimed)
receipt=db.one('SELECT id,status,channel_id,blocked_state,network_attempts,result FROM jobs WHERE id=%s',(job['id'],))
print(json.dumps(receipt,ensure_ascii=False,default=str))
