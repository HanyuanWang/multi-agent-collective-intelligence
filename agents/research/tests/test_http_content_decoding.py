# Synthetic compression/cache fixtures, no external network or production writes.
from contextlib import contextmanager
import gzip,hashlib,json,os,sys,tempfile,unittest,zlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition as a


class ContentDecodingTests(unittest.TestCase):
    def setUp(self):
        base=ROOT/'data/tmp';base.mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix='SYNTHETIC-decoding-',dir=base);self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name);self.raw=self.directory/'raw';self.raw.mkdir()
        env=patch.dict(os.environ,{'RT_DATA_DIR':str(self.directory),'RT_RAW_DIR':str(self.raw)});env.start();self.addCleanup(env.stop)
        self.body=b'<html><main>SYNTHETIC publication source evidence</main></html>'
        self.wire=gzip.compress(self.body);self.url='https://example.org/SYNTHETIC-compressed'
        self.state=self.directory/'SYNTHETIC-provider.json'
        @contextmanager
        def lock(_provider):yield self.state
        p=patch.object(a,'_provider_lock',lock);p.start();self.addCleanup(p.stop)
        p=patch.object(a,'_provider',return_value=('SYNTHETIC',0));p.start();self.addCleanup(p.stop)

    def test_valid_gzip_deflate_and_identity_are_complete(self):
        for encoding,wire in (('gzip',self.wire),('deflate',zlib.compress(self.body)),('identity',self.body)):
            with self.subTest(encoding=encoding):self.assertEqual(self.body,a._decode_content(wire,encoding,len(self.body)))

    def test_compression_bombs_exceed_decoded_budget(self):
        for encoding,wire in (('gzip',gzip.compress(b'x'*1_000_000)),('deflate',zlib.compress(b'x'*1_000_000))):
            with self.subTest(encoding=encoding),self.assertRaises(a.AcquisitionError) as error:a._decode_content(wire,encoding,1024)
            self.assertEqual('byte_budget',error.exception.code)

    def test_truncated_stream_bad_crc_and_unsupported_encoding_rejected(self):
        bad_crc=self.wire[:-8]+bytes([self.wire[-8]^1])+self.wire[-7:]
        for encoding,wire in (('gzip',self.wire[:-3]),('gzip',bad_crc),('deflate',zlib.compress(self.body)[:-2]),('br',b'unsupported')):
            with self.subTest(encoding=encoding),self.assertRaises(a.AcquisitionError):a._decode_content(wire,encoding,4096)

    def test_fetch_preserves_distinct_wire_and_decoded_source_then_new304_is_not_double_decoded(self):
        with patch.object(a,'_request_once',return_value=(200,{'content-encoding':'gzip','etag':'SYNTHETIC-v1'},self.wire)):
            first=a.fetch(self.url,4096)
        self.assertEqual(self.body,first['body']);self.assertEqual(self.body,Path(first['raw_path']).read_bytes())
        self.assertEqual(self.wire,Path(first['wire_source']['raw_path']).read_bytes())
        self.assertNotEqual(first['raw_sha256'],first['wire_source']['raw_sha256'])
        with patch.object(a,'_request_once',return_value=(304,{},b'')),patch.object(a,'_decode_content',side_effect=AssertionError('Must not double-decode the stored decoded body')):
            second=a.fetch(self.url,4096)
        self.assertEqual(self.body,second['body']);self.assertEqual(first['wire_source'],second['wire_source'])
        self.assertTrue(second['not_modified']);self.assertTrue(second['content_decoding']['decoded_body_stored'])

    def test_legacy304_compressed_cache_is_decoded_without_losing_original_wire(self):
        digest=hashlib.sha256(self.wire).hexdigest();old=self.raw/digest;old.write_bytes(self.wire)
        cache=self.directory/'http-cache';cache.mkdir();meta=cache/(hashlib.sha256(self.url.encode()).hexdigest()+'.json')
        meta.write_text(json.dumps({'url':self.url,'raw_path':str(old),'etag':'SYNTHETIC-old','headers':{'content-encoding':'gzip'}}),encoding='utf-8')
        with patch.object(a,'_request_once',return_value=(304,{},b'')):result=a.fetch(self.url,4096)
        self.assertEqual(self.body,result['body']);self.assertEqual(str(old.resolve()),result['wire_source']['raw_path'])
        self.assertEqual(self.wire,old.read_bytes());self.assertTrue(json.loads(meta.read_text())['content_decoding']['decoded_body_stored'])

    def test_decode_failure_keeps_wire_but_never_writes_success_cache(self):
        corrupted=self.wire[:-3]
        with patch.object(a,'_request_once',return_value=(200,{'content-encoding':'gzip'},corrupted)),self.assertRaises(a.AcquisitionError) as error:a.fetch(self.url,4096)
        self.assertEqual(corrupted,Path(error.exception.wire_source['raw_path']).read_bytes())
        cache=self.directory/'http-cache'/(hashlib.sha256(self.url.encode()).hexdigest()+'.json')
        self.assertFalse(cache.exists())

    def test_new304_rejects_tampered_wire_or_decoded_body(self):
        with patch.object(a,'_request_once',return_value=(200,{'content-encoding':'gzip','etag':'SYNTHETIC'},self.wire)):first=a.fetch(self.url,4096)
        wire_path=Path(first['wire_source']['raw_path']);wire_path.write_bytes(b'TAMPERED')
        with patch.object(a,'_request_once',return_value=(304,{},b'')),self.assertRaises(a.AcquisitionError) as error:a.fetch(self.url,4096)
        self.assertEqual('cache_integrity_failed',error.exception.code)
        wire_path.write_bytes(self.wire);Path(first['raw_path']).write_bytes(b'TAMPERED')
        with patch.object(a,'_request_once',return_value=(304,{},b'')),self.assertRaises(a.AcquisitionError) as error:a.fetch(self.url,4096)
        self.assertEqual('cache_integrity_failed',error.exception.code)


if __name__=='__main__':unittest.main()
