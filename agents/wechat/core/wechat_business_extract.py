from wechat_investor_names import clean_disclosure
"""Business routing over already acquired text; no network or LLM calls.

Only candidate/source-reported observations. Never upgrades raw completeness,
account identity, or independent fact-verification flags.
"""
import re,hashlib,json
import wi_db as db
from psycopg.types.json import Jsonb
from wi_extract import _rules,VERSION as FUNDING_VERSION
from wi_industry_research import analyze_research
from wi_collection_ui import body_admission_reason
from wechat_financing_rules import normalize
from wechat_company_profile import persist_profile
from wechat_event_identity import resolve
from wechat_financing_fields import enrich

def uid(*parts):return hashlib.sha256('|'.join(str(v or '') for v in parts).encode()).hexdigest()[:32]

def document(row):
    doc=dict(row.get('document') or {})
    for k in ('id','title','url','publisher','published_at','integrity_status','content_hash','version'):
        if row.get(k) is not None:doc[k]=row[k]
    text=doc.get('markdown','')
    if body_admission_reason(doc.get('title'),text):return None
    # The split task explicitly authorizes candidate extraction of existing text.
    # This in-memory flag does not change the stored original's analysis flag.
    doc['analysis_allowed']=True
    doc['paragraphs']=[{'id':str(i+1),'text':m.group(),'start':m.start(),'end':m.end()}
                       for i,m in enumerate(re.finditer(r'[^\n]+(?:\n(?!\n)[^\n]+)*',text)) if m.group().strip()]
    return doc

def analyze(row,investment_only=False):
    doc=document(row)
    if not doc:return {'article_id':row['id'],'status':'NO_BODY','investment':None,'research':None}
    funding=_rules(doc)
    research={'ai_context_found':False,'topics':[],'tracks':{'industry':{'related':False}}} if investment_only else analyze_research(doc)
    events=[]
    for fact in funding.get('facts',[]):
        if fact.get('field')!='funding_event':continue
        quote=fact.get('quote','');start=doc['markdown'].find(quote)
        if start<0 or not fact.get('entity_name'):continue
        corrected=normalize(fact,doc['title'],doc.get('publisher',''))
        if corrected:
            start=doc['markdown'].find(corrected['quote'])
            if start>=0:events.append({**corrected,'start_offset':start,'end_offset':start+len(corrected['quote'])})
    # The legacy extractor misses explicit disclosures such as “还宣布获得”.
    # Parse literal sentences through the same strict subject/financing checks.
    seen={(f['entity_name'],f['start_offset'],f['end_offset']) for f in events}
    for m in re.finditer(r'[^。！？\n]+[。！？]?',doc['markdown']):
        if '融资' not in m.group() or len(m.group())>1200:continue
        corrected=normalize({'field':'funding_event','quote':m.group(),'value':{}},doc['title'],doc.get('publisher',''))
        if not corrected:continue
        start=doc['markdown'].find(corrected['quote']);end=start+len(corrected['quote'])
        key=(corrected['entity_name'],start,end)
        if start>=0 and key not in seen:
            events.append({**corrected,'start_offset':start,'end_offset':end});seen.add(key)
    events=[enrich(doc['markdown'],event) for event in events]
    # Broader candidate routing is distinct from a successfully extracted event.
    body=doc['markdown'];ai=research.get('ai_context_found',False) or bool(re.search(r'人工智能|大模型|机器人|具身智能|AI\b|GPU|智能体|机器学习',body,re.I))
    investment_related=ai and bool(events or re.search(r'种子轮|天使轮|Pre[- ]?A|[AB]\+?轮|完成融资|获得投资|领投|跟投|创始团队|科研成果转化|AI产品',body,re.I))
    return {'article_id':row['id'],'content_hash':hashlib.sha256(body.encode()).hexdigest(),
            'status':'SOURCE_REPORTED_CANDIDATE','investment_related':investment_related,
            'research_related':bool(research.get('topics') or research['tracks']['industry']['related']),
            'investment':{'companies':funding.get('companies',[]),'events':events,'facts':funding.get('facts',[]),'method':FUNDING_VERSION},
            'research':research}

