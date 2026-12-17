"""Evidence-bounded profiles. Reads only author relations and their referenced paper versions."""
import json,re,threading,uuid
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
from psycopg.types.json import Jsonb
from . import store

METRICS=('research_output','research_impact','originality','engineering','education','commercialization')
_stop=threading.Event()
_thread=None

def canonical_key(paper):
    if paper.get('arxiv_id'):return 'arxiv:'+re.sub(r'v\d+$','',paper['arxiv_id'])
    if paper.get('doi'):return 'doi:'+paper['doi'].lower().removeprefix('https://doi.org/')
    return paper['paper_id']

def build_document(profile,papers,facts,edges,evidence_rows):
    unique={}
    for p in papers:unique.setdefault(canonical_key(p),p)
    works=list(unique.values());known=[p['citation_count'] for p in works if isinstance(p.get('citation_count'),(int,float))]
    assets=[f for f in facts if f['kind']=='asset' and f['verification_status']=='verified']
    companies=[f for f in facts if f['kind']=='company' and f['verification_status']=='verified']
    eids=list(dict.fromkeys(str(p['evidence_id']) for p in works))
    # Collection is selective: do not present missing coverage as low ability or a percentile.
    raw={'research_output':len(works),'research_impact':{'observed_citations':sum(known) if known else None,'papers_with_citations':len(known),'papers':len(works)},
         'education':None,'originality':None,'engineering':len(assets) if assets else None,'collaboration':len(edges),'commercialization':len(companies) if companies else None}
    metrics=[dict(metric_name=m,raw_value=raw[m],normalized_score=None,
       scoring_method='observed_verified_subset_v1; normalized score withheld until topic cohort coverage and evidence rubric are validated',
       evidence_ids=eids if m in ('research_output','research_impact','collaboration') else [str(f['evidence_id']) for f in (assets if m=='engineering' else companies if m=='commercialization' else [])],
       confidence=0.5 if m in ('research_output','collaboration') and works else 0.0,missing_data_flag=True) for m in METRICS]
    categories=['identity','papers','collaboration','affiliation','asset','company']
    present=[profile['identity_status']=='confirmed',bool(works),bool(edges),any(f['kind']=='affiliation' and f['verification_status']=='verified' for f in facts),bool(assets),bool(companies)]
    verified_present=list(present)
    source_eids={str(e['evidence_id']) for e in evidence_rows}
    supported=[f for f in facts if f['verification_status'] in ('verified','self_reported') and str(f.get('evidence_id')) in source_eids]
    # Coverage counts source-backed observations, never upgrades verification or lead status.
    for i,kind in ((3,'affiliation'),(4,'asset'),(5,'company')):
        present[i]=any(f['kind']==kind for f in supported)
    dates={int(p['publish_date'][:4]) for p in works if re.match(r'^\d{4}',str(p.get('publish_date') or ''))}
    category=None
    if any(f['value'].get('relationship_type') in ('founder','cofounder','core_technical_member') for f in companies):category='A'
    elif any(f['kind']=='commercialization' and f['verification_status']=='verified' for f in facts):category='B'
    elif len(works)>=3 and len(dates)>=2 and assets:category='C'
    lead=dict(category=category,stage='已有企业关联' if category=='A' else '成果转化线索' if category=='B' else '科研团队观察' if category=='C' else '证据不足，尚未分类',
       reasons=['分类依据已核验企业/转化/技术成果证据，不依据雷达图总分'],
       technical_differentiation='待代表作技术比较核验',
       gaps=['历史论文覆盖尚未验收','任职、资产贡献和企业角色需逐项证据','没有公开创业信息不代表没有创业意愿或能力'],
       due_diligence_questions=['本人在代表成果中的具体贡献是什么？','代码、模型与知识产权由谁拥有？','是否存在可核实的产品、客户或融资事件？'],
       evidence_ids=[str(f['evidence_id']) for f in facts if f['verification_status']=='verified'])
    return dict(profile=profile,papers=works,facts=facts,collaborators=edges,metrics=metrics,lead=lead,
       evidence=evidence_rows,evidence_completeness=dict(observed_categories=sum(present),total_categories=len(categories),percent=round(100*sum(present)/len(categories)),
       categories=dict(zip(categories,present)),verified_categories=dict(zip(categories,verified_present)),verified_percent=round(100*sum(verified_present)/len(categories)),meaning='有原始来源的类别占比，含来源支持但未独立核验资料；不代表历史数据覆盖率或核验通过率'),
       limitations=['仅展示逐条核验的论文；同名候选不自动归属','引用缺失和商业化未知均不记零分','合作网络仅包括身份已确认且双方论文归属已核验的作者','引用数及成果均为来源报告，不代表平台复现'],
       generated_at=datetime.now(timezone.utc).isoformat())

