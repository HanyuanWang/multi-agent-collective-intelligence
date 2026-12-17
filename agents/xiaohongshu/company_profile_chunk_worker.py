"""Durable finite extraction of complete source partitions; never publishes partial profiles."""
import json
import re
import sys
import uuid
from pathlib import Path
import company_profile_worker as w
from company_profile_chunk_plan import partition,assert_complete,VERSION
from company_profile_source_redaction import redact_units
from company_profile_chunk_merge import enqueue,publish

DDL='''CREATE TABLE IF NOT EXISTS company_profile_chunk_jobs(
 company_id uuid NOT NULL,input_hash text NOT NULL,chunk_hash text NOT NULL,
 chunk_index int NOT NULL,case_data jsonb NOT NULL,status text NOT NULL DEFAULT 'pending',
 attempts int NOT NULL DEFAULT 0,profile jsonb,error text,
 created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(company_id,input_hash,chunk_hash),
 FOREIGN KEY(company_id,input_hash) REFERENCES company_profile_jobs(company_id,input_hash));'''

def initialize():
    with w.s.db() as c:c.execute(DDL)
    with w.s.db() as c:
        c.execute("""update company_profile_chunk_jobs k set status='superseded',error='SOURCE_HASH_SUPERSEDED',updated_at=now()
            where k.status in ('pending','retry','running') and not exists(
                select 1 from company_profile_jobs j where j.company_id=k.company_id and j.input_hash=k.input_hash
                and j.status='context_review_required')""")
        rows=c.execute("""select c.*,j.input_hash expected_hash from companies c
            join company_profile_jobs j on j.company_id=c.id where j.status='context_review_required'
            and c.merged_into is null and c.status<>'extraction_rejected' order by c.id""").fetchall()
        count=0
        for row in rows:
            case=w.build_case(c,row,max_characters=100000000,max_unit_characters=None)
            if case['input_hash']!=row['expected_hash']:continue
            chunks=partition(case)
            assert_complete(case,chunks)
            assert not case['truncated_units'] and not case['omitted_units']
            for chunk in chunks:
                c.execute('''insert into company_profile_chunk_jobs(company_id,input_hash,chunk_hash,chunk_index,case_data)
                    values(%s,%s,%s,%s,%s) on conflict do nothing''',
                    (row['id'],case['input_hash'],chunk['chunk_hash'],chunk['chunk_index'],w.s.Jsonb(chunk)))
                count+=1
        return {'companies':len(rows),'partitions':count,'published_profiles':0}

