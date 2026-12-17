"""Read-only triage of already saved high-value claims, no platform requests."""
import json
import pg_store as s
from fastapi.encoders import jsonable_encoder
with s.db() as c:
 c.execute('SET TRANSACTION READ ONLY')
 rows=c.execute("""SELECT co.id,co.name,co.status,ev.status AS verification_state,
 (SELECT count(*) FROM note_company_mentions m WHERE m.company_id=co.id) AS mentions,
 (SELECT jsonb_agg(jsonb_build_object('status',i.announcement_status,'round',i.round,'amount',i.amount_text,'investors',i.investors)) FROM investment_events i WHERE i.company_id=co.id AND i.announcement_status NOT LIKE 'duplicate_of:%') AS funding_claims
 FROM companies co LEFT JOIN entity_validation ev ON ev.company_id=co.id
 WHERE co.merged_into IS NULL AND co.status NOT IN ('extraction_rejected','non_company')
 ORDER BY mentions DESC,co.name LIMIT 12""").fetchall()
 print(json.dumps(jsonable_encoder(rows),ensure_ascii=False,indent=2))