def refresh_one(conn,aid):
    profile=conn.execute('SELECT * FROM author_profiles WHERE author_id=%s',(aid,)).fetchone()
    rows=conn.execute('''SELECT p.*,v.metadata,v.source_url,v.version_label,c.title,c.current_metadata_version
       FROM author_papers p JOIN candidate_versions v ON v.id=p.source_version_id
       JOIN research_candidates c ON c.id=p.paper_id WHERE p.author_id=%s AND p.binding_status='confirmed' ''',(aid,)).fetchall()
    papers=[]
    for r in rows:
        m=r['metadata'];papers.append(dict(paper_id=r['paper_id'],title=m.get('title') or r['title'],source_version_id=r['source_version_id'],
           source_url=r['source_url'],version=r['version_label'],latest_version_needs_review=r['source_version_id']!=r['current_metadata_version'],
           author_position=r['author_position'],authors=r.get('verified_authors') or m.get('authors') or [],abstract=m.get('abstract'),
           publish_date=m.get('published') or m.get('publication_date') or m.get('first_submitted_at'),venue=m.get('venue') or m.get('journal_ref'),
           citation_count=m.get('citation_count') if isinstance(m.get('citation_count'),(int,float)) else None,
           arxiv_id=m.get('arxiv_id'),doi=m.get('doi'),publication_status=r['publication_status'],evidence_id=str(r['evidence_id'])))
    facts=conn.execute('SELECT * FROM author_facts WHERE author_id=%s ORDER BY kind,identity_key',(aid,)).fetchall()
    shared=conn.execute('''SELECT b.author_id,b.paper_id,b.evidence_id,a.evidence_id AS own_evidence_id,c.name
       FROM author_papers a JOIN author_papers b ON b.paper_id=a.paper_id AND b.author_id<>a.author_id
       JOIN author_profiles c ON c.author_id=b.author_id
       WHERE a.author_id=%s AND a.binding_status='confirmed' AND b.binding_status='confirmed' AND c.identity_status='confirmed' ''',(aid,)).fetchall()
    bypaper={p['paper_id']:p for p in papers};groups={}
    for r in shared:
        p=bypaper[r['paper_id']];key=str(r['author_id']);g=groups.setdefault(key,dict(collaborator_author_id=key,name=r['name'],works={},evidence_ids=set()))
        g['works'].setdefault(canonical_key(p),p);g['evidence_ids'].update([str(r['evidence_id']),str(r['own_evidence_id'])])
    conn.execute("UPDATE author_collaborations SET active=false WHERE author_id=%s",(aid,))
    edges=[]
    for g in groups.values():
        ps=list(g.pop('works').values());g['shared_papers']=len(ps);g['supporting_paper_ids']=[p['paper_id'] for p in ps]
        g['collaboration_years']=sorted({int(p['publish_date'][:4]) for p in ps if re.match(r'^\d{4}',str(p.get('publish_date') or ''))})
        g['collaboration_strength']=round(sum(1/max(1,len(p['authors'])-1) for p in ps),6);g['evidence_ids']=sorted(g['evidence_ids']);edges.append(g)
        conn.execute('''INSERT INTO author_collaborations(author_id,collaborator_author_id,shared_papers,collaboration_years,collaboration_strength,supporting_paper_ids,evidence_ids)
           VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(author_id,collaborator_author_id) DO UPDATE SET shared_papers=excluded.shared_papers,
           collaboration_years=excluded.collaboration_years,collaboration_strength=excluded.collaboration_strength,supporting_paper_ids=excluded.supporting_paper_ids,evidence_ids=excluded.evidence_ids,active=true,updated_at=now()''',
           (aid,g['collaborator_author_id'],g['shared_papers'],g['collaboration_years'],g['collaboration_strength'],g['supporting_paper_ids'],g['evidence_ids']))
    evidence_rows=conn.execute('''SELECT DISTINCT e.evidence_id,e.source_url,e.quote,e.checked_at,e.source_claim_type,e.source_review_status,e.source_sha256
       FROM author_evidence e WHERE e.evidence_id IN (
       SELECT evidence_id FROM author_identity_claims WHERE author_id=%s UNION SELECT unnest(evidence_ids) FROM author_identity_decisions WHERE author_id=%s
       UNION SELECT evidence_id FROM author_facts WHERE author_id=%s UNION SELECT evidence_id FROM author_papers WHERE author_id=%s)''',(aid,aid,aid,aid)).fetchall()
    doc=build_document(profile,papers,facts,sorted(edges,key=lambda g:-g['collaboration_strength']),evidence_rows)
    pending=conn.execute('''SELECT q.candidate_id,q.version_id,c.title,v.source_url,q.match_basis FROM author_review_candidates q
      JOIN research_candidates c ON c.id=q.candidate_id JOIN candidate_versions v ON v.id=q.version_id
      WHERE q.author_id=%s AND q.status='needs_review' AND NOT EXISTS(
      SELECT 1 FROM author_papers p WHERE p.author_id=q.author_id AND p.paper_id=q.candidate_id AND p.source_version_id=q.version_id AND p.binding_status='confirmed')
      ORDER BY q.created_at DESC LIMIT 20'''.replace('+',''),(aid,)).fetchall()
    doc['pending_paper_examples']=pending
    doc['pending_paper_count']=conn.execute('''SELECT count(*) AS n FROM author_review_candidates q WHERE q.author_id=%s AND status='needs_review'
      AND NOT EXISTS(SELECT 1 FROM author_papers p WHERE p.author_id=q.author_id AND p.paper_id=q.candidate_id AND p.source_version_id=q.version_id AND p.binding_status='confirmed')''',(aid,)).fetchone()['n']
    for m in doc['metrics']:
        conn.execute('''INSERT INTO author_metrics(author_id,metric_name,raw_value,normalized_score,scoring_method,evidence_ids,confidence,missing_data_flag)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(author_id,metric_name) DO UPDATE SET raw_value=excluded.raw_value,
        normalized_score=excluded.normalized_score,scoring_method=excluded.scoring_method,evidence_ids=excluded.evidence_ids,confidence=excluded.confidence,missing_data_flag=excluded.missing_data_flag,updated_at=now()''',
        (aid,m['metric_name'],Jsonb(m['raw_value']),m['normalized_score'],m['scoring_method'],m['evidence_ids'],m['confidence'],m['missing_data_flag']))
    doc=json.loads(json.dumps(doc,default=str))
    conn.execute('''INSERT INTO author_profile_snapshots(author_id,document) VALUES(%s,%s) ON CONFLICT(author_id) DO UPDATE SET document=excluded.document,updated_at=now()''',(aid,Jsonb(doc)))
    return dict(papers=len(doc['papers']),collaborators=len(edges),facts=len(facts))

