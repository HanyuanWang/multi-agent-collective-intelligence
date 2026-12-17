"""Import short excerpts actually read from public primary pages via the connected web reader."""
import json,uuid
import pg_store as s
from public_verify import source
pages=[{'company':'厘清智能','url':'https://shunwei.com/news/2751','title':'顺为6月回顾','text':'2026-08-24\n近日，厘清智能完成种子轮融资金额高达数亿元','fields':{'name':'厘清智能','round_disclosed':'种子轮','amount_disclosed_text':'数亿元','source_publication_date':'2026-08-24'},'locator':'primary_page:厘清智能段落及文章日期;via=connected_web_reader'},{'company':'厘清智能','url':'https://www.litchibot.com/','title':'厘清智能 — Let Intelligence Flow','text':'厘清智能致力于构建 Physical AI 时代的智能基础设施','fields':{'name':'厘清智能','business_self_description':'Physical AI'},'locator':'primary_page:关于我们;via=connected_web_reader'}]
added=0
with s.db() as c:
 for page in pages:
  companies=c.execute('SELECT id,website FROM companies WHERE name=%s AND merged_into IS NULL',(page['company'],)).fetchall()
  if len(companies)!=1:continue
  cid=companies[0]['id'];sid=source(c,page['url'],'connected_web_reader_primary_excerpt',page['title'],page['text'])
  for field,value in page['fields'].items():
   if value not in page['text']:raise ValueError('FIELD_WITHOUT_EXCERPT')
   if c.execute('SELECT 1 FROM field_verifications WHERE company_id=%s AND event_id IS NULL AND source_id=%s AND field=%s',(cid,sid,field)).fetchone():continue
   c.execute('INSERT INTO field_verifications(id,company_id,field,observed_value,status,source_id,quote,locator) VALUES(%s,%s,%s,%s,%s,%s,NULL,%s)',(uuid.uuid4(),cid,field,value,'primary_reader_disclosure_pending_live_fetch_and_event_identity',sid,page['locator']+';quote=verification_sources.content'))
   added+=1
  if page['url']=='https://www.litchibot.com/' and not companies[0]['website']:c.execute('UPDATE companies SET website=%s WHERE id=%s AND website IS NULL',(page['url'],cid))
 c.execute("INSERT INTO job_logs(status,detail) VALUES('connected_primary_reader_evidence',%s)",(json.dumps({'fields_added':added,'urls':[p['url'] for p in pages],'retrieval_channel':'connected web reader full public page; short excerpt retained','local_live_fetch_failed_separately_logged':True,'seed_not_merged_with_angel':True,'verified_event_created':False},ensure_ascii=False),))
print(json.dumps({'primary_excerpt_fields_added':added,'retrieval_channel':'connected_web_reader','whole_event_verified':False},ensure_ascii=True))