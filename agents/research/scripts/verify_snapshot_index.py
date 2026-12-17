"""Read-only exact source-ID/date/provenance check; not overall acceptance."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import snapshot_tail,store

if __name__=='__main__':
    campaign=store.one("SELECT * FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1")
    proof=snapshot_tail.progress(campaign)
    reconciled=proof.get('source_inventory_reconciliation') or {}
    inventory=(proof.get('source_inventory') or {}).get('counts') or {}
    identity=proof.get('source_identity_comparison') or {}
    ready=proof.get('source_scan_readiness') or {}
    snapshot_complete=bool(ready.get('ready') and not proof.get('pending_metadata_chunks')
        and identity.get('exact_id_set_match') and inventory.get('selected_unique_ids')==reconciled.get('expected_from_source_inventory')
        and all(reconciled.get(key)==0 for key in ('missing_candidates','dates_unverified','missing_source_observations')))
    result={'checked_at':store.timestamp(),'read_only':True,'snapshot_index_validated':snapshot_complete,
        'snapshot_and_tail_acquisition_validated':bool(proof.get('passed')),'proof':proof,
        'overall_coverage_acceptance_claimed':False,
        'boundary':'Exact frozen official-snapshot IDs, v1 dates and source observations are checked independently of local corpus counts. Whole-period independent census, strata and other source inventories remain separate acceptance requirements.'}
    path=ROOT/'data/acceptance'/('snapshot-index-verification-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with path.open('x',encoding='utf-8') as output:json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'record':str(path),'snapshot_index_validated':snapshot_complete,
        'snapshot_and_tail_acquisition_validated':result['snapshot_and_tail_acquisition_validated'],
        'source_inventory_counts':inventory,'source_identity_comparison':identity,
        'source_index_reconciliation':reconciled,'pending_metadata_chunks':proof.get('pending_metadata_chunks'),
        'pending_tail_normalization_tasks':proof.get('pending_tail_normalization_tasks'),
        'tail_partitions_completed':proof.get('completed_partitions'),'tail_partitions_expected':proof.get('expected_partitions'),
        'error':proof.get('error')},ensure_ascii=False,default=str),flush=True)