def persist(row,result,investment_only=False):
    if result['status']=='NO_BODY':return
    with db.connection() as c:
        for agent in (('investment',) if investment_only else ('research','investment')):
            if result[agent+'_related']:
                c.execute("""INSERT INTO wechat_agent_business.article_memberships(agent_id,article_id,classification)
                VALUES(%s,%s,%s) ON CONFLICT(agent_id,article_id) DO UPDATE SET classification=excluded.classification,classified_at=now()""",
                (agent,row['id'],Jsonb({'status':result['status'],'content_hash':result['content_hash'],'method':'existing-evidence-rules'})))
        if result['research_related'] and not investment_only:
            c.execute("""INSERT INTO wechat_agent_business.research_extractions(article_id,content_hash,extraction)
             VALUES(%s,%s,%s) ON CONFLICT(article_id) DO UPDATE SET content_hash=excluded.content_hash,extraction=excluded.extraction,extracted_at=now()""",
             (row['id'],result['content_hash'],Jsonb(result['research'])))
        if not result['investment_related']:return
        for fact in result['investment']['events']:
            name=fact['entity_name'];company_id=uid('company',re.sub(r'\s+','',name).casefold())
            old=c.execute('SELECT company_id FROM wechat_agent_business.company_aliases WHERE alias=%s',(name,)).fetchone()
            if old:company_id=old['company_id']
            c.execute('INSERT INTO wechat_agent_business.companies(company_id,standard_name) VALUES(%s,%s) ON CONFLICT DO NOTHING',(company_id,name))
            c.execute('INSERT INTO wechat_agent_business.company_aliases(alias,company_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(name,company_id))
            persist_profile(c,row,company_id,name)
            value=clean_disclosure(fact['value']);round_name=value.get('round_normalized') or value.get('round')
            profile={'geography_status':value.get('geography_status','IDENTITY_PENDING'),'source_article_id':row['id'],'company_name_original':name,'verification_status':'SOURCE_REPORTED'}
            if profile['geography_status']=='IDENTITY_PENDING':profile.pop('geography_status')
            else:profile['geography_evidence_article_id']=row['id']
            c.execute("UPDATE wechat_agent_business.companies SET profile=profile || %s,verification_status='SOURCE_REPORTED' WHERE company_id=%s",(Jsonb(profile),company_id))
            # Serialize company-level resolution before creating any event.
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('financing-company:'+company_id,))
            event_id,key=resolve(c,company_id,value,row.get('published_at'),fact['quote'])
            c.execute("""INSERT INTO wechat_agent_business.financing_events(event_id,company_id,dedupe_key,round,event_date,announcement_date,financing_amount,currency,valuation)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(dedupe_key) DO NOTHING""",
             (event_id,company_id,key,round_name,value.get('event_date'),row.get('published_at'),value.get('amount_original'),value.get('currency'),value.get('post_money_valuation') or value.get('pre_money_valuation')))
            c.execute("UPDATE wechat_agent_business.financing_events SET disclosure=%s,valuation=COALESCE(%s,valuation),fund_use=COALESCE(%s,fund_use),cumulative_financing=COALESCE(%s,cumulative_financing),registered_capital=COALESCE(%s,registered_capital),verification_status=CASE WHEN %s='HISTORICAL_REFERENCE' THEN 'HISTORICAL_REFERENCE' ELSE 'SOURCE_REPORTED' END WHERE event_id=%s",(Jsonb(value),value.get('valuation'),value.get('fund_use'),value.get('cumulative_financing'),value.get('registered_capital'),value.get('temporal_context'),event_id))
            c.execute('INSERT INTO wechat_agent_business.financing_disclosures(event_id,article_id,disclosure,content_hash) VALUES(%s,%s,%s,%s) ON CONFLICT(event_id,article_id) DO UPDATE SET disclosure=excluded.disclosure,content_hash=excluded.content_hash',(event_id,row['id'],Jsonb(value),result['content_hash']))
            for investor in value.get('investor_roles',[]):
                iid=uid('investor',investor['name'].casefold())
                c.execute('INSERT INTO wechat_agent_business.investors(investor_id,name) VALUES(%s,%s) ON CONFLICT DO NOTHING',(iid,investor['name']))
                c.execute("""INSERT INTO wechat_agent_business.company_investors(company_id,investor_id,event_id,role) VALUES(%s,%s,%s,%s)
                 ON CONFLICT(event_id,investor_id) DO UPDATE SET role=CASE
                 WHEN wechat_agent_business.company_investors.role IN ('UNSPECIFIED','UNDISCLOSED') THEN excluded.role
                 WHEN excluded.role IN ('UNSPECIFIED','UNDISCLOSED') THEN wechat_agent_business.company_investors.role
                 WHEN excluded.role=wechat_agent_business.company_investors.role THEN excluded.role ELSE 'CONFLICT' END""",(company_id,iid,event_id,investor['role']))
            for evidence in fact.get('field_evidence',[]):
                c.execute('''INSERT INTO wechat_agent_business.financing_evidence(evidence_id,event_id,article_id,field_name,quote,start_offset,end_offset,content_hash,extraction_method)
                 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                 (uid(event_id,row['id'],evidence['field'],evidence['start_offset']),event_id,row['id'],evidence['field'],evidence['quote'],evidence['start_offset'],evidence['end_offset'],result['content_hash'],'event-adjacent-disclosures-1'))
            c.execute("""INSERT INTO wechat_agent_business.financing_evidence(evidence_id,event_id,article_id,field_name,quote,start_offset,end_offset,content_hash,extraction_method)
             VALUES(%s,%s,%s,'funding_event',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
             (uid(event_id,row['id'],fact['start_offset']),event_id,row['id'],fact['quote'],fact['start_offset'],fact['end_offset'],result['content_hash'],fact.get('method',FUNDING_VERSION)))

