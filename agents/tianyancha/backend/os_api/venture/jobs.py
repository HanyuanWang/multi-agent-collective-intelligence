"""Persistent reservation and page commit primitives; never calls an LLM."""
from decimal import Decimal
import hashlib
import json
import uuid
from .repository import ingest
from psycopg.types.json import Jsonb

def enqueue_run(conn, filters, company_ids, capabilities):
    if capabilities.get('company_financing') is not True:
        raise ValueError('Company financing permission is not verified')
    if capabilities.get('storage_permitted') is not True:
        raise ValueError('Commercial data storage permission is not verified')
    ids=list(dict.fromkeys(company_ids))
    if not ids:
        raise ValueError('No verified companies selected')
    found=conn.execute('SELECT id FROM companies WHERE id=ANY(%s)',(ids,)).fetchall()
    if len(found)!=len(ids):
        raise ValueError('Selected company IDs include missing entities')
    run_id=uuid.uuid4().hex
    conn.execute('INSERT INTO venture_runs(id,filters,capabilities,max_calls) VALUES(%s,%s,%s,%s)',
                 (run_id,Jsonb(filters),Jsonb(capabilities),filters['max_calls']))
    inserted=conn.execute('''INSERT INTO venture_run_items(run_id,company_id)
        SELECT %s,c.id FROM companies c LEFT JOIN venture_company_checks checks ON checks.company_id=c.id
        WHERE c.id=ANY(%s) AND (checks.next_check_at IS NULL OR checks.next_check_at<=now())
        RETURNING company_id''',(run_id,ids)).fetchall()
    if not inserted:
        conn.execute("UPDATE venture_runs SET status='completed',stats=%s WHERE id=%s",(Jsonb({'queued_companies':0,'cache_skipped':len(ids)}),run_id))
    else:
        conn.execute('UPDATE venture_runs SET stats=%s WHERE id=%s',(Jsonb({'queued_companies':len(inserted)}),run_id))
    return {'id':run_id,'status':'queued' if inserted else 'completed','queued_companies':len(inserted)}

def lock_call(conn, call_id):
    # All paths lock run -> ledger -> item, matching reservation order at run level.
    reference=conn.execute('SELECT run_id FROM venture_call_ledger WHERE id=%s',(call_id,)).fetchone()
    if not reference:
        raise ValueError('Call not found')
    conn.execute('SELECT id FROM venture_runs WHERE id=%s FOR UPDATE',(reference['run_id'],))
    return conn.execute('SELECT * FROM venture_call_ledger WHERE id=%s FOR UPDATE',(call_id,)).fetchone()

def reserve_call(conn, run_id, company_id, page, *, unit_cost=None):
    """Commit this reservation BEFORE sending the external request.

    A crashed/ambiguous request consumes its reserved budget conservatively.
    """
    if type(page) is not int or page < 1:
        raise ValueError('Invalid page')
    cost = None if unit_cost is None else Decimal(str(unit_cost))
    if cost is not None and (not cost.is_finite() or cost < 0):
        raise ValueError('Invalid unit cost')
    run = conn.execute('SELECT * FROM venture_runs WHERE id=%s FOR UPDATE',(run_id,)).fetchone()
    if not run or run['status'] not in ('queued','running','partial'):
        raise ValueError('Run is not executable')
    item = conn.execute('SELECT * FROM venture_run_items WHERE run_id=%s AND company_id=%s FOR UPDATE',(run_id,company_id)).fetchone()
    if not item or item['next_page'] != page or item['status'] == 'completed':
        raise ValueError('Stale or invalid checkpoint')
    if conn.execute("SELECT id FROM venture_call_ledger WHERE run_id=%s AND company_id=%s AND status='reserved'",(run_id,company_id)).fetchone():
        raise ValueError('An unresolved call is already reserved')
    if run['max_cost'] is not None and cost is None:
        raise ValueError('Price must be verified before using a monetary budget')
    if run['reserved_calls'] >= run['max_calls'] or (run['max_cost'] is not None and run['reserved_cost'] + cost > run['max_cost']):
        conn.execute("UPDATE venture_runs SET status='budget_exhausted',updated_at=now() WHERE id=%s",(run_id,))
        return None
    call_id = uuid.uuid4().hex
    digest = hashlib.sha256(json.dumps([company_id,page]).encode()).hexdigest()
    conn.execute("UPDATE venture_runs SET reserved_calls=reserved_calls+1,reserved_cost=reserved_cost+%s,status='running',updated_at=now() WHERE id=%s",(cost or 0,run_id))
    conn.execute("INSERT INTO venture_call_ledger(id,run_id,company_id,tool_name,request_hash,page_number,status,reserved_cost,currency) VALUES(%s,%s,%s,'get_financing_records',%s,%s,'reserved',%s,%s)",
                 (call_id,run_id,company_id,digest,page,cost,run['currency']))
    return call_id

