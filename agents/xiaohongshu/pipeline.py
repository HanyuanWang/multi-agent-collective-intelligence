"""Documented Qovia adapter and local evidence pipeline. Never scrapes login state."""
import os,json,re,hashlib,urllib.request,urllib.error,datetime,argparse
from pathlib import Path
import agent
ROOT=Path(__file__).resolve().parent
class Blocked(RuntimeError):pass
def archive(kind,raw):
 data=raw if isinstance(raw,bytes) else json.dumps(raw,ensure_ascii=False,sort_keys=True).encode()
 h=hashlib.sha256(data).hexdigest();p=ROOT/'runtime'/'evidence'/kind/(h+'.bin');p.parent.mkdir(parents=True,exist_ok=True)
 if not p.exists():p.write_bytes(data)
 return {'path':str(p.relative_to(ROOT)),'sha256':h}
def qovia(note_id):
 if not re.fullmatch('[0-9a-f]{24}',note_id):raise ValueError('24-hex note_id required')
 key=os.getenv('QOVIA_KEY')
 if not key:raise Blocked('QOVIA_KEY_REQUIRED; scope raw:xiaohongshu; documented cost USD 0.005/success')
 if os.getenv('XHS_STORAGE_AUTHORIZED')!='yes':raise Blocked('STORAGE_AUTHORIZATION_REQUIRED: confirm provider/source permits this use, body and media retention')
 req=urllib.request.Request('https://api.qovia.ai/v1/raw/xiaohongshu/note?note_id='+note_id,headers={'Authorization':'Bearer '+key})
 try:
  with urllib.request.urlopen(req,timeout=45) as r:raw=r.read(5000000)
 except urllib.error.HTTPError as e:
  ref=archive('errors',e.read(100000));raise Blocked('PROVIDER_HTTP_'+str(e.code)+' '+json.dumps(ref))
 ref=archive('provider',raw);envelope=json.loads(raw);d=envelope.get('data')
 if not d:raise Blocked('EMPTY_RESULT '+json.dumps(ref))
 e=d.get('extra',{});a=d.get('author',{})
 p={'note_id':note_id,'original_url':e.get('url'),'source':'qovia','rights':'authorized_local_storage','body':d.get('text',''),'title':e.get('title'),'author_id':a.get('user_id'),'author_nickname':a.get('nickname'),'published_at':e.get('published_at'),'topics':e.get('topics',[]),'metrics':d.get('metrics',{}),'content_type':e.get('note_type'),'video_url':e.get('video_url'),'images':[{'url':u,'fetch_status':'pending'} for u in e.get('images',[])],'provider_evidence':ref,'provider_request_id':envelope.get('request_id'),'billing':envelope.get('meta'),'materials_complete':False}
 if not p['original_url']:raise Blocked('PROVIDER_ORIGINAL_URL_MISSING; raw response preserved')
 return p
def fetch_image(url):
 policy_path=ROOT/'collection-policy.json'
 if policy_path.exists() and not json.loads(policy_path.read_text(encoding='utf-8-sig')).get('download_images',False):raise Blocked('IMAGE_COLLECTION_DISABLED_TEXT_ONLY')
 # Restrict automatic media reads to supplier-returned public XHS CDN, no redirects.
 from urllib.parse import urlsplit
 host=urlsplit(url).hostname or ''
 if urlsplit(url).scheme!='https' or not host.endswith('.xhscdn.com'):raise Blocked('MEDIA_HOST_NOT_ALLOWED')
 class NoRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self,*a,**k):raise Blocked('MEDIA_REDIRECT_REQUIRES_REVIEW')
 with urllib.request.build_opener(NoRedirect).open(url,timeout=20) as r:
  if not r.headers.get('Content-Type','').startswith('image/'):raise Blocked('NOT_IMAGE')
  raw=r.read(15000001)
 if len(raw)>15000000:raise Blocked('IMAGE_TOO_LARGE')
 return archive('images',raw)
def ocr_image(path):
 # Optional local OCR. No external image/model API and no hidden model downloads.
 try:from rapidocr_onnxruntime import RapidOCR
 except ImportError:raise Blocked('LOCAL_OCR_DEPENDENCY_REQUIRED: rapidocr_onnxruntime')
 result,_=RapidOCR()(str(path));return [{'box':r[0],'text':r[1],'confidence':float(r[2])} for r in result or []]
def extract(p):
 out=[]
 texts=[('body',p.get('body',''))]+[('image:'+str(i),im.get('ocr_text','')) for i,im in enumerate(p.get('images',[]))]
 for loc,text in texts:
  for match in re.finditer(r'[^。！？\n]+[。！？]?',text):
   quote=match.group();kind=None;status=None
   if re.search('未完成|尚未完成|没有完成|否认',quote) and '融资' in quote:kind='funding_claim';status='negated_or_disputed'
   elif re.search('正在融资|寻求融资|计划融资|拟融资',quote):kind='funding_claim';status='fundraising'
   elif re.search('传闻|据传|网传',quote) and '融资' in quote:kind='funding_claim';status='rumor'
   elif re.search('完成.{0,15}融资|获得.{0,15}融资|宣布.{0,15}融资',quote):kind='funding_claim';status='completion_claim'
   elif re.search('看好|我认为|我们认为|关注.{0,12}赛道',quote):kind='investor_opinion';status='opinion'
   if kind:
    money=re.search(r'(?:人民币|美元|美金|RMB|USD)?[数近超约]?\d+(?:\.\d+)?[亿千万百]+(?:元|美元|美金)?',quote)
    company=re.search(r'([\u4e00-\u9fffA-Za-z0-9·]{2,24})是一家',quote)
    # Unnamed narrative subjects before 完成 are not company names.
    # Explicit entity names are resolved by the evidence-gated model stage.
    if company and company.group(1) in ['最近刚','最近','刚刚','现已','目前已','已经','近日已']:company=None
    from entity_gate import name_gate
    if company and name_gate(company.group(1)):company=None
    out.append({'kind':kind,'subject':company.group(1) if company else '', 'quote':quote,'locator':loc,'assertion_status':status,'amount_text':money.group() if money else None,'method':'conservative_rules_v1','review_required':True})
 return out
def run(note_id):
 p=qovia(note_id)
 policy=json.loads((ROOT/'collection-policy.json').read_text(encoding='utf-8-sig'))
 if policy.get('mode')=='text_only' or policy.get('media_policy')=='text_only':
  p['images']=[];p['media_policy']='text_only'
 for im in p['images']:
  try:
   im['evidence']=fetch_image(im['url']);im['fetch_status']='obtained'
   blocks=ocr_image(ROOT/im['evidence']['path']);im['ocr_blocks']=blocks;im['ocr_text']='\n'.join(b['text'] for b in blocks);im['ocr_status']='obtained'
  except Exception as e:im['processing_error']=str(e);im.setdefault('ocr_status','blocked')
 p['claims']=extract(p)
 result=agent.intake(p);archive('runs',{'result':result,'time':agent.now(),'images':p['images']});return result
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('note_id');args=a.parse_args()
 try:print(json.dumps(run(args.note_id),ensure_ascii=False))
 except Exception as e:
  with agent.connect() as c:c.execute('INSERT INTO logs VALUES(?,?,?,?)',(agent.now(),'detail_pipeline','blocked',str(e)))
  print(json.dumps({'status':'blocked','reason':str(e)},ensure_ascii=False));raise SystemExit(2)
