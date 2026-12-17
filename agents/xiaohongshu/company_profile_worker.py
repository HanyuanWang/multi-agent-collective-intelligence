"""Persistent additive profile backfill. Invoke with init, step, pause or resume."""
import json
import sys
import uuid
import re
import os
from pathlib import Path
import pg_store as s
sys.path.insert(0,str(Path(__file__).resolve().parent))
from company_profile_sources import build_case
from company_profile_contract import PROMPT, validate_profile, model_units
from llm_provider import LLMProvider
from entity_classification_rules import _taxonomy
from company_profile_source_priority import DDL as SOURCE_PRIORITY_DDL
from company_profile_candidate_index import DDL as CANDIDATE_INDEX_DDL, refresh as refresh_candidate_index
from company_profile_source_redaction import redact_units

DDL = '''
CREATE TABLE IF NOT EXISTS company_profile_jobs(
 company_id uuid REFERENCES companies(id),input_hash text,case_data jsonb NOT NULL,
 status text NOT NULL,attempts int NOT NULL DEFAULT 0,error text,
 created_at timestamptz DEFAULT now(),updated_at timestamptz DEFAULT now(),
 PRIMARY KEY(company_id,input_hash));
CREATE TABLE IF NOT EXISTS company_profile_versions(
 id bigserial PRIMARY KEY,company_id uuid REFERENCES companies(id),input_hash text NOT NULL,
 profile jsonb NOT NULL,previous_value jsonb,created_at timestamptz DEFAULT now(),
 UNIQUE(company_id,input_hash));
CREATE TABLE IF NOT EXISTS company_profile_current(
 company_id uuid PRIMARY KEY REFERENCES companies(id),version_id bigint REFERENCES company_profile_versions(id),
 primary_sector text NOT NULL CHECK(primary_sector IN ('A1','A2','B1','B2','C1','C2','C3','C4','C5','PRIMARY_SECTOR_PENDING')),
 profile jsonb NOT NULL,updated_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS company_profile_calls(
 id uuid PRIMARY KEY,company_id uuid,input_hash text,status text,metadata jsonb,
 started_at timestamptz DEFAULT now(),finished_at timestamptz);
CREATE TABLE IF NOT EXISTS company_profile_control(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),paused boolean NOT NULL DEFAULT false);
INSERT INTO company_profile_control(singleton) VALUES(true) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS company_profile_batches(
 id uuid PRIMARY KEY,token_budget bigint NOT NULL,reserved_token_estimate bigint NOT NULL DEFAULT 0,
 status text NOT NULL,started_at timestamptz DEFAULT now(),finished_at timestamptz);
ALTER TABLE company_profile_calls ADD COLUMN IF NOT EXISTS batch_id uuid;
ALTER TABLE company_profile_control ADD COLUMN IF NOT EXISTS auto_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE company_profile_control ADD COLUMN IF NOT EXISTS auto_enabled_at timestamptz;
ALTER TABLE company_profile_control ADD COLUMN IF NOT EXISTS auto_daily_calls int NOT NULL DEFAULT 20;
ALTER TABLE company_profile_control ADD COLUMN IF NOT EXISTS auto_daily_token_reservation bigint NOT NULL DEFAULT 200000;
ALTER TABLE company_profile_calls ADD COLUMN IF NOT EXISTS execution_mode text NOT NULL DEFAULT 'historical';
ALTER TABLE company_profile_calls ADD COLUMN IF NOT EXISTS reserved_tokens bigint NOT NULL DEFAULT 0;
ALTER TABLE company_profile_calls ADD COLUMN IF NOT EXISTS reserved_attempts int NOT NULL DEFAULT 1;
'''


def ensure_schema():
    with s.db() as c:
        c.execute(DDL)
        c.execute(SOURCE_PRIORITY_DDL)
        c.execute(CANDIDATE_INDEX_DDL)


