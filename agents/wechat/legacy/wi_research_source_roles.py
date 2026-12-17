"""Evidence-edge roles bound to original import packets; preview is read-only."""
import hashlib,json,re
from pathlib import Path
import wi_db as db
from wi_industry_store import digest
ROOT=Path(__file__).resolve().parent
VERSION='evidence-source-role-backfill-1.0'

def evidence_role(source):
    role=source.get('source_type')
    if not isinstance(role,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,79}',role):
        raise ValueError('Reviewed evidence source role missing or invalid')
    return role

def effective_role(edge,source):
    role=edge.get('evidence_source_role')
    return evidence_role({'source_type':source.get('source_type') if role is None else role})

def _location(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True) if isinstance(value,dict) else str(value or '')

def _D_path(value):
    p=Path(value).resolve()
    if not p.is_relative_to(ROOT/'acceptance') and not p.is_relative_to(ROOT/'runtime'):
        raise ValueError('Reviewed packet/raw must stay in application D-disk acceptance/runtime')
    return p

def _load_packet(imp,cache):
    key=(imp['source_path'],imp['packet_hash'])
    if key not in cache:
        path=_D_path(imp['source_path']);raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=imp['packet_hash']:raise ValueError('Original import packet SHA mismatch')
        packet=json.loads(raw.decode('utf-8-sig'))
        if packet.get('schema_version')!='research-quality-evidence-1' or not isinstance(packet.get('cases'),list):raise ValueError('Original import packet schema mismatch')
        cache[key]=packet
    return cache[key]

def _bound_role(row,cache,proof_cache):
    edge=row['edge'];source=row['source'];case=row['case'];imp=row['import'];claim=row['claim']
    packet=_load_packet(imp,cache)
    if imp['id']!=digest(['rq-import',imp['packet_hash']])[:32]:raise ValueError('Import identity not bound to original packet SHA')
    if case['id']!=digest([imp['id'],claim['research_id'],case['cohort']])[:32]:raise ValueError('Case identity/import/cohort mismatch')
    if case['research_id']!=claim['research_id'] or claim['research_id']!=digest(['rq-claim',claim['observation_id']])[:32]:raise ValueError('Claim/observation identity mismatch')
    if edge['case_id']!=case['id'] or edge['source_id']!=source['id']:raise ValueError('Evidence lineage mismatch')
    matching=[c for c in packet['cases'] if c.get('observation_id')==claim['observation_id'] and c.get('cohort')==case['cohort']]
    if len(matching)!=1 or matching[0]!=case['packet_case']:raise ValueError('Stored case not identical to original SHA-bound packet case')
    text=source['source_text'];text_sha=hashlib.sha256(text.encode()).hexdigest()
    if text_sha!=source['text_sha256'] or source['id']!=digest([source['url'],source['raw_sha256'],text_sha])[:32]:raise ValueError('Physical source URL/raw/text identity mismatch')
    candidates=[]
    for e in matching[0].get('external_evidence',[]):
        s=e.get('source',{})
        if (s.get('url'),s.get('raw_sha256'),hashlib.sha256(str(s.get('text','')).encode()).hexdigest())!=(source['url'],source['raw_sha256'],text_sha):continue
        if (e.get('quote',''),_location(e.get('location')),e.get('relation'),e.get('independence_group',''),e.get('reason'))!=(edge['quote'],edge['location'],edge['relation'],edge['independence_group'],edge['reason']):continue
        candidates.append(e)
    if len(candidates)!=1:raise ValueError('Evidence quote/location/relation/reason does not bind exactly one original packet edge')
    e=candidates[0];s=e['source'];role=evidence_role(s)
    for key in ('method','http_status','access_status','tool_reference'):
        if s.get(key)!=source.get(key):raise ValueError('Saved source provenance differs from reviewed packet: '+key)
    _D_path(s.get('raw_path',''))
    proof_key=digest([s,e])
    if proof_key not in proof_cache:
        from wi_research_quality import _source_proof
        proved=_source_proof(s,e)
        if (proved['url'],proved['raw_sha256'],proved['text_sha256'])!=(source['url'],source['raw_sha256'],text_sha):raise ValueError('Original packet raw proof identity mismatch')
        proof_cache[proof_key]=True
    return role,{'packet_path':str(_D_path(imp['source_path'])),'packet_sha256':imp['packet_hash'],
        'observation_id':claim['observation_id'],'research_id':claim['research_id'],'cohort':case['cohort'],
        'url':source['url'],'raw_sha256':source['raw_sha256'],'text_sha256':text_sha,
        'quote_sha256':hashlib.sha256(edge['quote'].encode()).hexdigest(),'location':edge['location'],
        'relation':edge['relation'],'independence_group':edge['independence_group'],'reason':edge['reason']}

