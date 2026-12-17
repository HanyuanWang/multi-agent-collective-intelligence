"""Publication proofs use exposed DOM/HTML metadata, never note-id timestamps."""
import datetime,json,re,uuid
from text_analysis import date_from_display
from psycopg.types.json import Jsonb
DATE_PROOF_JS=r'''(()=>{const e=document.querySelector('.note-content .date');const rows=[];if(e){rows.push({locator:'.note-content .date:text',value:e.innerText,label:e.innerText.includes('编辑')?'modified':'published_display'});for(const a of ['title','datetime','aria-label'])if(e.getAttribute(a))rows.push({locator:'.note-content .date@'+a,value:e.getAttribute(a),label:e.innerText.includes('编辑')?'modified':'published'})}for(const q of ['meta[property="article:published_time"]','meta[itemprop="datePublished"]','time[itemprop="datePublished"]']){const n=document.querySelector(q);if(n)rows.push({locator:q,value:n.content||n.dateTime||n.innerText,label:'published'})}for(const n of document.querySelectorAll('script[type="application/ld+json"]')){try{const obj=JSON.parse(n.textContent);const scan=(o)=>{if(!o||typeof o!=='object')return;if(o.datePublished)rows.push({locator:'public_jsonld:datePublished',value:String(o.datePublished),label:'published'});if(o['@graph'])o['@graph'].forEach(scan)};if(Array.isArray(obj))obj.forEach(scan);else scan(obj)}catch{}}return rows})()'''
def parse_value(raw):
 if not isinstance(raw,str):return None,None
 try:
  if re.match(r'^20\d{2}-\d{2}-\d{2}T',raw):
   d=datetime.datetime.fromisoformat(raw.replace('Z','+00:00'))
   if d.tzinfo:return d.isoformat(),'timestamp'
 except ValueError:pass
 d=date_from_display(raw)
 return (d,'day') if d else (None,None)

def select_supported_date(proofs):
 # XHS emits a JSON-LD datePublished that can be the current render time.
 # A standalone machine-readable date is not sufficient provenance.
 supported=[]
 for evidence in proofs:
  if evidence.get('label') not in ['published','published_display']:continue
  if evidence.get('locator')=='public_jsonld:datePublished':continue
  parsed,precision=parse_value(evidence.get('value'))
  if parsed:supported.append((parsed,precision))
 if not supported:return None
 return next((d for d,p in supported if p=='timestamp'),supported[0][0])

def apply_date_proofs(c,p,proofs):
 selected=select_supported_date(proofs)
 for evidence in proofs:
  raw=evidence.get('value');locator=evidence.get('locator');label=evidence.get('label')
  if not isinstance(raw,str) or not raw or not isinstance(locator,str):continue
  parsed,precision=parse_value(raw)
  precision=precision or 'year_unknown'
  if label=='modified':precision='modified_only';parsed=None
  if locator=='public_jsonld:datePublished':precision='uncorroborated_metadata';parsed=None
  c.execute('INSERT INTO publication_evidence(id,note_id,raw_value,locator,published_at,precision,source_url) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(uuid.uuid4(),p['note_id'],raw,locator,parsed,precision,p['original_url']))
 if selected:
  c.execute('UPDATE raw_notes SET published_at=%s WHERE note_id=%s',(selected,p['note_id']))
  scope='in_scope' if selected[:10]>='2025-01-01' else 'outside_scope'
  c.execute('INSERT INTO note_scope(note_id,status,reason) VALUES(%s,%s,%s) ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason',(p['note_id'],scope,'公开时间证据；按发布时间而非采集时间归属'))
 else:
  # Earlier rules treated edited dates as published dates. Preserve the old value as evidence, correct its meaning.
  if any(e.get('label')=='modified' or e.get('locator')=='public_jsonld:datePublished' for e in proofs):
   c.execute('UPDATE raw_notes SET published_at=NULL WHERE note_id=%s',(p['note_id'],))
  c.execute("INSERT INTO note_scope(note_id,status,reason) VALUES(%s,'date_unknown','可见日期年份未知、仅编辑日期或无佐证的动态元数据') ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason",(p['note_id'],))
 return selected

def capture(page):
 proofs=page.evaluate(DATE_PROOF_JS) or []
 # Normal hover may reveal a date tooltip; this does not access private page state.
 box=page.evaluate("(()=>{const e=document.querySelector('.note-content .date');if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
 if box:
  page.call('Input.dispatchMouseEvent',{'type':'mouseMoved',**box})
  import time;time.sleep(1)
  tooltip=page.evaluate("[...document.querySelectorAll('[role=tooltip],.reds-tooltip,.tooltip-content')].filter(e=>e.getClientRects().length).map(e=>e.innerText).filter(Boolean)") or []
  for value in tooltip:
   if parse_value(value)[0]:proofs.append({'locator':'date_hover_tooltip','value':value,'label':'modified' if any(p.get('label')=='modified' for p in proofs) else 'published'})
 return proofs
