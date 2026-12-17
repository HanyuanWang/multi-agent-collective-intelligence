"""Real loopback transport fixtures: no public URL/network or production DB."""
import http.server,os,socket,sys,threading,time,unittest
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition as a


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    disconnected=threading.Event()
    def log_message(self,*_):pass
    def do_GET(self):
        try:
            if self.path=='/complete':
                raw=b'SYNTHETIC complete source body';self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            elif self.path=='/slow-body':
                self.send_response(200);self.send_header('Content-Length','50');self.end_headers()
                for _ in range(50):self.wfile.write(b'x');self.wfile.flush();time.sleep(.04)
            elif self.path=='/slow-headers':
                self.wfile.write(b'HTTP/1.1 200 OK\r\nX-Drip: ');self.wfile.flush()
                for _ in range(50):self.wfile.write(b'x');self.wfile.flush();time.sleep(.04)
                self.wfile.write(b'\r\nContent-Length: 2\r\n\r\nok')
            elif self.path=='/too-big-header':
                self.send_response(200);self.send_header('Content-Length','1024');self.end_headers();self.wfile.write(b'x'*1024)
            elif self.path=='/too-big-unknown':
                self.send_response(200);self.send_header('Connection','close');self.end_headers();self.wfile.write(b'x'*1024);self.close_connection=True
            elif self.path=='/truncated':
                self.send_response(200);self.send_header('Content-Length','100');self.send_header('Connection','close');self.end_headers();self.wfile.write(b'xx');self.close_connection=True
            elif self.path=='/not-modified':
                self.send_response(304);self.send_header('Content-Length','100');self.end_headers()
            elif self.path=='/no-content':
                self.send_response(204);self.end_headers()
        except (BrokenPipeError,ConnectionResetError,OSError):
            self.disconnected.set()
        finally:self.close_connection=True


class HttpDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.server.daemon_threads=True
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(2)
    def request(self,path,max_bytes=4096,budget='2'):
        url='http://synthetic.invalid:'+str(self.server.server_port)+path
        with patch.object(a,'public_target',return_value=(urlsplit(url),'127.0.0.1')),patch.dict(os.environ,{'RT_HTTP_TOTAL_TIMEOUT_SECONDS':budget}):
            return a._request_once(url,max_bytes,{})
    def test_complete_response_is_returned_in_full(self):
        status,headers,raw=self.request('/complete')
        self.assertEqual(200,status);self.assertEqual(b'SYNTHETIC complete source body',raw)
        self.assertEqual(len(raw),int(headers['content-length']))
    def test_slow_drip_body_hits_total_deadline_and_closes_socket(self):
        Handler.disconnected.clear();started=time.monotonic()
        with self.assertRaises(a.AcquisitionError) as error:self.request('/slow-body',budget='.2')
        self.assertEqual('request_deadline_exceeded',error.exception.code)
        self.assertLess(time.monotonic()-started,1.5)
        self.assertTrue(Handler.disconnected.wait(1),'Server should observe the timed-out client socket closing')
    def test_drip_response_headers_are_also_bounded(self):
        started=time.monotonic()
        with self.assertRaises(a.AcquisitionError) as error:self.request('/slow-headers',budget='.2')
        self.assertEqual('request_deadline_exceeded',error.exception.code);self.assertLess(time.monotonic()-started,1.5)
    def test_excessive_body_rejected_with_and_without_content_length(self):
        for route in ('/too-big-header','/too-big-unknown'):
            with self.assertRaises(a.AcquisitionError) as error:self.request(route,128)
            self.assertEqual('byte_budget',error.exception.code)
    def test_early_eof_is_not_a_complete_success(self):
        with self.assertRaises(a.AcquisitionError) as error:self.request('/truncated')
        self.assertEqual('response_incomplete',error.exception.code)
    def test_legitimate_bodyless_responses_are_not_false_truncation(self):
        for route,status in (('/not-modified',304),('/no-content',204)):
            result=self.request(route);self.assertEqual(status,result[0]);self.assertEqual(b'',result[2])
    def test_invalid_total_deadline_configuration_is_rejected(self):
        for value in ('0','-1','nan','inf','broken'):
            with self.assertRaises(a.AcquisitionError) as error:self.request('/complete',budget=value)
            self.assertEqual('invalid_network_timeout',error.exception.code)
    def test_tls_like_stall_is_interrupted_and_original_hostname_is_retained(self):
        class Sock:
            def __init__(self):self.closed=threading.Event();self.timeouts=[]
            def settimeout(self,value):self.timeouts.append(value)
            def shutdown(self,_):self.closed.set()
            def close(self):self.closed.set()
        sock=Sock();made=[]
        class TLS:
            def __init__(self,host,port,timeout,context):self.host=host;self.port=port;self.timeout=timeout;self.sock=None;made.append(self)
            def request(self,*args,**kwargs):
                self.sock=self._create_connection((self.host,self.port),self.timeout)
                self.sock.closed.wait(2)
                raise OSError('SYNTHETIC stalled TLS/header stage interrupted')
            def close(self):
                if self.sock:self.sock.close()
        url='https://synthetic.invalid/source'
        with patch.object(a,'public_target',return_value=(urlsplit(url),'93.184.216.34')),patch.object(a.http.client,'HTTPSConnection',TLS),patch.object(a.socket,'create_connection',return_value=sock),patch.dict(os.environ,{'RT_HTTP_TOTAL_TIMEOUT_SECONDS':'.15'}):
            started=time.monotonic()
            with self.assertRaises(a.AcquisitionError) as error:a._request_once(url,100,{})
        self.assertEqual('request_deadline_exceeded',error.exception.code);self.assertLess(time.monotonic()-started,1)
        self.assertEqual('synthetic.invalid',made[0].host);self.assertTrue(sock.closed.is_set())
        self.assertTrue(all(0<t<=.15 for t in sock.timeouts))


if __name__=='__main__':unittest.main()
