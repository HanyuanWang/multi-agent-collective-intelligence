"""Real isolated PostgreSQL queue-lane and snapshot-tail scheduling regressions."""
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import history, store


class BulkQueueTests(IsolatedPostgresTest):
    def setUp(self):
        # Role is a free-form SQL filter; a unique synthetic role prevents one
        # retained test's unclaimed rows affecting another test's queue order.
        self.role = 'SYNTHETIC-normalization-' + uuid.uuid4().hex

    def enqueue(self, kind, payload=None, role=None, state='queued', delay=-60):
        with store.connection() as conn:
            tid = history.enqueue(conn, role or self.role, kind, 'SYNTHETIC:' + uuid.uuid4().hex,
                                  dict(payload or {}, synthetic=True))
            conn.execute("UPDATE pipeline_queue SET state=%s,next_run_at=now()+(%s*interval '1 second') WHERE id=%s",
                         (state, delay, tid))
        return tid

    def state(self, tid):
        return store.one('SELECT state,claimed_by,heartbeat FROM pipeline_queue WHERE id=%s', (tid,))

    def test_include_and_exclude_lanes_cannot_steal_each_others_higher_priority_work(self):
        local = self.enqueue('bulk_snapshot_scan', {'priority': 'bulk_bootstrap'})
        network = self.enqueue('proceedings_page', {'force': True})
        irrelevant_role = self.enqueue('bulk_snapshot_scan', {'force': True}, role=self.role + '-different')
        selected = history.claim_pipeline(self.role, 'SYNTHETIC local worker', kinds=['bulk_snapshot_scan'])
        self.assertEqual(local, selected['id'])
        self.assertEqual('queued', self.state(network)['state'])
        self.assertEqual('queued', self.state(irrelevant_role)['state'])
        selected = history.claim_pipeline(self.role, 'SYNTHETIC network worker', exclude_kinds=['bulk_snapshot_scan'])
        self.assertEqual(network, selected['id'])
        self.assertIsNone(history.claim_pipeline(self.role, 'SYNTHETIC local worker', kinds=['bulk_snapshot_scan']))
        self.assertEqual('running', self.state(local)['state'])
        self.assertEqual('SYNTHETIC local worker', self.state(local)['claimed_by'])
        self.assertIsNotNone(self.state(local)['heartbeat'])

    def test_normalization_bulk_metadata_and_deferred_taxonomy_remain_separate_when_filtered(self):
        l1 = self.enqueue('bulk_metadata_page', {'priority': 'bulk_bootstrap'})
        taxonomy = self.enqueue('bulk_taxonomy_page', {'force': True})
        ordinary = self.enqueue('metadata_page', {'force': True})
        selected = history.claim_pipeline(self.role, 'SYNTHETIC L1 lane', kinds=['bulk_metadata_page'])
        self.assertEqual(l1, selected['id'])
        selected = history.claim_pipeline(self.role, 'SYNTHETIC ordinary lane',
                                           exclude_kinds=['bulk_metadata_page', 'bulk_taxonomy_page'])
        self.assertEqual(ordinary, selected['id'])
        self.assertEqual('queued', self.state(taxonomy)['state'])
        selected = history.claim_pipeline(self.role, 'SYNTHETIC taxonomy lane', kinds=['bulk_taxonomy_page'])
        self.assertEqual(taxonomy, selected['id'])

    def test_empty_include_list_matches_nothing_and_exclusion_wins_intersection(self):
        tid = self.enqueue('bulk_snapshot_scan')
        self.assertIsNone(history.claim_pipeline(self.role, 'SYNTHETIC empty lane', kinds=[]))
        self.assertEqual('queued', self.state(tid)['state'])
        self.assertIsNone(history.claim_pipeline(self.role, 'SYNTHETIC conflicting filters',
                                                kinds=['bulk_snapshot_scan'], exclude_kinds=['bulk_snapshot_scan']))
        self.assertEqual(tid, history.claim_pipeline(self.role, 'SYNTHETIC unrestricted', exclude_kinds=[])['id'])

    def test_future_and_terminal_rows_are_not_claimed_but_due_retry_is(self):
        future = self.enqueue('bulk_snapshot_scan', {'force': True}, delay=3600)
        terminal = self.enqueue('bulk_snapshot_scan', {'force': True}, state='completed')
        retry = self.enqueue('bulk_snapshot_scan', state='retry_wait')
        selected = history.claim_pipeline(self.role, 'SYNTHETIC retry lane', kinds=['bulk_snapshot_scan'])
        self.assertEqual(retry, selected['id'])
        self.assertEqual('queued', self.state(future)['state'])
        self.assertEqual('completed', self.state(terminal)['state'])
        self.assertIsNone(history.claim_pipeline(self.role, 'SYNTHETIC retry lane', kinds=['bulk_snapshot_scan']))

    def test_skip_locked_lane_skips_owned_row_without_duplicate_claims(self):
        locked = self.enqueue('bulk_snapshot_scan', {'force': True}, delay=-120)
        other = self.enqueue('bulk_snapshot_scan', {'force': True}, delay=-60)
        with store.connection() as holding:
            holding.execute('SELECT id FROM pipeline_queue WHERE id=%s FOR UPDATE', (locked,))
            with ThreadPoolExecutor(max_workers=1) as pool:
                selected = pool.submit(history.claim_pipeline, self.role, 'SYNTHETIC parallel lane',
                                       ['bulk_snapshot_scan']).result(timeout=10)
            self.assertEqual(other, selected['id'])
            self.assertEqual('queued', self.state(locked)['state'])
        self.assertEqual(locked, history.claim_pipeline(self.role, 'SYNTHETIC released lane', kinds=['bulk_snapshot_scan'])['id'])
        self.assertIsNone(history.claim_pipeline(self.role, 'SYNTHETIC repeated claim', kinds=['bulk_snapshot_scan']))

    def test_bulk_priority_is_respected_within_an_included_lane(self):
        ordinary = self.enqueue('bulk_snapshot_scan', delay=-180)
        bootstrap = self.enqueue('bulk_snapshot_scan', {'priority': 'bulk_bootstrap'}, delay=-120)
        forced = self.enqueue('bulk_snapshot_scan', {'force': True}, delay=-60)
        claimed = [history.claim_pipeline(self.role, 'SYNTHETIC priority lane', kinds=['bulk_snapshot_scan'])['id']
                   for _ in range(3)]
        self.assertEqual([forced, bootstrap, ordinary], claimed)

    def test_snapshot_tail_precedes_older_core_without_bypassing_kind_due_or_metadata_filters(self):
        campaign_id, snapshot_id = 'SYNTHETIC-' + uuid.uuid4().hex, 'SYNTHETIC-' + uuid.uuid4().hex
        store.one('''INSERT INTO historical_campaigns(id,identity_key,target_start,target_end,harvest_cutoff,
          earliest_datestamp,config,discovery) VALUES(%s,%s,'2024-11-03','2026-11-02','2026-11-03','2007-01-01',
          '{"preferred_metadata_prefix":"arXivRaw"}','{"synthetic":true}') RETURNING id''', (campaign_id, campaign_id))
        store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name)
          VALUES(%s,'{"synthetic":true}','SYNTHETIC-no-file.zip','SYNTHETIC-no-file.part','SYNTHETIC') RETURNING id''', (snapshot_id,))
        self.addCleanup(lambda: store.one("""UPDATE historical_partitions SET next_run_at=now()+interval '100 years'
          WHERE campaign_id=%s RETURNING id""", (campaign_id,)))

        def partition(category, scope='cross', tail=False, state='queued', delay=-60, prefix='arXivRaw', kind='historical'):
            pid = store.identifier()
            store.one('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
              metadata_prefix,start_datestamp,end_datestamp,state,next_run_at,partition_kind)
              VALUES(%s,%s,%s,%s,%s,%s,%s,'2026-10-24','2026-11-03',%s,now()+(%s*interval '1 second'),%s) RETURNING id''',
                      (pid, campaign_id, pid, category, scope, 'SYNTHETIC:' + category, prefix, state, delay, kind))
            if tail:
                store.one('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
                  VALUES(%s,%s,%s,%s,7,now()) RETURNING partition_id''', (campaign_id, snapshot_id, category, pid))
            return pid

        legacy_core = partition('cs.AI', scope='core', delay=-3600)
        tail_cross = partition('cs.CR', tail=True)
        ordinary_cross = partition('cs.NE', delay=-3600)
        future_tail = partition('cs.DC', tail=True, delay=3600)
        incompatible = partition('cs.CL', scope='core', tail=True, prefix='arXiv')
        finished = partition('cs.PF', tail=True, state='completed')
        incremental = partition('cs.IR', scope='core', kind='incremental')
        claimed = [history.claim_partition('historical', 'SYNTHETIC history worker')['id'] for _ in range(3)]
        self.assertEqual([tail_cross, legacy_core, ordinary_cross], claimed)
        self.assertIsNone(history.claim_partition('historical', 'SYNTHETIC history worker'))
        self.assertEqual(incremental, history.claim_partition('incremental', 'SYNTHETIC incremental worker')['id'])
        for pid in (future_tail, incompatible):
            self.assertEqual('queued', store.one('SELECT state FROM historical_partitions WHERE id=%s', (pid,))['state'])
        self.assertEqual('completed', store.one('SELECT state FROM historical_partitions WHERE id=%s', (finished,))['state'])
        persisted = store.one('SELECT * FROM historical_partitions WHERE id=%s', (tail_cross,))
        self.assertEqual('running', persisted['state'])
        self.assertEqual('SYNTHETIC history worker', persisted['claimed_by'])
        self.assertEqual(tail_cross, store.job(tail_cross)['scope']['partition_id'])
