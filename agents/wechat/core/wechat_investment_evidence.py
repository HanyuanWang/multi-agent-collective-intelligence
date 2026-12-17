"""Investment evidence business layer; no remote requests or raw mutations."""
import hashlib,json,re
from contextlib import nullcontext
from psycopg.types.json import Jsonb
import wi_db as db
from wechat_financing_rules import normalize
from wechat_event_identity import identity

VERSION='investment-evidence-20261119-2'
AI=re.compile(r'人工智能|大模型|机器人|具身智能|\bAI\b|智能体|机器学习|GPU|AI芯片',re.I)

def startup_observation(quote):
    # Invitations and recruitment criteria describe a target audience, not an
    # observed startup. Apply to each span, never discard a whole article.
    if re.search(r'参选条件|参评条件|报名条件|评选出|征集.{0,20}(?:创业公司|初创企业)|任职要求|岗位职责|工作职责|招聘要求',quote):return False
    if re.search(r'(?:寻找|招募|欢迎|邀请|面向).{0,20}(?:创业公司|初创企业|创始团队)',quote):return False
    return bool(AI.search(quote) and re.search(r'创办|成立.*公司|创业公司|初创企业|科研成果转化|创始团队',quote))
def uid(*parts):return hashlib.sha256('|'.join(str(v or '') for v in parts).encode()).hexdigest()[:32]
def classify(title,text,publisher=''):
    """Evidence-bearing multi-label classification; title is never an evidence quote."""
    spans=[];labels=set()
    for m in re.finditer(r'[^。！？\n]+[。！？]?',text):
        quote=m.group()
        if not quote.strip() or len(quote)>1200:continue
        fact=normalize({'quote':quote,'value':{}},title,publisher) if '融资' in quote else None
        if fact:
            offset=text.find(fact['quote'],m.start(),m.end())
            if offset>=0:
                labels.add('A');spans.append({'category':'A','company_name':fact['entity_name'],'quote':fact['quote'],'start':offset,'end':offset+len(fact['quote'])})
        elif re.search(r'我们(?:已|曾)?投资(?:了)?|投资组合(?:新增|企业)|宣布投资|被投企业|所投企业|投资过',quote):
            labels.add('B');spans.append({'category':'B','quote':quote,'start':m.start(),'end':m.end()})
        elif startup_observation(quote):
            labels.add('C');spans.append({'category':'C','quote':quote,'start':m.start(),'end':m.end()})
    labels=sorted(labels) or ['D']
    return {'category':labels[0],'labels':labels,'reasons':spans,'ai_context':bool(AI.search(text))}

SECTOR_MAP={'制造业AI':'vertical','AI营销':'enterprise','AI自进化':'agent','大模型':'models',
 '脑机接口':'vertical','具身智能':'embodied','机器人':'embodied','AI for Science':'science',
 'AI芯片':'infrastructure','AI开发工具':'devtools'}
from wechat_company_sector import LABELS
SECTOR_MAP.update({label:sector for sector,label in LABELS.items()})

def sector_from_profile(company):
    evidence=(company.get('profile') or {}).get('structured_field_evidence',{}).get('ai_track',[])
    mapped=[(SECTOR_MAP[e['value']],e) for e in evidence if e.get('value') in SECTOR_MAP and e.get('article_id') and e.get('quote')]
    unique={s for s,e in mapped}
    # Multiple possible core activities remain pending, not an arbitrary first keyword.
    return (next(iter(unique)),[e for s,e in mapped]) if len(unique)==1 else (None,[])

def assess(e,official=False,media=False):
    complete=e['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE','TEXT_COMPLETE_ASSETS_PARTIAL','FULL_TEXT')
    explicit=e['field_name']=='funding_event' and bool(normalize({'quote':e['quote'],'value':{}},e['title'],e['publisher']))
    grade='E1' if official and explicit and complete else 'E2' if media and explicit and complete else 'E4'
    return {'grade':grade,'explicit':explicit,'complete':complete}

