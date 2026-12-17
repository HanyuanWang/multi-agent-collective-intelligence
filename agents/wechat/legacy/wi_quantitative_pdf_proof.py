"""Complete PDF evidence derived locally from actual retained public response bytes.

No HTTP, quota use, old parser changes or success rewrite of failed native receipts.
"""
from __future__ import annotations
import copy,json
from pathlib import Path
from datetime import datetime,timezone
from collections import OrderedDict
from threading import RLock
import pymupdf
import wi_db as db
import wi_quantitative_transport as native
VERSION='quantitative-public-pdf-parser-1.0'
METHOD='runtime_http_pdf'
MODE='DERIVED_PUBLIC_PDF'
MAX_PAGES=800  # Complete bounded parsing only; native transport and historical envelopes unchanged.
_PERMISSION_META={'ordinary_open_without_password','copy_permission_allowed','permissions_bits','encryption_reference_present','authentication_or_decryption_called'}
_CACHE=OrderedDict();_LOCK=RLock()

def parse_pdf(body,url,title=''):
    key=(native.sha(body),url,title,VERSION,pymupdf.VersionBind)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key);return copy.deepcopy(_CACHE[key])
    if not body.startswith(b'%PDF-'):raise ValueError('Actual body is not a PDF')
    doc=pymupdf.open(stream=body,filetype='pdf')
    try:
        if doc.needs_pass:raise ValueError('Password-protected PDF cannot be read without authorization')
        permissions=int(doc.permissions)
        if not (permissions & pymupdf.PDF_PERM_COPY):raise ValueError('PDF permissions prohibit text copying/extraction')
        encryption_reference=doc.xref_get_key(-1,'Encrypt')[0]!='null'
        if not 1<=len(doc)<=MAX_PAGES:raise ValueError('PDF exceeds full-document page limit; never truncate')
        pages=[];chunks=[];offset=0
        for i,page in enumerate(doc):
            original=page.get_text('text',sort=False)
            replaced=[n for n,ch in enumerate(original) if 0xD800<=ord(ch)<=0xDFFF]
            text=''.join('\ufffd' if 0xD800<=ord(ch)<=0xDFFF else ch for ch in original)
            text.encode('utf-8','strict')
            heading='[PDF PAGE '+str(i+1)+']\n';start=offset+len(heading)
            chunks.append(heading+text+'\n');pages.append({'pdf_page':i+1,'width_points':page.rect.width,'height_points':page.rect.height,'text':text,'text_sha256':native.sha(text),'global_text_start':start,'global_text_end':start+len(text),'surrogate_replacement_offsets':replaced,'unicode_replacement_glyphs':text.count('\ufffd')});offset=start+len(text)+1
        result={'url':url,'title':title or str(doc.metadata.get('title') or ''),'parser_version':VERSION,'engine':'PyMuPDF','engine_version':pymupdf.VersionBind,'page_count':len(pages),'all_pages_included':True,'ocr_performed':False,'ordinary_open_without_password':True,'copy_permission_allowed':True,'permissions_bits':permissions,'encryption_reference_present':encryption_reference,'authentication_or_decryption_called':False,'body_sha256':native.sha(body),'text':''.join(chunks),'pages':pages,'unicode_policy':'Full UTF8 page text; only invalid surrogate scalar values replaced by U+FFFD with exact offset log; original PDF bytes preserved'}
    finally:doc.close()
    with _LOCK:
        _CACHE[key]=copy.deepcopy(result)
        while len(_CACHE)>4:_CACHE.popitem(last=False)
    return result

def _time(value):
    result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('PDF provenance times must be timezone-aware')
    return result

