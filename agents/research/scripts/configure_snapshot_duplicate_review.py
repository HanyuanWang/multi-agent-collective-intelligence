"""Dry-run by default; --apply adds only the reviewed campaign config pointer.

Before applying, preserve immutable campaign and scan snapshots. Never edits a
scan count/status, source ID inventory, source metadata or acceptance evidence.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg.types.json import Jsonb
from rt_agent import history, snapshot_duplicates, store

EVIDENCE = ROOT / 'data/acceptance' / 'snapshot-duplicate-audit-20261103T120802889774Z-47309ec5655c48fdbfda355ad58a34eb-header-validated.json'


def immutable(prefix, data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, default=str).encode('utf-8')
    directory = ROOT / 'data/acceptance'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (prefix + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + store.identifier() + '.json')
    with path.open('xb') as output:
        output.write(raw); output.flush(); os.fsync(output.fileno())
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}


def configure(campaign_id=None, apply=False):
    reference = {'path': str(EVIDENCE.resolve()), 'sha256': snapshot_duplicates.HEADER_SHA256}
    with store.connection() as conn:
        if campaign_id is None:
            ids = conn.execute("SELECT id FROM historical_campaigns WHERE config->>'bulk_bootstrap_asset'=%s", (snapshot_duplicates.SNAPSHOT_ID,)).fetchall()
            if len(ids) != 1:
                raise ValueError('Exactly one configured campaign required; pass --campaign-id explicitly')
            campaign_id = ids[0]['id']
        campaign = conn.execute('SELECT * FROM historical_campaigns WHERE id=%s' + (' FOR UPDATE' if apply else ''), (campaign_id,)).fetchone()
        if not campaign or campaign['config'].get('bulk_bootstrap_asset') != snapshot_duplicates.SNAPSHOT_ID:
            raise ValueError('Existing reviewed snapshot campaign required')
        asset = conn.execute('SELECT * FROM bulk_snapshot_assets WHERE id=%s' + (' FOR SHARE' if apply else ''), (snapshot_duplicates.SNAPSHOT_ID,)).fetchone()
        scan = conn.execute('SELECT * FROM bulk_snapshot_scans WHERE id=%s' + (' FOR SHARE' if apply else ''), (snapshot_duplicates.SCAN_ID,)).fetchone()
        config = campaign['config']
        scope = {'categories': list(dict.fromkeys(config.get('core', history.CORE) + config.get('cross', history.CROSS) + config.get('science', history.SCIENCE))),
                 'start_date': str(campaign['target_start']), 'end_date': str(campaign['target_end'])}
        decision = snapshot_duplicates.review(asset, scan, scope, reference)
        result = {'checked_at': store.timestamp(), 'campaign_id': campaign_id, 'dry_run': not apply,
                  'applied': False, 'candidate_reference': reference, 'existing_reference': config.get('snapshot_duplicate_review'),
                  'decision': decision, 'global_scan_state': scan['state'] if scan else None,
                  'independent_census_and_strata_still_required': True}
        if apply:
            if not decision['accepted']:
                raise ValueError('Review did not validate: ' + decision.get('error', 'unknown failure'))
            prior = config.get('snapshot_duplicate_review')
            if prior is not None and prior != reference:
                raise ValueError('A different historical review reference exists; preserved without replacement')
            backup = immutable('before-snapshot-duplicate-review', {'campaign': campaign, 'scan': scan,
                'reason': 'Preserve original configuration and globally anomalous scan before adding a target-scoped review reference'})
            result['backup'] = backup
            conn.execute("UPDATE historical_campaigns SET config=jsonb_set(config,'{snapshot_duplicate_review}',%s::jsonb,true) WHERE id=%s",
                         (Jsonb(reference), campaign_id))
            unchanged = conn.execute('SELECT * FROM bulk_snapshot_scans WHERE id=%s', (scan['id'],)).fetchone()
            if unchanged != scan:
                raise RuntimeError('Original scan ledger changed; configuration transaction rolled back')
            result['applied'] = True
    proof = immutable('snapshot-duplicate-review-configuration-' + ('applied' if apply else 'dry-run'), result)
    print(json.dumps({'campaign_id': campaign_id, 'dry_run': not apply, 'applied': result['applied'],
        'accepted': decision['accepted'], 'acknowledged_duplicate_lines': decision['acknowledged_duplicate_lines'],
        'global_scan_state': result['global_scan_state'], 'error': decision.get('error'), 'proof': proof}, ensure_ascii=False), flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--campaign-id')
    parser.add_argument('--apply', action='store_true')
    arguments = parser.parse_args()
    configure(arguments.campaign_id, arguments.apply)
