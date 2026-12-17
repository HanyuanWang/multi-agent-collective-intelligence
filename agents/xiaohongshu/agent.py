"""Independent, local-only XHS evidence intake. No platform session scraping."""
import sqlite3,json,hashlib,datetime,argparse,threading,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
ROOT=Path(__file__).resolve().parent
DB=ROOT/'runtime'/'intelligence.sqlite3'
def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
class ClosingConnection(sqlite3.Connection):
 def __exit__(self,*args):
  try:return super().__exit__(*args)
  finally:self.close()
def connect():
 DB.parent.mkdir(exist_ok=True)
 c=sqlite3.connect(DB,factory=ClosingConnection);c.row_factory=sqlite3.Row
 c.executescript('''CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY,name TEXT,status TEXT,evidence TEXT);
 CREATE TABLE IF NOT EXISTS coverage(account_id TEXT PRIMARY KEY,start TEXT,end TEXT,cursor TEXT,status TEXT,reason TEXT,last_check TEXT);
 CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,account_id TEXT,hash TEXT,payload TEXT,created TEXT);
 CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY,note_id TEXT,kind TEXT,subject TEXT,quote TEXT,locator TEXT,status TEXT,payload TEXT);
 CREATE TABLE IF NOT EXISTS logs(time TEXT,action TEXT,status TEXT,detail TEXT);
 CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);''')
 return c
def seed():
 names=['云汉 AI 孵化器','云汉 AI 创投','锦秋基金杨洁','天空工场创投雷鸣','真格基金何智亮','小米战投杨瑄','许华哲','印奇','吴玮杰','锦秋基金','奇绩创坛','真格基金','36氪','创业邦','Founder Park','极客公园','机器之心','量子位','甲子光年','投资界','投中网']
 with connect() as c:
  for i,name in enumerate(names):
   aid=['42264368895','27762340839'][i] if i<2 else 'candidate:'+name
   c.execute('INSERT OR IGNORE INTO accounts VALUES(?,?,?,?)',(aid,name,'pending_verification', 'https://www.linkincubator.com/faq' if i<2 else ''))
   c.execute('INSERT OR IGNORE INTO coverage VALUES(?,?,?,?,?,?,?)',(aid,'2024-11-03T00:00:00+08:00','2026-11-03T00:00:00+08:00',None,'unknown','AUTHORIZED_CHANNEL_REQUIRED',None))
  c.execute('INSERT INTO logs VALUES(?,?,?,?)',(now(),'initialize','blocked','No approved provider configured; no platform notes fetched'))
def intake(p):
 if p.get('rights')!='authorized_local_storage': raise ValueError('rights must explicitly authorize local storage')
 if not p.get('note_id') or not p.get('original_url') or not p.get('source'): raise ValueError('note_id, original_url and source required')
 body=p.get('body',''); assets=p.get('images',[])
 p['body_status']='obtained' if body else 'missing'
 p['material_status']='declared_complete' if p.get('materials_complete') else 'unknown_or_partial'
 p['collected_at']=now()
 # Only user/provider-declared evidence spans. Never infer financing from titles.
 claims=p.pop('claims',[])
 for claim in claims:
  loc=claim.get('locator','body'); text=body
  if loc.startswith('image:'):
   idx=int(loc.split(':')[1]);text=assets[idx].get('ocr_text','')
  if not claim.get('quote') or claim['quote'] not in text: raise ValueError('Evidence quote does not match '+loc)
  if claim.get('kind') not in ['company_candidate','funding_claim','investor_opinion','industry_claim','company_update']: raise ValueError('Unsupported claim kind')
 digest=hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False,default=str).replace(p['collected_at'],'').encode()).hexdigest()
 with connect() as c:
  old=c.execute('SELECT hash FROM notes WHERE id=?',(p['note_id'],)).fetchone()
  if old:
   if old['hash']==digest:return {'status':'duplicate','note_id':p['note_id']}
   raise ValueError('Existing note differs; preserve original and submit a separately identified revision')
  c.execute('INSERT INTO notes VALUES(?,?,?,?,?)',(p['note_id'],p.get('author_id'),digest,json.dumps(p,ensure_ascii=False),now()))
  for claim in claims:
   key=hashlib.sha256((p['note_id']+json.dumps(claim,sort_keys=True,ensure_ascii=False)).encode()).hexdigest()
   c.execute('INSERT OR IGNORE INTO claims VALUES(?,?,?,?,?,?,?,?)',(key,p['note_id'],claim['kind'],claim.get('subject',''),claim['quote'],claim.get('locator','body'),'unverified',json.dumps(claim,ensure_ascii=False)))
  c.execute('INSERT INTO logs VALUES(?,?,?,?)',(now(),'intake','stored',p['note_id']))
 return {'status':'stored','note_id':p['note_id'],'claims':len(claims)}
def snapshot():
 with connect() as c:
  result={t:[dict(r) for r in c.execute('SELECT * FROM '+t)] for t in ['accounts','coverage','notes','claims','logs']}
 return result
def worker():
 while True:
  with connect() as c:
   paused=c.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
   if not paused or paused[0]!='true':
    c.execute('UPDATE coverage SET last_check=?,reason=?',(now(),'AUTHORIZED_CHANNEL_REQUIRED; scheduler checked configuration, not source content'))
    c.execute('INSERT INTO logs VALUES(?,?,?,?)',(now(),'monitor_configuration','blocked','No authorized adapter; no network request made'))
  time.sleep(60)
class Handler(BaseHTTPRequestHandler):
 def reply(self,code,obj,ctype='application/json; charset=utf-8'):
  raw=(json.dumps(obj,ensure_ascii=False) if ctype.startswith('application/json') else obj).encode();self.send_response(code);self.send_header('Content-Type',ctype);self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  if self.path=='/api/export':return self.reply(200,snapshot())
  if self.path=='/api/health':return self.reply(200,{'status':'blocked','reason':'AUTHORIZED_CHANNEL_REQUIRED'})
  if self.path=='/api/docs':return self.reply(200,{'GET':['/api/export','/api/health'],'POST':{'/api/import':'authorized local note JSON; see README','/api/pause':{},'/api/resume':{}},'schema_version':'xhs-intelligence/0.1','facts':'All imported claims remain unverified'})
  self.reply(200,(ROOT/'index.html').read_text(encoding='utf-8'),'text/html; charset=utf-8')
 def do_POST(self):
  if self.headers.get('Origin') and self.headers['Origin'] not in ['http://127.0.0.1:18776','http://localhost:18776']:return self.reply(403,{'error':'origin denied'})
  try:
   n=int(self.headers.get('Content-Length',0))
   if n>5000000:raise ValueError('Request too large')
   p=json.loads(self.rfile.read(n) or b'{}')
   if self.path=='/api/import':return self.reply(200,intake(p))
   if self.path in ['/api/pause','/api/resume']:
    with connect() as c:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('paused','true' if self.path.endswith('pause') else 'false'))
    return self.reply(200,{'status':'saved'})
   self.reply(404,{'error':'unknown endpoint'})
  except (ValueError,KeyError,IndexError,TypeError) as e:self.reply(400,{'error':str(e)})
if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--export',action='store_true');a=parser.parse_args();seed()
 if a.export:
  (ROOT/'runtime'/'coverage-report.json').write_text(json.dumps(snapshot(),ensure_ascii=False,indent=2),encoding='utf-8')
 else:
  threading.Thread(target=worker,daemon=True).start();ThreadingHTTPServer(('127.0.0.1',18776),Handler).serve_forever()
