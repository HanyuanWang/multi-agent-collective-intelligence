"""Resumable metadata ZIP transfer and integrity, never a network fixture corpus."""
import copy,hashlib,io,json,sys,tempfile,unittest,uuid,zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acquisition,bulk_snapshot as b,history,store
from test_store import IsolatedPostgresTest

def archive_fixture():
    output=io.BytesIO();member=b'{"id":"2511.00001","versions":[{"version":"v1","created":"Mon, 03 Nov 2025 00:00:00 GMT"}]}\n'
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:archive.writestr('arxiv-metadata-oai-snapshot.json',member)
    raw=output.getvalue();value=copy.deepcopy(b.manifest())
    value.update(expected_archive_bytes=len(raw),expected_member_bytes=len(member),expected_archive_md5=hashlib.md5(raw).hexdigest(),expected_archive_etag=hashlib.md5(raw).hexdigest())
    return raw,value

class BulkSnapshotTests(unittest.TestCase):
    def test_only_approved_official_dataset_version_and_byte_budget(self):
        value=b.manifest()
        for field,replacement in (('dataset','Unrelated/mirror'),('dataset_version',309),('expected_archive_bytes',b.MAX_ARCHIVE_BYTES+1),('download_url','https://evil.invalid/archive.zip')):
            with self.assertRaises(acquisition.AcquisitionError):b.validate_manifest({**value,field:replacement})

    def test_resume_must_match_source_object_total_etag_and_exact_range(self):
        _,value=archive_fixture();total=value['expected_archive_bytes']
        headers={'etag':'"'+value['expected_archive_etag']+'"','content-type':'application/zip','content-range':f'bytes 10-19/{total}','content-length':'10'}
        b.validate_headers(206,headers,value,10,19)
        for changed in ({'etag':'"different"'},{'content-range':f'bytes 0-9/{total}'},{'content-length':'9'}):
            with self.assertRaises(acquisition.AcquisitionError):b.validate_headers(206,{**headers,**changed},value,10,19)
        with self.assertRaises(acquisition.AcquisitionError):b.validate_headers(200,{**headers,'content-length':str(total)},value,10,19)

    def test_archive_sha_source_digest_member_crc_and_size_are_verified_without_extraction(self):
        raw,value=archive_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'public-metadata.zip';path.write_bytes(raw)
            verified=b.verify_archive(path,value)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),verified['archive_sha256'])
            with zipfile.ZipFile(path) as archive:self.assertEqual(archive.getinfo(value['member_name']).CRC,verified['member_crc32'])
            self.assertEqual([path],list(Path(directory).iterdir()))
            with self.assertRaises(acquisition.AcquisitionError):b.verify_archive(path,{**value,'expected_archive_md5':'0'*32})
            with self.assertRaises(acquisition.AcquisitionError):b.verify_archive(path,{**value,'expected_member_bytes':1})

    def test_calculated_paths_cannot_leave_explicit_directory(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(b,'DIRECTORY',Path(directory)):
            with self.assertRaises(acquisition.AcquisitionError):b.paths({'archive_path':str(Path(directory).parent/'outside.zip'),'partial_path':str(Path(directory)/'own.part')})

class BulkSnapshotPersistenceTests(IsolatedPostgresTest):
    def test_two_dispatches_resume_partial_then_verify_and_queue_scan(self):
        raw,value=archive_fixture();sid='SYNTHETIC-'+uuid.uuid4().hex
        with tempfile.TemporaryDirectory() as directory,patch.object(b,'DIRECTORY',Path(directory)),patch.object(b,'DEFAULT_CHUNK',(len(raw)+1)//2):
            archive=Path(directory)/'metadata.zip';partial=Path(directory)/'metadata.zip.part'
            with store.connection() as conn:
                conn.execute('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,member_name)
                   VALUES(%s,%s,%s,%s,%s)''',(sid,Jsonb(value),str(archive),str(partial),value['member_name']))
                tid=history.enqueue(conn,'historical','bulk_snapshot_download','SYNTHETIC-download:'+sid,{'snapshot_id':sid})
            @contextmanager
            def source(manifest,start,end):
                response=io.BytesIO(raw[start:end+1]);response.status=206
                yield response,{'etag':value['expected_archive_etag'],'content-type':'application/zip',
                   'content-range':f'bytes {start}-{end}/{len(raw)}','content-length':str(end-start+1)}
            with patch.object(b,'_range_response',side_effect=source):
                b.process_download(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,)))
                first=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(sid,))
                self.assertEqual('downloading',first['state'])
                self.assertGreater(first['downloaded_bytes'],0);self.assertLess(first['downloaded_bytes'],len(raw))
                self.assertFalse(archive.exists());self.assertTrue(partial.exists())
                b.process_download(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,)))
            complete=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(sid,))
            self.assertEqual('verified',complete['state']);self.assertIsNotNone(complete['verified_at'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(),complete['archive_sha256'])
            self.assertEqual(raw,archive.read_bytes())
            child=store.one("SELECT * FROM pipeline_queue WHERE kind='bulk_snapshot_scan' AND payload->>'snapshot_id'=%s",(sid,))
            self.assertIsNotNone(child);self.assertEqual('queued',child['state'])
            self.assertEqual('completed',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(tid,))['state'])

    def test_existing_untracked_public_path_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(b,'DIRECTORY',Path(directory)):
            path=Path(directory)/'cornell-arxiv-v310.zip.part';path.write_bytes(b'SYNTHETIC existing user file')
            # The per-test schema has no production/known cornell ID.
            with self.assertRaises(acquisition.AcquisitionError):b.seed()
            self.assertEqual(b'SYNTHETIC existing user file',path.read_bytes())