def _parent(receipt_id,conn):
    row=conn.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
    if not row or row['state'] not in ('READ','READ_FAILED') or row['http_status']!=200 or row['capture_method']!=native.CAPTURE_METHOD or row['parser_version']!=native.PARSER_VERSION:raise ValueError('PDF parent needs actual native HTTP200 READ or parse-failed receipt')
    task=conn.execute('SELECT * FROM qv_source_tasks WHERE task_id=%s',(row['task_id'],)).fetchone()
    if not task or task['run_id']!=row['run_id'] or task['url']!=row['requested_url'] or not row['final_url']:raise ValueError('PDF parent task URL/run binding mismatch')
    if 'pdf' not in str(row['response_type']).lower():raise ValueError('PDF response content type is not application/pdf')
    source=None
    if row['state']=='READ':
        source=native.source_for_packet(receipt_id)
        native.validate_native_source(source,{'quote':source['text']},conn)
        path=Path(row.get('body_path') or '').resolve()
    else:path=native._inside(row.get('body_path') or '')
    if not path.is_file():raise ValueError('PDF parent actual body bytes are missing')
    body=path.read_bytes()
    if native.sha(body)!=row['body_sha256'] or not body.startswith(b'%PDF-'):raise ValueError('PDF parent actual byte SHA/magic mismatch')
    if row['state']=='READ':
        parent={'state':'READ','capture_mode':row['capture_mode'],'body_path':str(path),'body_sha256':row['body_sha256'],'envelope_path':row['envelope_path'],'envelope_sha256':row['envelope_sha256'],'fetched_at':source['fetched_at'],'final_url':row['final_url'],'requested_url':row['requested_url'],'http_status':200,'response_type':row['response_type'],'request_sent':row['request_sent'],'original_parser_version':row['parser_version'],'diagnostic_path':None,'diagnostic_sha256':None}
        return row,parent,body
    # A failed-parse parent is admissible only when the app retained the actual
    # new public response and its diagnostic at the original receipt location.
    if row['capture_mode']!='NEW_HTTP' or row['channel_id']!='verification_reads' or row['request_sent'] is not True or row['admission'].get('channel_id')!='verification_reads' or not row['completed_at']:raise ValueError('Failed PDF parent lacks actual admitted NEW_HTTP response')
    expected=native.RAW_ROOT/row['run_id']/receipt_id/'response.body'
    if path!=expected.resolve():raise ValueError('Failed PDF body is outside original receipt location')
    diagpath=path.with_name('actual-response-diagnostics.json');diagnostic=json.loads(diagpath.read_text('utf-8'))
    checks={'actual_response_received':True,'receipt_id':receipt_id,'request_sent':True,'requested_url':row['requested_url'],'final_url':row['final_url'],'http_status':200,'response_type':row['response_type'],'body_path':str(path),'body_sha256':row['body_sha256'],'body_bytes':len(body),'parsed_successfully':False,'fact_verified':False}
    if any(diagnostic.get(k)!=v for k,v in checks.items()):raise ValueError('Actual failed-PDF diagnostic/DB binding mismatch')
    observed=_time(diagnostic.get('recorded_at'))
    if not row['started_at']<=observed<=row['completed_at']:raise ValueError('Failed PDF diagnostic time outside actual request interval')
    headers=diagnostic.get('response_headers')
    if not isinstance(headers,dict) or headers.get('content-type','')!=row['response_type']:raise ValueError('Failed PDF actual content-type diagnostic mismatch')
    length=headers.get('content-length')
    if length is not None and (not str(length).isdigit() or int(length)!=len(body)):raise ValueError('Failed PDF declared byte length mismatch')
    parent={'state':'READ_FAILED','capture_mode':'NEW_HTTP','body_path':str(path),'body_sha256':row['body_sha256'],'envelope_path':None,'envelope_sha256':None,'fetched_at':str(row['started_at']),'final_url':row['final_url'],'requested_url':row['requested_url'],'http_status':200,'response_type':row['response_type'],'request_sent':True,'original_parser_version':row['parser_version'],'diagnostic_path':str(diagpath),'diagnostic_sha256':native.sha(diagpath.read_bytes()),'native_error_type':row['error_type'],'original_completed_at':str(row['completed_at'])}
    return row,parent,body