def step(limit=10,token_budget=2000000):
    if token_budget<=0:raise ValueError('INVALID_CHUNK_BUDGET')
    results=[];reserved=0
    with w.s.db() as lock:
        if not lock.execute('select pg_try_advisory_lock(90261130) ok').fetchone()['ok']:
            return {'status':'worker_already_running'}
        with w.s.db() as c:
            if c.execute('select paused from company_profile_control').fetchone()['paused']:
                lock.execute('select pg_advisory_unlock(90261130)')
                return {'status':'paused'}
        provider=w.LLMProvider()
        try:
            provider.preflight()
        except Exception as exc:
            lock.execute('select pg_advisory_unlock(90261130)')
            code=str(exc)
            return {'status':'provider_unavailable','error':code if code in ('AUTHORIZATION_REQUIRED','AuthorizationExpired') else type(exc).__name__}
        try:
            with w.s.db() as c:
                if c.execute('select paused from company_profile_control').fetchone()['paused']:
                    return {'status':'paused'}
                c.execute("update company_profile_chunk_jobs set status=case when attempts>=3 then 'failed' else 'retry' end,error='WORKER_INTERRUPTED',updated_at=now() where status='running'")
            for _ in range(limit):
                with w.s.db() as c:
                    if c.execute('select paused from company_profile_control').fetchone()['paused']:break
                    row=c.execute("""select k.* from company_profile_chunk_jobs k
                        join company_profile_jobs j using(company_id,input_hash)
                        where k.status in ('pending','retry') and k.attempts<3
                        and j.status='context_review_required'
                        order by k.attempts,k.company_id,k.chunk_index limit 1 for update of k skip locked""").fetchone()
                    if not row:break
                    case=row['case_data'];key=(row['company_id'],row['input_hash'],row['chunk_hash'])
                    payload={k:case[k] for k in ('company_id','name','verified_aliases')}
                    payload['units'],redacted=redact_units(w.model_units(case))
                    if row['chunk_index']==-1:
                        payload['prior_findings']=case['prior_findings']
                        payload['source_manifest']=[{**{k:item.get(k) for k in ('note_id','url','author','published_at',
                            'collected_at','title','association_method','matched_aliases','match_kinds','image_count')},
                            'images':[{k:image.get(k) for k in ('image_id','image_index','image_hash','extraction_status',
                                'evidence_id','evidence_bbox','extraction_confidence','evidence_type','extraction_method')}
                                for image in item.get('images',[])]} for item in case.get('source_manifest',[])]
                    estimate=(len(json.dumps(payload,ensure_ascii=False).encode())+20000+provider.max_output_tokens)*(provider.retries+1)
                    if reserved+estimate>token_budget:
                        results.append({'status':'batch_budget_reached','reserved':reserved,'next_reservation':estimate});break
                    reserved+=estimate
                    call_id=uuid.uuid4()
                    c.execute("update company_profile_chunk_jobs set status='running',attempts=attempts+1,updated_at=now() where company_id=%s and input_hash=%s and chunk_hash=%s",key)
                    c.execute("""insert into company_profile_calls(id,company_id,input_hash,status,execution_mode,reserved_tokens,reserved_attempts)
                        values(%s,%s,%s,'running','historical_chunks',%s,%s)""",
                        (call_id,row['company_id'],row['input_hash'],estimate,provider.retries+1))
                try:
                    schema=json.loads(Path(__file__).with_name('company_profile.schema.json').read_text(encoding='utf-8'))
                    prompt=w.PROMPT+'\n'+w._taxonomy.PROFILE_GUIDANCE+'\n本次仅处理完整资料中的一个分段。只抽取本段有原文支撑且明确属于目标企业的信息。source_group相同才来自同一篇笔记；不同组不得视为同一作者或主体。不把目标作为客户、供应商或竞品时描述的其他主体业务归给目标。没有明确业务证据时全部字段为null、主分类待定。分段结果不会直接作为完整企业档案发布。\n响应Schema：'+json.dumps(schema,ensure_ascii=False)
                    if row['chunk_index']==-1:
                        prompt=w.PROMPT+'\n'+w._taxonomy.PROFILE_GUIDANCE+'\n本次汇总完整资料的全部分段发现。prior_findings是待核验中间结果，不是新的事实来源；仅可引用units中的原文证据。核对目标主体，保留跨分段冲突，不按分段投票或把竞品、供应商、客户的业务归于目标。证据不足时保持null或主分类待定。\n响应Schema：'+json.dumps(schema,ensure_ascii=False)
                    profile=provider.extract_company_profile(prompt,payload,
                        lambda raw:w.validate_profile(raw,case,provider.provider,provider.last_call['model']))
                    profile['prompt_hash']=provider.last_call.get('prompt_hash')
                    for value in profile['fields'].values():
                        if value:value['prompt_hash']=profile['prompt_hash']
                    meta={**(provider.last_call or {}),'chunk_hash':row['chunk_hash'],'chunk_index':row['chunk_index'],
                          'chunk_plan_version':VERSION,'reserved_token_estimate':estimate,'redacted_assignments':redacted,
                          'partial_profile_not_published':row['chunk_index']>=0}
                    with w.s.db() as c:
                        if row['chunk_index']==-1:publish(c,w,row,profile)
                        c.execute("update company_profile_chunk_jobs set status='succeeded',profile=%s,error=null,updated_at=now() where company_id=%s and input_hash=%s and chunk_hash=%s",(w.s.Jsonb(profile),*key))
                        c.execute("update company_profile_calls set status='succeeded',metadata=%s,finished_at=now() where id=%s",(w.s.Jsonb(meta),call_id))
                    result={'company_id':str(row['company_id']),'chunk_index':row['chunk_index'],'status':'succeeded','published_profiles':int(row['chunk_index']==-1)}
                except Exception as exc:
                    error=str(exc) if re.fullmatch(r'[A-Z][A-Z0-9_]{2,80}',str(exc)) else type(exc).__name__
                    rejected=(provider.last_call or {}).get('rejected_structured_output')
                    if error=='ValueError' and rejected:
                        try:w.validate_profile(rejected,case,provider.provider,(provider.last_call or {}).get('model'))
                        except Exception as validation_error:
                            detail=str(validation_error)
                            if re.fullmatch(r'[A-Z][A-Z0-9_]{2,80}',detail):error=detail
                    with w.s.db() as c:
                        c.execute("update company_profile_chunk_jobs set status=case when attempts>=3 then 'failed' else 'retry' end,error=%s,updated_at=now() where company_id=%s and input_hash=%s and chunk_hash=%s",(error,*key))
                        c.execute("update company_profile_calls set status='failed',metadata=%s,finished_at=now() where id=%s",(w.s.Jsonb({**(provider.last_call or {}),'chunk_hash':row['chunk_hash']}),call_id))
                    result={'company_id':str(row['company_id']),'chunk_index':row['chunk_index'],'status':'failed','error':error}
                results.append(result)
                print(json.dumps(result),flush=True)
                if result.get('error') in ('AUTHORIZATION_REQUIRED','AuthorizationExpired') or result.get('error','').startswith('LLM_HTTP_'):break
                if result['status']=='failed' and result.get('error') not in ('LLM_TRANSPORT_FAILED','LLM_INCOMPLETE'):
                    if result.get('error') not in ('QUOTE_NOT_IN_SOURCE','ATTRIBUTION_EVIDENCE_NOT_IN_SOURCE',
                            'ATTRIBUTION_EVIDENCE_REQUIRED','UNVERIFIED_SOURCE_IDENTITY','INVALID_SOURCE_UNIT',
                            'SOURCE_EVIDENCE_REQUIRED','SECTOR_REQUIRES_BUSINESS_EVIDENCE',
                            'SCHEMA_ROOT_ADDITIONALPROPERTIES','SCHEMA_ROOT_REQUIRED'):
                        raise RuntimeError('CHUNK_FAILURE_NEEDS_CODE_REVIEW_'+str(result.get('error')))
        finally:lock.execute('select pg_advisory_unlock(90261130)')
    return results

if __name__=='__main__':
    if sys.argv[1]=='init':print(json.dumps(initialize()))
    elif sys.argv[1]=='prepare-synthesis':
        with w.s.db() as c:print(json.dumps(enqueue(c,w)))
    elif sys.argv[1]=='step':print(json.dumps(step(int(sys.argv[2]) if len(sys.argv)>2 else 10)))