def commit_page(conn, call_id, records, *, has_more):
    """Caller commits events, ledger and checkpoint atomically."""
    if type(has_more) is not bool:
        raise ValueError('Pagination completion must be explicitly established')
    call = lock_call(conn,call_id)
    if not call or call['status'] != 'reserved':
        raise ValueError('Call is not pending')
    item = conn.execute('SELECT * FROM venture_run_items WHERE run_id=%s AND company_id=%s FOR UPDATE',(call['run_id'],call['company_id'])).fetchone()
    if not item or item['next_page'] != call['page_number']:
        raise ValueError('Stale checkpoint')
    if any(record.get('company_id') != call['company_id'] for record in records):
        raise ValueError('Response contains a different financing recipient')
    results = [ingest(conn,record) for record in records]
    changes=[dict(result,company_id=call['company_id'],call_id=call_id,page=call['page_number'])
             for result in results if result['action']!='unchanged']
    if changes:
        conn.execute("UPDATE venture_runs SET stats=jsonb_set(stats,'{event_changes}',COALESCE(stats->'event_changes','[]'::jsonb)||%s::jsonb),updated_at=now() WHERE id=%s",(Jsonb(changes),call['run_id']))
    conn.execute("UPDATE venture_call_ledger SET status='completed',finished_at=now() WHERE id=%s",(call_id,))
    conn.execute('UPDATE venture_run_items SET next_page=next_page+1,status=%s,updated_at=now() WHERE run_id=%s AND company_id=%s',('queued' if has_more else 'completed',call['run_id'],call['company_id']))
    if not has_more:
        conn.execute("INSERT INTO venture_company_checks(company_id,last_success_at,next_check_at,last_run_id) VALUES(%s,now(),now()+interval '1 day',%s) ON CONFLICT(company_id) DO UPDATE SET last_success_at=now(),next_check_at=now()+interval '1 day',last_run_id=EXCLUDED.last_run_id,updated_at=now()",(call['company_id'],call['run_id']))
    return results

def fail_call(conn, call_id, *, error_code, retryable=False):
    """Close a known failed call; ambiguous costs remain reserved."""
    allowed = {'timeout','transport_error','authorization_required','quota_exceeded',
               'schema_unverified','identity_conflict','provider_error'}
    if error_code not in allowed:
        raise ValueError('Use a sanitized failure category')
    call = lock_call(conn,call_id)
    if not call or call['status'] != 'reserved':
        raise ValueError('Call is not pending')
    conn.execute("UPDATE venture_call_ledger SET status='failed',error_code=%s,finished_at=now() WHERE id=%s",(error_code,call_id))
    conn.execute('UPDATE venture_run_items SET status=%s,attempts=attempts+1,error_code=%s,updated_at=now() WHERE run_id=%s AND company_id=%s',
                 ('queued' if retryable else 'failed',error_code,call['run_id'],call['company_id']))
    status = 'awaiting_authorization' if error_code=='authorization_required' else 'budget_exhausted' if error_code=='quota_exceeded' else 'partial' if retryable else 'failed'
    conn.execute('UPDATE venture_runs SET status=%s,error_code=%s,updated_at=now() WHERE id=%s',(status,error_code,call['run_id']))

def finish_run(conn, run_id):
    run = conn.execute('SELECT status FROM venture_runs WHERE id=%s FOR UPDATE',(run_id,)).fetchone()
    if not run:
        raise ValueError('Run not found')
    pending = conn.execute("SELECT count(*) AS n FROM venture_run_items WHERE run_id=%s AND status<>'completed'",(run_id,)).fetchone()['n']
    unresolved = conn.execute("SELECT count(*) AS n FROM venture_call_ledger WHERE run_id=%s AND status='reserved'",(run_id,)).fetchone()['n']
    if pending or unresolved:
        return False
    conn.execute("UPDATE venture_runs SET status='completed',error_code=NULL,updated_at=now() WHERE id=%s",(run_id,))
    return True