QUERY="""SELECT e.id,e.case_id,e.source_id,e.quote,e.location,e.relation,e.independence_group,e.reason,
 to_jsonb(e)->>'evidence_source_role' evidence_source_role,
 s.url,s.source_type,s.method,s.http_status,s.access_status,s.tool_reference,s.raw_path,s.raw_sha256,s.text_sha256,
 k.research_id,k.import_id,k.cohort,k.packet_case,
 q.observation_id,i.packet_hash,i.source_path
 FROM rq_external_evidence e JOIN rq_sources s ON s.id=e.source_id
 JOIN rq_cases k ON k.id=e.case_id JOIN rq_claims q ON q.research_id=k.research_id
 JOIN rq_imports i ON i.id=k.import_id
 WHERE EXISTS(SELECT 1 FROM qv_items v WHERE v.run_id=%s AND v.research_id=k.research_id)
 AND (%s::text[] IS NULL OR k.id=ANY(%s::text[])) ORDER BY e.id"""

def _prepare(conn,run_id,case_ids,evidence_ids):
    rows=conn.execute(QUERY,(run_id,case_ids,case_ids)).fetchall()
    rows=[x for x in rows if x['access_status']=='READ' and (evidence_ids is None or x['id'] in evidence_ids)]
    source_ids=list({x['source_id'] for x in rows})
    sources={x['id']:x for x in conn.execute('SELECT * FROM rq_sources WHERE id=ANY(%s)',(source_ids,)).fetchall()} if source_ids else {}
    packets={};proofs={};changes=[];already=[];blocked=[];collisions=[]
    for cid in sorted(set(case_ids or [])-{x['case_id'] for x in rows}):
        blocked.append({'case_id':cid,'research_id':None,'evidence_id':None,'reason':'Requested finite case has no evidence in this frozen run'})
    for eid in sorted(set(evidence_ids or [])-{x['id'] for x in rows}):
        blocked.append({'case_id':None,'research_id':None,'evidence_id':eid,'reason':'Requested finite evidence has no READ edge in this frozen run/case selection'})
    for row in rows:
        edge={k:row[k] for k in ('id','case_id','source_id','quote','location','relation','independence_group','reason','evidence_source_role')}
        case={k:row[k] for k in ('research_id','import_id','cohort','packet_case')};case['id']=row['case_id']
        imp={'id':row['import_id'],'packet_hash':row['packet_hash'],'source_path':row['source_path']}
        claim={'research_id':row['research_id'],'observation_id':row['observation_id']}
        try:
            role,binding=_bound_role({'edge':edge,'source':sources[row['source_id']],'case':case,'import':imp,'claim':claim},packets,proofs)
            before=edge['evidence_source_role']
            if before is not None and before!=role:raise ValueError('Existing evidence role conflicts with original packet; explicit correction required')
            record={'evidence_id':edge['id'],'case_id':case['id'],'research_id':claim['research_id'],'source_id':edge['source_id'],
              'import_id':imp['id'],'previous_role':before,'corrected_role':role,'physical_source_type':row['source_type'],'binding':binding}
            if row['source_type']!=role:collisions.append(record)
            (already if before==role else changes).append(record)
        except (ValueError,LookupError,OSError,KeyError,TypeError) as exc:
            blocked.append({'evidence_id':edge['id'],'case_id':case['id'],'research_id':claim['research_id'],'reason':str(exc)})
    plan={'version':VERSION,'run_id':run_id,'case_ids':case_ids,'evidence_ids':evidence_ids,'scanned_edges':len(rows),'changes':changes,'already_bound':already,'blocked':blocked,'physical_role_collisions':collisions}
    plan['plan_sha256']=digest(plan)
    return plan

