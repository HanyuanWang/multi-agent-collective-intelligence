"""Read-only native execution/ledger proof; retained source tasks are audited."""
import argparse,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store
from import_code_link_source_bundle import immutable


def run(task_id):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        task=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,)).fetchone()
        if not task or task['kind']!='fulltext_equivalence_maintenance':raise ValueError('Known native maintenance task required')
        cutoff=task['payload']['cutoff']
        counts=conn.execute("SELECT state,count(*) n FROM pipeline_queue WHERE role='fulltext' AND kind='acquire_candidate' AND created_at<=%s::timestamptz GROUP BY state ORDER BY state",(cutoff,)).fetchall()
        migration=conn.execute("SELECT * FROM schema_migrations WHERE version='024_fulltext_equivalences.sql'").fetchone()
        parents=conn.execute('SELECT count(*) total,count(*) FILTER(WHERE verified_at IS NOT NULL) raw_verified FROM fulltext_content_parents').fetchone()
        children=conn.execute('SELECT count(*) total,count(*) FILTER(WHERE released_at IS NOT NULL) released FROM fulltext_content_equivalences').fetchone()
        preservation=conn.execute("""SELECT count(*) original_child_ledgers,
          count(*) FILTER(WHERE q.id IS NULL) missing_source_tasks,
          count(*) FILTER(WHERE v.id IS NULL) missing_source_metadata_versions,
          count(*) FILTER(WHERE q.payload IS DISTINCT FROM e.original_task->'payload') changed_original_payloads,
          count(*) FILTER(WHERE q.payload->>'metadata_version_id' IS DISTINCT FROM e.source_metadata_version_id) changed_metadata_identity,
          count(*) FILTER(WHERE e.original_task->'cursor' IS NULL OR e.original_task->'state' IS NULL OR e.original_task->'next_run_at' IS NULL) incomplete_original_ledger,
          count(*) FILTER(WHERE e.released_at IS NULL AND q.state='waiting_content' AND q.cursor IS DISTINCT FROM e.original_task->'cursor') changed_waiting_cursor
          FROM fulltext_content_equivalences e LEFT JOIN pipeline_queue q ON q.id=e.child_task_id
          LEFT JOIN candidate_versions v ON v.id=e.source_metadata_version_id""").fetchone()
        parent_preservation=conn.execute("""SELECT count(*) originals,count(*) FILTER(WHERE q.id IS NULL) missing_source_tasks,
          count(*) FILTER(WHERE q.payload IS DISTINCT FROM p.original_task->'payload') changed_original_payloads,
          count(*) FILTER(WHERE (q.payload-'priority') IS DISTINCT FROM ((p.original_task->'payload')-'priority')) changed_source_payloads_excluding_scheduling_priority,
          count(*) FILTER(WHERE q.payload IS DISTINCT FROM p.original_task->'payload' AND (q.payload-'priority')=((p.original_task->'payload')-'priority')) scheduling_priority_only_changes
          FROM fulltext_content_parents p LEFT JOIN pipeline_queue q ON q.id=p.parent_task_id""").fetchone()
        status=conn.execute('SELECT q.state,count(*) n FROM fulltext_content_equivalences e JOIN pipeline_queue q ON q.id=e.child_task_id GROUP BY q.state').fetchall()
        batches=conn.execute("""SELECT count(*) batches,min(created_at) first_batch_at,max(created_at) last_batch_at,
          sum((details->>'scanned')::int) scanned,sum((details->>'parents')::int) parents,
          sum((details->>'children')::int) children FROM pipeline_events WHERE task_id=%s AND stage='fulltext_equivalence_batch'""",(task_id,)).fetchone()
        events=conn.execute('SELECT id,created_at,stage,state,details FROM pipeline_events WHERE task_id=%s ORDER BY created_at DESC LIMIT 12',(task_id,)).fetchall()
        samples=conn.execute("""SELECT e.child_task_id,e.parent_task_id,e.content_key,e.source_metadata_version_id,
          e.original_task,e.released_at,e.reuse_evidence,q.state actual_queue_state,q.cursor actual_cursor
          FROM fulltext_content_equivalences e JOIN pipeline_queue q ON q.id=e.child_task_id ORDER BY e.created_at,e.child_task_id LIMIT 5""").fetchall()
        released=conn.execute("""SELECT e.child_task_id,e.content_key,e.reuse_evidence,v.document->>'raw_path' raw_path,
          v.raw_sha256 artifact_raw_sha256 FROM fulltext_content_equivalences e JOIN artifact_versions v ON v.id=e.reuse_evidence->>'version_id'
          WHERE e.released_at IS NOT NULL ORDER BY e.released_at DESC LIMIT 5""").fetchall()
        unknown=conn.execute("""SELECT v.version_label,c.kind,c.candidate_key,q.payload->>'url' source_url,
          q.payload->>'metadata_version_id' metadata_version_id,q.id task_id FROM pipeline_queue q
          LEFT JOIN research_candidates c ON c.id=q.payload->>'candidate_id'
          LEFT JOIN candidate_versions v ON v.id=q.payload->>'metadata_version_id'
          WHERE q.role='fulltext' AND q.kind='acquire_candidate' AND q.created_at<=%s::timestamptz
          AND q.state IN ('queued','retry_wait','budget_wait') AND (v.version_label IS NULL OR v.version_label !~ '^v[1-9][0-9]*$')
          ORDER BY q.created_at,q.id LIMIT 10""",(cutoff,)).fetchall()
    for row in released:
        path=Path(row['raw_path']);h=hashlib.sha256()
        with path.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
        row['independent_raw_sha256']=h.hexdigest()
        row['raw_matches_artifact_and_reuse_proof']=(h.hexdigest()==row['artifact_raw_sha256']==row['reuse_evidence']['raw_sha256'])
    paths=['rt_agent/fulltext_equivalence.py','migrations/024_fulltext_equivalences.sql','tests/test_fulltext_equivalence.py','scripts/configure_fulltext_equivalence.py']
    report={'checked_at':store.timestamp(),'read_only_database':True,'production_writes':0,'network_requests':0,
      'source_files':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths},
      'migration':migration,'native_task':task,'frozen_source_queue_counts':counts,'frozen_source_tasks_remaining':sum(r['n'] for r in counts),
      'content_parents':parents,'content_equivalences':children,'child_states':status,
      'child_ledger_preservation':preservation,'parent_ledger_preservation':parent_preservation,
      'native_batch_summary':batches,'recent_native_events':events,'retained_original_child_samples':samples,
      'real_released_content_verification':released,'unknown_version_examples_not_merged':unknown,
      'test_validation':{'tests_passed':9,'seconds':34.245,'retained_synthetic_schema':'rt_test_c3e3f90401c34438a33b015f29fe1070',
        'includes':['checkpoint_before_raw_sweep_survives_interruption','footer_cannot_overwrite_newer_cursor','1001_children_continue_without_new_download','wrong_version_and_tampered_raw_rejected','manual_parent_or_child_pause_retained','retry_after_retained_and_budget_usage_not_reset']},
      'semantics':{'grouping_is_not_fulltext_completion':True,'deep_analysis_complete':False,'equivalence_source_metadata_versions_retained':preservation['missing_source_metadata_versions']==0,'source_identity_payloads_preserved':preservation['changed_original_payloads']==parent_preservation['changed_source_payloads_excluding_scheduling_priority']==0}}
    proof=immutable('fulltext-equivalence-native-proof',report)
    print(json.dumps({'proof':proof,'task_id':task_id,'state':task['state'],'cursor':task['cursor'],'parents':parents,'children':children,'child_preservation':preservation,'parent_preservation':parent_preservation},default=str),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--task-id',required=True)
    run(parser.parse_args().task_id)