def create_pdf_proof(parent_receipt_id,conn=None):
    if conn is None:
        with db.connection() as c:return create_pdf_proof(parent_receipt_id,c)
    row,parent,body=_parent(parent_receipt_id,conn);doc=parse_pdf(body,parent['final_url'])
    pid=native.sha(native.json_text([db.SCHEMA,VERSION,parent_receipt_id,parent['body_sha256']]))[:32]
    old=conn.execute('SELECT * FROM qv_pdf_proofs WHERE proof_id=%s',(pid,)).fetchone()
    if old:
        validate_pdf_document(source_for_packet(pid,conn=conn),conn)
        return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'network_requests':0,'fact_verified':False,'idempotent_replay':True}
    created=datetime.now(timezone.utc).isoformat();envelope={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':pid,'parent_receipt_id':parent_receipt_id,'parent':parent,'capture_mode':MODE,'request_sent':False,'network_requests':0,'derived_at':created,'document':doc}
    out=native.RAW_ROOT/row['run_id']/'pdf-pages'/pid/'pdf-envelope.json';raw=native.json_text(envelope).encode('utf-8');native._write_new(out,raw)
    conn.execute("""INSERT INTO qv_pdf_proofs(proof_id,parent_receipt_id,parser_version,capture_mode,source_url,parent_state,parent_capture_mode,parent_observed_at,parent_body_sha256,parent_provenance_sha256,page_count,full_text_sha256,envelope_path,envelope_sha256,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(pid,parent_receipt_id,VERSION,MODE,parent['final_url'],parent['state'],parent['capture_mode'],parent['fetched_at'],parent['body_sha256'],native.sha(native.json_text(parent)),doc['page_count'],native.sha(doc['text']),str(out.resolve()),native.sha(raw),created))
    return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'parent_native_state_preserved':parent['state'],'page_count':doc['page_count'],'all_pages_included':True,'network_requests':0,'fact_verified':False,'idempotent_replay':False}

def source_for_packet(proof_id,source_type='UNCLASSIFIED',publisher='',conn=None):
    if conn is None:
        with db.connection() as c:return source_for_packet(proof_id,source_type,publisher,c)
    row=conn.execute('SELECT * FROM qv_pdf_proofs WHERE proof_id=%s',(proof_id,)).fetchone()
    if not row:raise ValueError('No durable derived PDF proof')
    path=native._inside(row['envelope_path']);envelope=json.loads(path.read_text('utf-8'))
    return {'url':row['source_url'],'title':envelope['document']['title'],'publisher':publisher,'source_type':source_type,'method':METHOD,'capture_mode':MODE,'pdf_proof_id':proof_id,'parent_receipt_id':row['parent_receipt_id'],'parent_native_state':row['parent_state'],'fetched_at':str(row['parent_observed_at']),'access_status':'READ','http_status':200,'request_sent':False,'network_requests':0,'raw_path':str(path),'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text']}

def _proof(source,conn):
    pid=source.get('pdf_proof_id')
    if pid:row=conn.execute('SELECT * FROM qv_pdf_proofs WHERE proof_id=%s',(pid,)).fetchone()
    else:
        rows=conn.execute('SELECT * FROM qv_pdf_proofs WHERE envelope_path=%s AND envelope_sha256=%s AND source_url=%s LIMIT 2',(str(Path(source.get('raw_path','')).resolve()),source.get('raw_sha256'),native.canonical(source.get('url','')))).fetchall();row=rows[0] if len(rows)==1 else None
    if not row:raise ValueError('PDF source requires durable app-owned derived proof')
    return row

def _validated_document(source,conn):
    row=_proof(source,conn)
    if row['parser_version']!=VERSION or row['capture_mode']!=MODE or source.get('method')!=METHOD or source.get('capture_mode',MODE)!=MODE:raise ValueError('Derived PDF parser/method/mode mismatch')
    if source.get('parent_receipt_id',row['parent_receipt_id'])!=row['parent_receipt_id'] or source.get('parent_native_state',row['parent_state'])!=row['parent_state']:raise ValueError('Derived PDF parent receipt/state mismatch')
    if native.canonical(source.get('url',''))!=row['source_url']:raise ValueError('Derived PDF URL mismatch')
    if source.get('access_status')!='READ' or source.get('http_status')!=200 or source.get('request_sent',False) is not False or source.get('network_requests',0)!=0:raise ValueError('Derived PDF cannot claim a new request or false status')
    if _time(source.get('fetched_at'))!=row['parent_observed_at']:raise ValueError('Derived PDF must preserve actual parent capture date')
    path=native._inside(source.get('raw_path',''))
    if str(path)!=row['envelope_path'] or native.sha(path.read_bytes())!=row['envelope_sha256'] or source.get('raw_sha256')!=row['envelope_sha256']:raise ValueError('Derived PDF envelope path/SHA mismatch')
    envelope=json.loads(path.read_text('utf-8'));original,parent,body=_parent(row['parent_receipt_id'],conn)
    checks={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'parent':parent,'capture_mode':MODE,'request_sent':False,'network_requests':0}
    if any(envelope.get(k)!=v for k,v in checks.items()):raise ValueError('Derived PDF envelope parent provenance mismatch')
    if row['parent_body_sha256']!=parent['body_sha256'] or row['parent_provenance_sha256']!=native.sha(native.json_text(parent)) or row['parent_state']!=parent['state'] or row['parent_capture_mode']!=parent['capture_mode'] or row['parent_observed_at']!=_time(parent['fetched_at']):raise ValueError('Derived PDF DB parent provenance mismatch')
    doc=parse_pdf(body,parent['final_url'])
    stored=envelope.get('document')
    # The first legitimate v1 envelope predates additive permission audit fields.
    # Recheck current actual PDF permissions before accepting that original shape;
    # no page/text/hash is ignored and no old proof bytes are rewritten.
    comparable=doc
    if isinstance(stored,dict) and not (_PERMISSION_META & set(stored)):
        comparable={k:v for k,v in doc.items() if k not in _PERMISSION_META}
    if comparable!=stored or native.sha(doc['text'])!=row['full_text_sha256'] or doc['page_count']!=row['page_count'] or doc['all_pages_included'] is not True:raise ValueError('Derived PDF differs from recomputed full original pages')
    if source.get('text')!=doc['text']:raise ValueError('Derived PDF source text substitution')
    return row,parent,doc

def validate_pdf_document(source,conn=None):
    if conn is None:
        with db.connection() as c:return validate_pdf_document(source,c)
    row,parent,doc=_validated_document(source,conn)
    return {'pdf_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'parent_native_state_preserved':parent['state'],'page_count':doc['page_count'],'all_pages_included':True,'document_binding_validated':True,'quote_location_validated':False,'network_requests':0,'fact_verified':False}

def validate_pdf_source(source,evidence,conn=None):
    if conn is None:
        with db.connection() as c:return validate_pdf_source(source,evidence,c)
    row,parent,doc=_validated_document(source,conn);loc=evidence.get('location') or evidence.get('evidence_location')
    if not isinstance(loc,dict):raise ValueError('PDF quote requires explicit page and character location')
    number=loc.get('pdf_page');start=loc.get('character_start');end=loc.get('character_end')
    if type(number) is not int or not 1<=number<=doc['page_count']:raise ValueError('PDF page location invalid')
    page=doc['pages'][number-1]
    if type(start) is not int or type(end) is not int or not 0<=start<end<=len(page['text']):raise ValueError('PDF character location invalid')
    quote=evidence.get('quote')
    if not quote or quote!=page['text'][start:end]:raise ValueError('PDF quote differs from original page/offset')
    if loc.get('page_text_sha256')!=page['text_sha256']:raise ValueError('PDF page text SHA/location mismatch')
    return {'pdf_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'parent_native_state_preserved':parent['state'],'page_count':doc['page_count'],'all_pages_included':True,'pdf_page':number,'network_requests':0,'fact_verified':False,'independently_verified':False}

def pdf_evidence(source,pdf_page,quote=None,*,relation='CONTEXT',reason,conn=None):
    if conn is None:
        with db.connection() as c:return pdf_evidence(source,pdf_page,quote,relation=relation,reason=reason,conn=c)
    row=_proof(source,conn);envelope=json.loads(native._inside(row['envelope_path']).read_text('utf-8'));page=envelope['document']['pages'][pdf_page-1]
    quote=page['text'] if quote is None else quote
    if not quote or quote not in page['text']:raise ValueError('Requested PDF evidence not present on actual page')
    start=page['text'].index(quote)
    return {'source':source,'quote':quote,'relation':relation,'reason':reason,'location':{'pdf_page':pdf_page,'character_start':start,'character_end':start+len(quote),'page_text_sha256':page['text_sha256']}}
