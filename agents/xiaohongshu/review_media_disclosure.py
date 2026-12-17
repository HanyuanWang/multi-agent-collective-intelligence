"""Evidence-only comparison to an actual public media disclosure, no event upgrades."""
import argparse,json,re
import pg_store as s
from public_verify import fetch,source
from public_evidence_review import save_field

def review(company,url):
 with s.db() as c:rows=c.execute('SELECT id FROM companies WHERE name=%s AND merged_into IS NULL',(company,)).fetchall()
 if len(rows)!=1:return {'status':'company_identity_ambiguous','company':company}
 title,content,soup=fetch(url)
 paragraphs=[p.get_text(' ',strip=True) for p in soup.select('p')]
 funding=next((p for p in paragraphs if company.casefold() in p.casefold() and '完成' in p and '融资' in p and len(p)<1800),None)
 if not funding:return {'status':'no_full_article_funding_evidence'}
 roles=[p for p in paragraphs if '领投' in p and len(p)<800]
 excerpt=title+'\n'+funding+'\n'+'\n'.join(roles[:1]);cid=rows[0]['id'];added=0
 with s.db() as c:
  sid=source(c,url,'media_original_report_candidate',title,excerpt)
  added+=save_field(c,cid,None,'name',company,company,'media_name_context_identity_pending',sid,funding)
  events=c.execute("SELECT * FROM investment_events WHERE company_id=%s AND announcement_status NOT LIKE 'duplicate_of:%%'",(cid,)).fetchall()
  for event in events:
   # A matching round is required; vague amounts stay textual, never numeric guesses.
   if not event['round'] or event['round'] not in funding:continue
   for field in ['round','amount_text']:
    claimed=event[field]
    if claimed and claimed in funding:added+=save_field(c,cid,event['id'],field,claimed,claimed,'media_text_match_identity_pending',sid,funding)
   for investor in event['investors'] or []:
    if not isinstance(investor,str):continue
    quote=next((p for p in [funding]+roles if investor in p),None)
    if not quote:continue
    added+=save_field(c,cid,event['id'],'investor',investor,investor,'media_text_match_identity_pending',sid,quote)
    if re.search(re.escape(investor)+r'.{0,5}领投',quote):added+=save_field(c,cid,event['id'],'investor_role',investor,'lead','media_text_match_identity_pending',sid,quote)
  c.execute("INSERT INTO job_logs(status,detail) VALUES('public_media_field_review',%s)",(json.dumps({'company':company,'url':url,'fields_added':added,'lineage':'Single media disclosure; syndication is not independent confirmation','event_verified':False},ensure_ascii=False),))
 return {'status':'source_fields_saved','fields_added':added,'event_verified':False}

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--company',required=True);parser.add_argument('--url',required=True);args=parser.parse_args()
 print(json.dumps(review(args.company,args.url),ensure_ascii=False),flush=True)
