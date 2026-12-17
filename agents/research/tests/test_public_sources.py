"""Publisher catalog fixtures and real isolated PostgreSQL transaction checks."""
import hashlib,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition,history,public_sources as p,store
from test_store import IsolatedPostgresTest

def response(body,url=p.ACL):
    raw=body.encode()
    return {'body':raw,'url':url,'raw_sha256':hashlib.sha256(raw).hexdigest(),'raw_path':'/SYNTHETIC/raw',
            'fetched_at':'2026-11-03T00:00:00Z'}

SCOPE={'catalog_url':p.ACL,'years':[2024,2025,2026],'target_start':'2024-11-03','target_end':'2026-11-02'}

class PublicCatalogTests(unittest.TestCase):
    def test_full_catalog_not_top_n_and_exact_host_year_filter(self):
        html=''.join(f'<a href="/events/synthetic{i}-2025/">2025</a>' for i in range(137))
        html+='<a href="/events/synthetic0-2025/">duplicate</a><a href="/events/old-2023/">old</a>'
        html+='<a href="https://aclanthology.org.evil.invalid/events/fake-2025/">not official</a>'
        found=p.parse_catalog(response(html),SCOPE['years'])
        self.assertEqual(137,len(found['events']))
        self.assertTrue(all('synthetic' in item['event_id'] for item in found['events']))

    def test_declared_entry_count_is_evidence_not_unique_work_denominator(self):
        found=p.parse_event(response('<ul><li><a href="/volumes/2025.acl-long/">Long papers</a> 1,603 papers</li></ul>',p.ACL+'events/acl-2025/'),[2025])
        self.assertEqual(1603,found['volumes'][0]['catalog_entries_reported'])
        self.assertIn('front matter',found['boundary'])
        self.assertEqual(p.ACL+'volumes/2025.acl-long/',found['volumes'][0]['url'])

    def test_empty_or_challenge_is_not_successful_zero_result_catalog(self):
        for html in ('<title>Just a moment</title>','<h1>Empty unexpected page</h1>'):
            with self.assertRaises(acquisition.AcquisitionError):p.parse_catalog(response(html),[2025])
        with self.assertRaises(acquisition.AcquisitionError):p.parse_event(response('<h1>No volumes</h1>',p.ACL+'events/test-2025/'),[2025])

    def test_source_itself_must_be_official_https(self):
        for url in ('http://aclanthology.org/','https://aclanthology.org.evil.invalid/'):
            with self.assertRaises(acquisition.AcquisitionError):p.parse_catalog(response('<a href="/events/a-2025/">a</a>',url),[2025])

class PublicCatalogPersistenceTests(IsolatedPostgresTest):
    def task(self,kind,payload):
        with store.connection() as conn:
            tid=history.enqueue(conn,'historical',kind,'SYNTHETIC-public:'+uuid.uuid4().hex,payload)
        return store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))

    def test_root_snapshot_child_tasks_and_cursor_are_durable_and_replay_safe(self):
        task=self.task('acl_manifest_expand',{'scope':SCOPE})
        source=response('<a href="/events/acl-2025/">ACL2025</a><a href="/events/acl-2026/">ACL2026</a>')
        with patch.object(p.acquisition,'fetch',return_value=source):
            p.process(task);p.process(task)
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        children=store.rows("SELECT * FROM pipeline_queue WHERE payload->>'manifest_task_id'=%s",(task['id'],))
        self.assertEqual('completed',current['state'])
        self.assertEqual(2,len(children))
        self.assertEqual(source['raw_sha256'],current['cursor']['catalog']['source']['raw_sha256'])
        self.assertFalse(p.summary(task['id'])['publisher_history_complete'])

    def test_failed_handoff_rolls_snapshot_cursor_and_all_children_back(self):
        task=self.task('acl_manifest_expand',{'scope':SCOPE})
        source=response('<a href="/events/acl-2025/">ACL2025</a>')
        with patch.object(p.acquisition,'fetch',return_value=source),patch.object(p.history,'enqueue',side_effect=RuntimeError('SYNTHETIC handoff interrupted')):
            with self.assertRaises(RuntimeError):p.process(task)
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual({},current['cursor'])
        self.assertEqual('queued',current['state'])
        self.assertEqual(0,store.one("SELECT count(*) n FROM pipeline_queue WHERE payload->>'manifest_task_id'=%s",(task['id'],))['n'])

    def test_replay_cannot_replace_frozen_catalog_with_a_newer_source_scope(self):
        task=self.task('acl_manifest_expand',{'scope':SCOPE})
        original=response('<a href="/events/acl-2025/">ACL2025</a>')
        with patch.object(p.acquisition,'fetch',return_value=original):p.process(task)
        with patch.object(p.acquisition,'fetch',side_effect=AssertionError('Committed frozen catalog must not refetch')):
            replay=p.process(task)
        self.assertEqual(original['raw_sha256'],replay['catalog']['source']['raw_sha256'])
        self.assertEqual(1,len(replay['event_tasks']))

    def test_event_enqueues_all_mature_volume_tasks_without_claiming_provider_complete(self):
        parent=self.task('acl_manifest_expand',{'scope':SCOPE})
        task=self.task('acl_manifest_event',{'scope':SCOPE,'manifest_task_id':parent['id'],'event_url':p.ACL+'events/acl-2025/',
                     'catalog_source':{'url':p.ACL,'raw_sha256':'a'*64}})
        source=response('<a href="/volumes/2025.acl-long/">Long</a><a href="/volumes/2025.acl-short/">Short</a>',p.ACL+'events/acl-2025/')
        with patch.object(p.acquisition,'fetch',return_value=source):
            p.process(task);p.process(task)
        current=store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task['id'],))
        self.assertEqual(2,len(current['cursor']['volume_tasks']))
        queued=store.rows('SELECT kind,payload FROM pipeline_queue WHERE id=ANY(%s)',(current['cursor']['volume_tasks'],))
        self.assertTrue(all(row['kind']=='proceedings_page' and row['payload']['scope']['provider']=='acl_anthology' for row in queued))
        self.assertFalse(current['cursor']['publisher_history_complete'])