def initialize(migrate=True):
    # DDL must commit before any queue row lock is acquired. Otherwise ALTER
    # calls and a worker holding a queue row can form a lock-order cycle.
    if migrate:
        ensure_schema()
    # Commit the derived index before taking queue-row locks.
    with s.db() as c:
        refresh_candidate_index(c)
    with s.db() as c:
        rows = c.execute('select * from companies order by id').fetchall()
        for row in rows:
            case = build_case(c, row)
            status = 'excluded' if row['merged_into'] or row['status'] == 'extraction_rejected' else 'pending' if case['units'] else 'missing_evidence'
            if status != 'excluded' and case.get('identity_review_reason'):
                status = 'identity_review_required'
            elif status == 'pending' and (case['omitted_units'] or case['truncated_units']):
                # Do not silently publish a complete profile from a truncated corpus.
                status = 'context_review_required'
            c.execute("""update company_profile_jobs set status='superseded',updated_at=now()
                where company_id=%s and input_hash<>%s and status in ('pending','retry','missing_evidence','context_review_required')""",
                (row['id'],case['input_hash']))
            c.execute('''insert into company_profile_jobs(company_id,input_hash,case_data,status)
                values(%s,%s,%s,%s) on conflict do nothing''',
                (row['id'], case['input_hash'], s.Jsonb(case), status))
        # Report persisted state, not the proposed insert state of rows which
        # ON CONFLICT skipped because extraction had already completed.
        return {r['status']:r['n'] for r in c.execute('''select status,count(*) n from (
            select distinct on(company_id) status from company_profile_jobs
            order by company_id,created_at desc,input_hash) latest group by status''').fetchall()}


