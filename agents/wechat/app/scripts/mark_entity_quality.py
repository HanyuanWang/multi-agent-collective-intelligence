"""Mark legacy rule-extracted company names that are not company names.

Read-only by default; pass --apply to write the marker. The marker is a single
profile key so it is fully reversible (see --clear).
"""
import sys, json
sys.path[:0]=['D:/YanXu/investment-agent/wechat-investment-agent',
              'D:/YanXu/investment-agent/wechat-intelligence',
              'D:/YanXu/investment-agent/wechat-collector-core',
              'D:/YanXu/investment-agent/.local-deps']
import wi_db as db
from psycopg.types.json import Jsonb
from wechat_ai_extract import name_rejection_reason

APPLY = '--apply' in sys.argv
CLEAR = '--clear' in sys.argv

rows = db.rows("""SELECT c.company_id,c.standard_name,c.profile FROM wechat_agent_business.companies c
                  WHERE c.verification_status='SOURCE_REPORTED'""")
suspect, clean = [], []
for row in rows:
    reason = name_rejection_reason(row['standard_name'], None, None)
    # A long Chinese-only name without a corporate suffix is almost always a
    # sentence fragment from the legacy regex.
    if reason is None and len(row['standard_name']) > 14 and not any(
            ch.isascii() and ch.isalpha() for ch in row['standard_name']):
        reason = 'NAME_TOO_LONG_CHINESE'
    (suspect if reason else clean).append((row, reason))

print(json.dumps({'total': len(rows), 'suspect': len(suspect), 'clean': len(clean)}, ensure_ascii=False))
from collections import Counter
print('reasons:', dict(Counter(r for _, r in suspect)))
print('--- 20 suspect samples')
for row, reason in suspect[:20]:
    print(f"  {reason:24s} {row['standard_name']}")
print('--- 15 kept samples (longest)')
for row, _ in sorted(clean, key=lambda x: -len(x[0]['standard_name']))[:15]:
    print(f"  {'':24s} {row['standard_name']}")

if APPLY:
    with db.connection() as c:
        for row, reason in suspect:
            profile = dict(row['profile'] or {})
            profile['entity_quality'] = 'SUSPECT'
            profile['entity_quality_reason'] = reason
            c.execute("UPDATE wechat_agent_business.companies SET profile=%s WHERE company_id=%s",
                      (Jsonb(profile), row['company_id']))
    print(f'marked {len(suspect)} suspect companies')
elif CLEAR:
    with db.connection() as c:
        c.execute("""UPDATE wechat_agent_business.companies
                     SET profile = profile - 'entity_quality' - 'entity_quality_reason'
                     WHERE profile ? 'entity_quality'""")
    print('markers cleared')