def drain(limit=10):
    results=[]
    for _ in range(limit):
        with store.connection() as c:
            c.execute("SET LOCAL statement_timeout='10s'")
            row=c.execute("""SELECT * FROM author_refresh_queue WHERE (status IN ('pending','retry') AND due_at<=now()) OR (status='running' AND lease_until<now())
              ORDER BY due_at FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not row:break
            aid=row['author_id'];revision=row['revision'];run=uuid.uuid4()
            if row['status']=='running':c.execute("UPDATE author_refresh_runs SET status='interrupted',finished_at=now() WHERE author_id=%s AND status='running'",(aid,))
            c.execute("UPDATE author_refresh_queue SET status='running',lease_until=now()+interval '2 minutes' WHERE author_id=%s",(aid,))
            c.execute("INSERT INTO author_refresh_runs(run_id,author_id,status) VALUES(%s,%s,'running')",(run,aid))
        try:
            with store.connection() as c:
                c.execute("SET LOCAL statement_timeout='10s'")
                result=refresh_one(c,aid)
                c.execute("UPDATE author_refresh_queue SET status='done',last_error=NULL,lease_until=NULL WHERE author_id=%s AND revision=%s",(aid,revision))
                c.execute("UPDATE author_refresh_runs SET status='completed',finished_at=now(),details=%s WHERE run_id=%s",(Jsonb(result),run))
                results.append(dict(author_id=str(aid),**result))
        except Exception as exc:
            with store.connection() as c:
                c.execute("UPDATE author_refresh_queue SET status=CASE WHEN attempts>=2 THEN 'failed' ELSE 'retry' END,attempts=attempts+1,last_error=%s,due_at=now()+interval '5 minutes',lease_until=NULL WHERE author_id=%s AND revision=%s",(str(exc)[:400],aid,revision))
                c.execute("UPDATE author_refresh_runs SET status='failed',finished_at=now(),details=%s WHERE run_id=%s",(Jsonb({'error':str(exc)[:400]}),run))
            results.append(dict(author_id=str(aid),error=str(exc)[:400]))
    return results

def start():
    global _thread
    if _thread and _thread.is_alive():return
    _stop.clear()
    def loop():
        while not _stop.is_set():
            try:
                intent=json.loads((store.ROOT/'data/service/desired-state.json').read_text('utf-8'))
                if intent.get('mode')=='running':
                    drain(10)
                    from . import startup_incremental
                    startup_incremental.drain(20)
                    from . import startup_snapshots
                    startup_snapshots.refresh_if_due()
            except Exception:
                import logging;logging.getLogger(__name__).exception('author refresh worker failed; retry after 60s')
            _stop.wait(60)
    _thread=threading.Thread(target=loop,name='author-profile-refresh',daemon=True);_thread.start()

def close():
    _stop.set()
    if _thread:_thread.join(timeout=2)