def step(limit=20, company_ids=None, automatic=False):
    results = []
    token_budget = int(os.getenv('PROFILE_BATCH_TOKEN_BUDGET','2000000'))
    if token_budget <= 0:
        raise ValueError('INVALID_PROFILE_BATCH_TOKEN_BUDGET')
    reserved_tokens = 0
    # Session advisory lock survives commits and excludes concurrent workers.
    with s.db() as lock:
        if not lock.execute('select pg_try_advisory_lock(90261130) acquired').fetchone()['acquired']:
            return {'status': 'worker_already_running'}
        with s.db() as c:
            control=c.execute('select * from company_profile_control').fetchone()
        if control and (control['paused'] or (automatic and not control.get('auto_enabled'))):
            lock.execute('select pg_advisory_unlock(90261130)')
            return {'status':'paused' if control['paused'] else 'automatic_processing_disabled'}
        if automatic and not control.get('auto_enabled_at'):
            lock.execute('select pg_advisory_unlock(90261130)')
            return {'status':'automatic_activation_time_required'}
        provider = LLMProvider()
        try:
            provider.preflight()
        except Exception as exc:
            lock.execute('select pg_advisory_unlock(90261130)')
            code=str(exc)
            return {'status':'provider_unavailable','error':code if code in ('AUTHORIZATION_REQUIRED','AuthorizationExpired') else type(exc).__name__}
        batch_id = uuid.uuid4()
        with s.db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS company_profile_batches(
                id uuid PRIMARY KEY,token_budget bigint NOT NULL,reserved_token_estimate bigint NOT NULL DEFAULT 0,
                status text NOT NULL,started_at timestamptz DEFAULT now(),finished_at timestamptz)""")
            c.execute('ALTER TABLE company_profile_calls ADD COLUMN IF NOT EXISTS batch_id uuid')
            c.execute("insert into company_profile_batches(id,token_budget,status) values(%s,%s,'running')",(batch_id,token_budget))
        try:
            # Holding the exclusive session lock proves no other compliant worker
            # owns these jobs; recover interrupted work without a time heuristic.
            with s.db() as c:
                c.execute("update company_profile_batches set status='interrupted',finished_at=now() where status='running' and id<>%s",(batch_id,))
                c.execute("update company_profile_calls set status='interrupted',finished_at=now() where status='running'")
                c.execute("""update company_profile_jobs set status=case when attempts>=3 then 'failed' else 'retry' end,
                    error='WORKER_INTERRUPTED',updated_at=now() where status='running'""")
            for _ in range(limit):
                with s.db() as c:
                    control=c.execute('select * from company_profile_control').fetchone()
                    if control['paused'] or (automatic and not control.get('auto_enabled')):
                        break
                    if automatic and not control.get('auto_enabled_at'):
                        results.append({'status':'automatic_activation_time_required'})
                        break
                    row = c.execute("""select * from company_profile_jobs where status in ('pending','retry')
                        and (%s::uuid[] is null or company_id=ANY(%s::uuid[]))
                        and (%s::timestamptz is null or created_at>=%s::timestamptz)
                        and attempts<3 order by
                        case when (case_data->>'ocr_units_available')::int>0 then 0 else 1 end,
                        attempts,created_at,company_id limit 1 for update skip locked""",(company_ids,company_ids,
                        control.get('auto_enabled_at') if automatic else None,
                        control.get('auto_enabled_at') if automatic else None)).fetchone()
                    if not row:
                        break
                    cid, digest, case = row['company_id'], row['input_hash'], row['case_data']
                    # UTF-8 bytes are a conservative input-token planning proxy,
                    # not usage accounting. Reserve all allowed transport retries.
                    outbound_units, redacted_assignments = redact_units(model_units(case))
                    estimated = (len(json.dumps(outbound_units,ensure_ascii=False).encode('utf-8'))
                                 + len(PROMPT.encode('utf-8')) + 10000
                                 + provider.max_output_tokens) * (provider.retries+1)
                    if reserved_tokens + estimated > token_budget:
                        results.append({'status':'batch_budget_reached','reserved_token_estimate':reserved_tokens,
                                        'next_call_token_estimate':estimated,'budget':token_budget})
                        break
                    if automatic:
                        usage=c.execute("""select coalesce(sum(case when finished_at is null then reserved_attempts
                            else coalesce((metadata->>'attempts')::int,reserved_attempts) end),0) calls,
                            coalesce(sum(reserved_tokens),0) tokens
                            from company_profile_calls where execution_mode='automatic'
                            and (started_at at time zone 'Asia/Shanghai')::date=(now() at time zone 'Asia/Shanghai')::date""").fetchone()
                        if usage['calls']+provider.retries+1>control['auto_daily_calls'] or usage['tokens']+estimated>control['auto_daily_token_reservation']:
                            results.append({'status':'automatic_daily_budget_reached'})
                            break
                    reserved_tokens += estimated
                    c.execute('update company_profile_batches set reserved_token_estimate=%s where id=%s',(reserved_tokens,batch_id))
                    c.execute("update company_profile_jobs set status='running',attempts=attempts+1,updated_at=now() where company_id=%s and input_hash=%s", (cid,digest))
                    call_id = uuid.uuid4()
                    c.execute("insert into company_profile_calls(id,company_id,input_hash,status,batch_id,execution_mode,reserved_tokens,reserved_attempts) values(%s,%s,%s,'running',%s,%s,%s,%s)", (call_id,cid,digest,batch_id,'automatic' if automatic else 'historical',estimated,provider.retries+1))
                try:
                    # Source URLs and image/account access metadata stay local.
                    # Model quotes refer to unit indices; backend restores locators.
                    payload = {k: case[k] for k in ('company_id','name','verified_aliases')}
                    payload['units'] = outbound_units
                    response_schema = json.loads(Path(__file__).with_name('company_profile.schema.json').read_text(encoding='utf-8'))
                    model_prompt = PROMPT+'\n'+_taxonomy.PROFILE_GUIDANCE+'\n共享分类字典：'+json.dumps(_taxonomy.PROFILE_SECTORS,ensure_ascii=False)+'\n严格遵循此响应Schema：'+json.dumps(response_schema,ensure_ascii=False,separators=(',',':'))
                    result = provider.extract_company_profile(model_prompt, payload,
                        lambda raw: validate_profile(raw, case, provider.provider, provider.last_call['model']))
                    provider.last_call['reserved_token_estimate'] = estimated
                    provider.last_call['redacted_assignments'] = redacted_assignments
                    provider.last_call['budget_basis'] = 'utf8_input_bytes_plus_output_reservation_times_max_attempts'
                    result['prompt_hash']=provider.last_call.get('prompt_hash')
                    for field in result['fields'].values():
                        if field:
                            field['prompt_hash']=result['prompt_hash']
                    with s.db() as c:
                        current_company = c.execute('select * from companies where id=%s',(cid,)).fetchone()
                        fresh_case = build_case(c,current_company)
                        if fresh_case['input_hash'] != digest or current_company['merged_into'] or current_company['status']=='extraction_rejected':
                            c.execute("update company_profile_jobs set status='superseded',updated_at=now() where company_id=%s and input_hash=%s",(cid,digest))
                            provider.last_call['stale_result'] = result
                            c.execute("update company_profile_calls set status='superseded',metadata=%s,finished_at=now() where id=%s",(s.Jsonb(provider.last_call),call_id))
                            results.append({'company_id':str(cid),'status':'superseded'})
                            continue
                        old = c.execute('select profile from company_profile_current where company_id=%s', (cid,)).fetchone()
                        if not old:
                            old = c.execute('select data profile from entity_company_classifications where company_id=%s', (cid,)).fetchone()
                        previous = old['profile'] if old else {}
                        result['revision_comparison'] = {
                            'original_core_business': (previous.get('fields',{}).get('core_business') or {}).get('extracted_value') or previous.get('core_business'),
                            'updated_core_business': (result['fields'].get('core_business') or {}).get('extracted_value'),
                            'previous_sector':previous.get('primary_sector'),
                            'updated_sector':result['primary_sector'],
                            'source_note_ids':case['source_note_ids'],
                            'previous_version':previous.get('prompt_version') or previous.get('taxonomy_version'),
                            'current_version':result['prompt_version'],
                            'updated_at':result['extracted_at']}
                        version = c.execute('''insert into company_profile_versions(company_id,input_hash,profile,previous_value)
                            values(%s,%s,%s,%s) on conflict(company_id,input_hash) do update set input_hash=excluded.input_hash returning id''',
                            (cid,digest,s.Jsonb(result),s.Jsonb(old['profile']) if old else None)).fetchone()['id']
                        c.execute('''insert into company_profile_current(company_id,version_id,primary_sector,profile)
                            values(%s,%s,%s,%s) on conflict(company_id) do update set version_id=excluded.version_id,
                            primary_sector=excluded.primary_sector,profile=excluded.profile,updated_at=now()''',
                            (cid,version,result['primary_sector'],s.Jsonb(result)))
                        c.execute("update company_profile_jobs set status='succeeded',error=null,updated_at=now() where company_id=%s and input_hash=%s",(cid,digest))
                        c.execute("update company_profile_calls set status='succeeded',metadata=%s,finished_at=now() where id=%s",(s.Jsonb(provider.last_call),call_id))
                    results.append({'company_id':str(cid),'status':'succeeded','sector':result['primary_sector']})
                except Exception as exc:
                    # Exception bodies may contain provider credentials; store only class.
                    message = str(exc)
                    safe_error = message if re.fullmatch(r'[A-Z][A-Z0-9_]{2,80}', message) else type(exc).__name__
                    if safe_error == 'ValueError' and (provider.last_call or {}).get('rejected_structured_output'):
                        rejected=(provider.last_call or {})['rejected_structured_output']
                        try:
                            validate_profile(rejected,case,provider.provider,(provider.last_call or {}).get('model'))
                        except Exception as validation_error:
                            detail=str(validation_error)
                            if re.fullmatch(r'[A-Z][A-Z0-9_]{2,80}',detail):safe_error=detail
                    with s.db() as c:
                        c.execute("update company_profile_jobs set status=case when attempts>=3 then 'failed' else 'retry' end,error=%s,updated_at=now() where company_id=%s and input_hash=%s",(safe_error,cid,digest))
                        c.execute("update company_profile_calls set status='failed',metadata=%s,finished_at=now() where id=%s",(s.Jsonb(provider.last_call or {}),call_id))
                    results.append({'company_id':str(cid),'status':'failed','error':safe_error})
                    if safe_error == 'AUTHORIZATION_REQUIRED' or safe_error.startswith('LLM_HTTP_'):
                        break
                print(json.dumps(results[-1],ensure_ascii=False),flush=True)
        finally:
            batch_status = 'interrupted' if sys.exc_info()[0] else 'budget_reached' if any(r.get('status')=='batch_budget_reached' for r in results) else 'finished'
            try:
                with s.db() as c:
                    c.execute("update company_profile_batches set status=%s,finished_at=now() where id=%s",
                              (batch_status,batch_id))
            finally:
                lock.execute('select pg_advisory_unlock(90261130)')
    return results


if __name__ == '__main__':
    command = sys.argv[1]
    if command == 'init':
        print(json.dumps(initialize(),ensure_ascii=False),flush=True)
    elif command == 'step':
        print(json.dumps(step(int(sys.argv[2]) if len(sys.argv)>2 else 20),ensure_ascii=False),flush=True)
    elif command == 'drain':
        # Each bounded step releases the lock and rereads persistent pause state.
        while True:
            result = step(20)
            print(json.dumps({'batch':result},ensure_ascii=False),flush=True)
            if not result or isinstance(result,dict):
                break
            if any(r.get('status')=='batch_budget_reached' or r.get('error')=='AUTHORIZATION_REQUIRED'
                   or r.get('error','').startswith('LLM_HTTP_') for r in result):
                break
    elif command == 'historical':
        with s.db() as c:
            ids=[row['id'] for row in c.execute('select id from companies order by id').fetchall()]
        print(json.dumps({'historical_company_snapshot':len(ids),'maximum_attempts_per_item':3}),flush=True)
        # Finite run over the starting company set, not an ongoing subscription.
        for batch_number in range((len(ids)*3+19)//20+1):
            result=step(20,ids)
            print(json.dumps({'historical_batch':batch_number+1,'result':result},ensure_ascii=False),flush=True)
            if not result or isinstance(result,dict):
                break
            if any(r.get('error')=='AUTHORIZATION_REQUIRED' or r.get('error','').startswith('LLM_HTTP_') for r in result):
                break
            if len(result)==1 and result[0].get('status')=='batch_budget_reached':
                break
    elif command in ('pause','resume'):
        with s.db() as c:
            c.execute('update company_profile_control set paused=%s',(command=='pause',))
        print(command)