def backfill(article_ids=None, connection=None):
    """Finalize only the requested raw articles, within caller transaction if supplied."""
    scoped=article_ids is not None
    article_ids=list(dict.fromkeys(article_ids or []))
    if scoped and not article_ids:return {"classified_articles":0,"new_mentions":0,"assessed_evidence":0}
    report={'classified_articles':0,'new_mentions':0,'assessed_evidence':0,'source_candidates_added':0}
    with (nullcontext(connection) if connection is not None else db.connection()) as c:
        # Scope is existing authorized business articles, not all old imported leads.
        rows=c.execute('''SELECT DISTINCT a.id,a.title,a.publisher,a.content_hash,a.document FROM articles a
         JOIN wechat_agent_business.article_memberships m ON m.article_id=a.id
         WHERE (NOT %s OR a.id=ANY(%s))''',(scoped,article_ids)).fetchall()
        for row in rows:
            text=(row['document'] or {}).get('markdown','')
            if not text.strip():continue
            result=classify(row['title'],text,row['publisher'])
            from wechat_investment_relationships import persist as persist_relationships
            report['new_relationships']=report.get('new_relationships',0)+persist_relationships(c,row)
            c.execute('''INSERT INTO wechat_agent_business.article_financing_classifications(article_id,content_hash,category,labels,reasons,extraction_method)
             VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(article_id) DO UPDATE SET content_hash=excluded.content_hash,category=excluded.category,
             labels=excluded.labels,reasons=excluded.reasons,extraction_method=excluded.extraction_method,classified_at=now()''',
             (row['id'],row['content_hash'],result['category'],Jsonb(result['labels']),Jsonb(result['reasons']),VERSION))
            report['classified_articles']+=1
            for span in result['reasons']:
                name=span.get('company_name')
                if not name:continue
                assert text[span['start']:span['end']]==span['quote']
                match=c.execute('SELECT company_id FROM wechat_agent_business.company_aliases WHERE alias=%s',(name,)).fetchone()
                r=c.execute('''INSERT INTO wechat_agent_business.article_company_mentions(mention_id,article_id,company_id,company_name,
                 mention_type,evidence_text,start_offset,end_offset,content_hash,extraction_method)
                 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING mention_id''',
                 (uid(row['id'],row['content_hash'],span['start'],name),row['id'],match['company_id'] if match else None,name,span['category'],span['quote'],span['start'],span['end'],row['content_hash'],VERSION)).fetchone()
                report['new_mentions']+=bool(r)
        sources=c.execute('''SELECT s.*,a.matched_name FROM wechat_agent_business.investment_sources s
          LEFT JOIN alpha_whitelist_accounts a USING(whitelist_id)''').fetchall()
        official={s['matched_name'] for s in sources if s['official_identity_status']=='VERIFIED'}
        media={r['matched_name'] for r in c.execute("SELECT matched_name FROM alpha_whitelist_accounts WHERE identity_status='MATCHED' AND account_type='A'").fetchall()}
        evidence=c.execute('''SELECT f.*,a.title,a.publisher,a.integrity_status,a.document,a.source_kind,
         a.content_hash raw_hash FROM wechat_agent_business.financing_evidence f JOIN articles a ON a.id=f.article_id
         WHERE (NOT %s OR a.id=ANY(%s))''',(scoped,article_ids)).fetchall()
        invalid=[]
        for e in evidence:
            text=(e['document'] or {}).get('markdown','')
            if text[e['start_offset']:e['end_offset']]!=e['quote'] or e['content_hash']!=e['raw_hash']:
                invalid.append(e['evidence_id']);continue
            a=assess(e,e['publisher'] in official,e['publisher'] in media)
            c.execute('''INSERT INTO wechat_agent_business.financing_evidence_assessments(evidence_id,evidence_grade,financing_explicit,body_status,source_type,rationale)
             VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(evidence_id) DO UPDATE SET evidence_grade=excluded.evidence_grade,
             financing_explicit=excluded.financing_explicit,body_status=excluded.body_status,source_type=excluded.source_type,rationale=excluded.rationale,assessed_at=now()''',
             (e['evidence_id'],a['grade'],a['explicit'],e['integrity_status'],'WECHAT',Jsonb({'method':VERSION,'official_verified':e['publisher'] in official,'independent_verification':False,'body_complete':a['complete']})))
            report['assessed_evidence']+=1
        report['invalid_or_outdated_evidence']=invalid
        companies=c.execute('''SELECT * FROM wechat_agent_business.companies co WHERE NOT %s OR EXISTS
         (SELECT 1 FROM wechat_agent_business.financing_events ev JOIN wechat_agent_business.financing_evidence f USING(event_id)
          WHERE ev.company_id=co.company_id AND f.article_id=ANY(%s))''',(scoped,article_ids)).fetchall()
        report['primary_sector_assigned']=0
        report['primary_sector_review_required']=0
        for company in companies:
            from wechat_company_sector import persist_assignment
            assignment=persist_assignment(c,company['company_id'])
            report['primary_sector_assigned' if assignment['primary_sector'] else 'primary_sector_review_required']+=1
            # Exact brand-name matches are suggestions, never verified registry identities.
            for master in c.execute('SELECT id,name,legal_name,registry_id FROM public.companies WHERE name=%s OR legal_name=%s',(company['standard_name'],company['standard_name'])).fetchall():
                c.execute('''INSERT INTO wechat_agent_business.company_registry_links(company_id,registry,registry_company_id,match_status,match_basis,evidence)
                 VALUES(%s,'investment-os',%s,'IDENTITY_PENDING','EXACT_NAME_ONLY',%s) ON CONFLICT DO NOTHING''',
                 (company['company_id'],str(master['id']),Jsonb({'name':master['name'],'legal_name':master['legal_name']})))
        # Audit old month-based merges without silently splitting or deleting history.
        events=c.execute("""SELECT event_id,company_id FROM wechat_agent_business.financing_events ev WHERE verification_status='SOURCE_REPORTED'
         AND (NOT %s OR EXISTS(SELECT 1 FROM wechat_agent_business.financing_evidence f WHERE f.event_id=ev.event_id AND f.article_id=ANY(%s)))""",(scoped,article_ids)).fetchall()
        for event in events:
            disclosures=c.execute('''SELECT d.article_id,d.disclosure,a.published_at,f.quote
             FROM wechat_agent_business.financing_disclosures d JOIN articles a ON a.id=d.article_id
             JOIN wechat_agent_business.financing_evidence f ON f.event_id=d.event_id AND f.article_id=d.article_id
             WHERE d.event_id=%s AND f.field_name='funding_event' ''',(event['event_id'],)).fetchall()
            keys={identity(event['company_id'],x['disclosure'],x['published_at'],x['quote']) for x in disclosures}
            if len({x['article_id'] for x in disclosures})>1 and len(keys)>1:
                c.execute('''INSERT INTO wechat_agent_business.financing_conflicts(conflict_id,event_id,field_name,observations)
                 VALUES(%s,%s,'EVENT_IDENTITY',%s) ON CONFLICT DO NOTHING''',
                 (uid('event-identity-v2',event['event_id']),event['event_id'],Jsonb({'reason':'旧版按月份归并，缺少足以确认同一事件的共同证据；保留历史，等待复核。','disclosures':[{**x,'published_at':str(x['published_at'])} for x in disclosures]})))
        c.execute('''UPDATE wechat_agent_business.financing_evidence_assessments a SET conflict_status='REVIEW_PENDING'
         FROM wechat_agent_business.financing_evidence e WHERE a.evidence_id=e.evidence_id AND EXISTS
         (SELECT 1 FROM wechat_agent_business.financing_conflicts f WHERE f.event_id=e.event_id AND f.status='REVIEW_PENDING') AND (NOT %s OR e.article_id=ANY(%s))''',(scoped,article_ids))
        if scoped:
            report['article_ids']=article_ids
            report['processed_companies']=len(companies)
            report['processed_events']=len(events)
            return report
        report['categories']=c.execute('SELECT category,count(*) n FROM wechat_agent_business.article_financing_classifications GROUP BY category ORDER BY category').fetchall()
        report['grades']=c.execute('SELECT evidence_grade,count(*) n FROM wechat_agent_business.financing_evidence_assessments GROUP BY evidence_grade ORDER BY evidence_grade').fetchall()
        report['sectors']=c.execute('SELECT primary_sector,sector_status,count(*) n FROM wechat_agent_business.companies GROUP BY primary_sector,sector_status ORDER BY primary_sector').fetchall()
        report['linked_master_candidates']=c.execute('SELECT count(*) n FROM wechat_agent_business.company_registry_links').fetchone()['n']
        report['event_identity_reviews']=c.execute("SELECT count(*) n FROM wechat_agent_business.financing_conflicts WHERE field_name='EVENT_IDENTITY' AND status='REVIEW_PENDING'").fetchone()['n']
    return report