def backfill_source_roles(run_id,case_ids=None,apply=False,expected_plan_sha256=None,evidence_ids=None):
    """Apply requires reviewed digest, full revalidation and an atomic archive first."""
    if not isinstance(run_id,str) or not run_id:raise ValueError('Run id required')
    if case_ids is not None:
        if not isinstance(case_ids,(list,tuple)) or not case_ids or any(not isinstance(x,str) or not x for x in case_ids):raise ValueError('Finite nonempty case id list required')
        case_ids=sorted(set(case_ids))
    if evidence_ids is not None:
        if not isinstance(evidence_ids,(list,tuple)) or not evidence_ids or any(not isinstance(x,str) or not x for x in evidence_ids):raise ValueError('Finite nonempty evidence id list required')
        evidence_ids=sorted(set(evidence_ids))
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'+('' if apply else ' READ ONLY'))
        if apply:
            c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('rq-source-role:'+run_id,))
            if not c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='rq_external_evidence' AND column_name='evidence_source_role'").fetchone():raise ValueError('Source role migration must be deployed before apply')
        plan=_prepare(c,run_id,case_ids,evidence_ids)
        result={**plan,'apply':apply,'new_edge_roles':0,'physical_source_roles_changed':0,'fact_outcomes_changed':0,'archive_rows':0}
        if not apply:return result
        if not expected_plan_sha256 or expected_plan_sha256!=plan['plan_sha256']:raise ValueError('Reviewed source-role plan SHA missing or stale')
        if plan['blocked']:raise ValueError('Source-role backfill has blocked edges; atomic apply rejected')
        if not plan['changes']:return result
        bid=digest(['rq-source-role-backfill',plan['plan_sha256']])[:32]
        c.execute('INSERT INTO rq_source_role_backfills(id,run_id,plan_sha256,plan,changed_edges) VALUES(%s,%s,%s,%s,%s)',(bid,run_id,plan['plan_sha256'],db.Jsonb(plan),len(plan['changes'])))
        for rec in plan['changes']:
            before=c.execute('SELECT * FROM rq_external_evidence WHERE id=%s FOR UPDATE',(rec['evidence_id'],)).fetchone()
            if before.get('evidence_source_role')!=rec['previous_role']:raise ValueError('Concurrent source-role update; retry a fresh preview')
            after={**before,'evidence_source_role':rec['corrected_role']};aid=digest([bid,rec['evidence_id']])[:32]
            c.execute('''INSERT INTO rq_source_role_archive(change_id,backfill_id,evidence_id,case_id,import_id,packet_path,packet_sha256,previous_role,corrected_role,physical_source_type,before_row,after_row,exact_binding)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(aid,bid,rec['evidence_id'],rec['case_id'],rec['import_id'],rec['binding']['packet_path'],rec['binding']['packet_sha256'],rec['previous_role'],rec['corrected_role'],rec['physical_source_type'],db.Jsonb(json.loads(json.dumps(before,default=str))),db.Jsonb(json.loads(json.dumps(after,default=str))),db.Jsonb(rec['binding'])))
            c.execute('UPDATE rq_external_evidence SET evidence_source_role=%s WHERE id=%s',(rec['corrected_role'],rec['evidence_id']))
            result['new_edge_roles']+=1;result['archive_rows']+=1
        result['backfill_id']=bid
        return result


DISCOVERY_SQL="""SELECT DISTINCT e.id evidence_id,e.case_id,k.research_id,s.id source_id,
 s.source_type physical_source_type,to_jsonb(e)->>'evidence_source_role' evidence_source_role,
 p.x->'source'->>'source_type' packet_source_role,e.relation,s.url,s.raw_sha256,s.text_sha256
 FROM qv_items v JOIN rq_cases k ON k.id=v.case_id
 JOIN rq_external_evidence e ON e.case_id=k.id JOIN rq_sources s ON s.id=e.source_id
 CROSS JOIN LATERAL jsonb_array_elements(k.packet_case->'external_evidence') p(x)
 WHERE v.run_id=%s AND v.reviewed_at IS NOT NULL AND v.reviewed_outcome=k.outcome
 AND s.access_status='READ' AND p.x->'source'->>'access_status'='READ'
 AND p.x->'source'->>'url'=s.url AND p.x->'source'->>'raw_sha256'=s.raw_sha256
 AND p.x->>'quote'=e.quote AND p.x->>'relation'=e.relation
 AND p.x->'source'->>'source_type' IS DISTINCT FROM s.source_type
 ORDER BY e.case_id,e.id"""
def discover_current_read_role_collisions(run_id):
    """Small projected candidates only; every candidate still needs strict backfill proof."""
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows=c.execute(DISCOVERY_SQL,(run_id,)).fetchall()
    return {'run_id':run_id,'query':DISCOVERY_SQL,'candidate_rows':rows,
      'candidate_evidence_ids':sorted({x['evidence_id'] for x in rows}),
      'candidate_case_ids':sorted({x['case_id'] for x in rows}),
      'current_local_overrides_excluded':True,'failed_access_excluded':True,
      'independent_truth_verification_implied':False,'production_mutations':0}
