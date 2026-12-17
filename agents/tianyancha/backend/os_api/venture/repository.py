"""Transactional event storage; caller owns commit and checkpoint transaction."""
import hashlib
import json
import uuid
from psycopg.types.json import Jsonb
from .event_contract import validate_event

EVENT_FIELDS = ('company_id','company_name','credit_code','financing_date',
                'announcement_date','financing_round','financing_amount','currency',
                'valuation','investors','lead_investors','evidence_status')

def ingest(conn, record, *, merge_into=None, merge_evidence=None):
    event = validate_event(record)
    # Serialize all sources for the same company, including concurrent first inserts.
    company = conn.execute('SELECT id FROM companies WHERE id=%s FOR UPDATE',
                           (event['company_id'],)).fetchone()
    if not company:
        raise ValueError('Company must be resolved before financing ingestion')
    source = conn.execute('SELECT * FROM venture_event_sources WHERE source_provider=%s AND source_record_id=%s FOR UPDATE',
                          (event['source_provider'],event['source_record_id'])).fetchone()
    event_id = source['financing_event_id'] if source else merge_into or uuid.uuid4().hex
    current = conn.execute('SELECT * FROM venture_financing_events WHERE financing_event_id=%s FOR UPDATE', (event_id,)).fetchone()
    if current and current['company_id'] != event['company_id']:
        raise ValueError('Source record identity conflict')
    if merge_into and source and merge_into != event_id:
        raise ValueError('Source already belongs to a different event')
    if merge_into and not source and (not current or not merge_evidence):
        raise ValueError('Cross-source merge requires existing event and explicit evidence')
    snapshot = dict(event)
    if merge_into and not source:
        snapshot['merge_evidence'] = merge_evidence
    digest = hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    latest = conn.execute('SELECT payload_hash FROM venture_event_versions WHERE source_reference=%s ORDER BY id DESC LIMIT 1', (source['id'],)).fetchone() if source else None
    if latest and latest['payload_hash'] == digest:
        return {'event_id':event_id,'action':'unchanged'}
    values = [Jsonb(event[key]) if key in ('valuation','investors','lead_investors') else event[key] for key in EVENT_FIELDS]
    if not current:
        conn.execute('INSERT INTO venture_financing_events(financing_event_id,'+','.join(EVENT_FIELDS)+') VALUES('+','.join(['%s']*(len(EVENT_FIELDS)+1))+')', [event_id]+values)
    elif source:
        source_count=conn.execute('SELECT count(*) AS n FROM venture_event_sources WHERE financing_event_id=%s',(event_id,)).fetchone()['n']
        if current['evidence_status'] == 'needs_review' or source_count > 1:
            conn.execute("UPDATE venture_financing_events SET evidence_status='needs_review',updated_at=now() WHERE financing_event_id=%s",(event_id,))
        else:
            conn.execute('UPDATE venture_financing_events SET '+','.join(key+'=%s' for key in EVENT_FIELDS)+',updated_at=now() WHERE financing_event_id=%s', values+[event_id])
    else:
        # Additional source claims remain in versions, never silently overwrite conflicts.
        conn.execute("UPDATE venture_financing_events SET evidence_status='needs_review',updated_at=now() WHERE financing_event_id=%s",(event_id,))
    source_id = source['id'] if source else uuid.uuid4().hex
    conn.execute('INSERT INTO venture_event_sources(id,financing_event_id,source_provider,source_record_id,source_url) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(source_provider,source_record_id) DO UPDATE SET source_url=EXCLUDED.source_url,updated_at=now()',
                 (source_id,event_id,event['source_provider'],event['source_record_id'],event['source_url']))
    conn.execute('INSERT INTO venture_event_versions(financing_event_id,source_reference,payload_hash,snapshot) VALUES(%s,%s,%s,%s)',(event_id,source_id,digest,Jsonb(snapshot)))
    return {'event_id':event_id,'action':'updated' if source else 'merged' if current else 'created'}
