"""Deterministic HTML-table evidence derived from already captured public bytes.

Never sends HTTP, consumes quota, changes native parsers/receipts, or verifies facts.
"""
from __future__ import annotations
import json,re
from pathlib import Path
from datetime import datetime,timezone
from bs4 import BeautifulSoup
import wi_db as db
import wi_quantitative_transport as native
VERSION='quantitative-html-table-parser-1.0'
METHOD='runtime_http_table'
MODE='DERIVED_HTML_TABLES'
ROOT=Path(__file__).resolve().parent

def _text(node):
    # Script/template values are not rendered table-cell observations.
    copy=BeautifulSoup(str(node),'html.parser')
    for part in copy.find_all(['script','style','template','noscript']):part.decompose()
    return re.sub(r'\s+',' ',copy.get_text(' ',strip=True)).strip()

def _span(cell,key):
    value=str(cell.get(key,'1'))
    if not re.fullmatch(r'[1-9][0-9]{0,3}',value) or int(value)>1000:raise ValueError('Unsupported or excessive table span')
    return int(value)

def parse_tables(body,url,title=''):
    """Keep all actual cells and spans, with deterministic coordinates and offsets."""
    soup=BeautifulSoup(body,'html.parser');tables=[];lines=[];offset=0;total_cells=0
    def line(value):
        nonlocal offset
        start=offset;lines.append(value);offset+=len(value)+1
        return start,start+len(value)
    for ti,table in enumerate(soup.find_all('table')):
        if ti>=2000:raise ValueError('Too many tables in public body')
        caption=table.find('caption',recursive=False);caption=_text(caption) if caption else ''
        line('TABLE '+str(ti)+(' | '+caption if caption else ''))
        rows=[];grid={};direct_rows=[r for r in table.find_all('tr') if r.find_parent('table') is table]
        for ri,tr in enumerate(direct_rows):
            cells=[];ci=0
            for cell in tr.find_all(['th','td'],recursive=False):
                total_cells+=1
                if total_cells>100000:raise ValueError('Too many actual table cells')
                while (ri,ci) in grid:ci+=1
                rs=_span(cell,'rowspan');cs=_span(cell,'colspan')
                if ri+rs>10000 or ci+cs>2000 or rs*cs>500000 or len(grid)+rs*cs>500000:raise ValueError('Excessive table dimensions')
                cid=f't{ti}r{ri}c{ci}'
                for rr in range(ri,ri+rs):
                    for cc in range(ci,ci+cs):
                        if (rr,cc) in grid:raise ValueError('Overlapping HTML table spans')
                        grid[(rr,cc)]=cid
                text=_text(cell)
                cells.append({'cell_id':cid,'row_index':ri,'column_index':ci,'rowspan':rs,'colspan':cs,'is_header':cell.name=='th','scope':str(cell.get('scope','')),'headers':list(cell.get('headers',[])),'text':text,'parsed_html_sha256':native.sha(str(cell))})
                ci+=cs
            rowtext='ROW '+str(ri)+' | '+' | '.join(f"C{x['column_index']} [{'TH' if x['is_header'] else 'TD'} span={x['rowspan']}x{x['colspan']}] {x['text']}" for x in cells)
            start,end=line(rowtext);cursor=start
            for cell in cells:
                marker=f"C{cell['column_index']} [{'TH' if cell['is_header'] else 'TD'} span={cell['rowspan']}x{cell['colspan']}] "
                pos=rowtext.index(marker,cursor-start)+len(marker);cell['text_start']=start+pos;cell['text_end']=start+pos+len(cell['text']);cursor=cell['text_end']
            rows.append({'row_index':ri,'section':tr.parent.name,'text':rowtext,'text_start':start,'text_end':end,'cells':cells})
        width=max((c for r,c in grid),default=-1)+1;height=max((r for r,c in grid),default=-1)+1
        if height*width>500000:raise ValueError('Excessive expanded table grid')
        expanded=[[grid.get((r,c)) for c in range(width)] for r in range(height)]
        tables.append({'table_index':ti,'caption':caption,'parsed_html_sha256':native.sha(str(table)),'row_count':len(rows),'grid_height':height,'column_count':width,'rows':rows,'grid':expanded})
    if not tables or not total_cells:raise ValueError('Captured public HTML contains no nonempty actual table cells')
    return {'url':url,'title':title,'text':'\n'.join(lines)+'\n','tables':tables,'parser_version':VERSION,'body_sha256':native.sha(body)}

def _parent(receipt_id,conn):
    row=conn.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,)).fetchone()
    if not row or row['state']!='READ':raise ValueError('Table parent requires a completed native READ receipt')
    if 'html' not in str(row['response_type']).lower():raise ValueError('Table proof requires a captured HTML response')
    path=native._inside(row['envelope_path']);envelope=json.loads(path.read_text('utf-8'))
    source={'url':row['final_url'],'title':envelope['document'].get('title',''),'publisher':'','source_type':'UNCLASSIFIED','method':'runtime_http' if row['capture_mode']=='NEW_HTTP' else 'runtime_http_archive','capture_mode':row['capture_mode'],'receipt_id':row['receipt_id'],'fetched_at':str(row['started_at'] if row['capture_mode']=='NEW_HTTP' else row['original_observed_at']),'access_status':'READ','http_status':200,'raw_path':row['envelope_path'],'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text']}
    native.validate_native_source(source,{'quote':source['text']},conn)
    body=Path(row['body_path']).read_bytes()
    if native.sha(body)!=row['body_sha256']:raise ValueError('Parent actual body SHA mismatch')
    return row,source,body

def _document(parent,source,body):
    return parse_tables(body,parent['final_url'],source.get('title',''))

def create_table_proof(parent_receipt_id,conn=None):
    if conn is None:
        with db.connection() as c:return create_table_proof(parent_receipt_id,c)
    parent,source,body=_parent(parent_receipt_id,conn)
    doc=_document(parent,source,body)
    pid=native.sha(native.json_text([db.SCHEMA,VERSION,parent_receipt_id,parent['body_sha256']]))[:32]
    old=conn.execute('SELECT * FROM qv_html_table_proofs WHERE proof_id=%s',(pid,)).fetchone()
    if old:
        packet_source=source_for_packet(pid,conn=conn)
        validate_table_document(packet_source,conn)
        return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'network_requests':0,'fact_verified':False,'idempotent_replay':True}
    created=datetime.now(timezone.utc).isoformat()
    envelope={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':pid,'parent_receipt_id':parent_receipt_id,'parent_envelope_sha256':parent['envelope_sha256'],'parent_body_sha256':parent['body_sha256'],'parent_capture_mode':parent['capture_mode'],'parent_fetched_at':source['fetched_at'],'parent_final_url':parent['final_url'],'parent_http_status':200,'capture_mode':MODE,'request_sent':False,'network_requests':0,'derived_at':created,'document':doc}
    out=native.RAW_ROOT/parent['run_id']/'html-tables'/pid/'table-envelope.json'
    raw=native.json_text(envelope).encode('utf-8');native._write_new(out,raw)
    conn.execute('''INSERT INTO qv_html_table_proofs(proof_id,parent_receipt_id,parser_version,capture_mode,source_url,parent_capture_mode,parent_observed_at,parent_body_sha256,parent_envelope_sha256,table_count,table_text_sha256,envelope_path,envelope_sha256,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(pid,parent_receipt_id,VERSION,MODE,parent['final_url'],parent['capture_mode'],source['fetched_at'],parent['body_sha256'],parent['envelope_sha256'],len(doc['tables']),native.sha(doc['text']),str(out.resolve()),native.sha(raw),created))
    return {'proof_id':pid,'parent_receipt_id':parent_receipt_id,'capture_mode':MODE,'tables':len(doc['tables']),'network_requests':0,'fact_verified':False,'idempotent_replay':False}

def source_for_packet(proof_id,source_type='UNCLASSIFIED',publisher='',conn=None):
    if conn is None:
        with db.connection() as c:return source_for_packet(proof_id,source_type,publisher,c)
    row=conn.execute('SELECT * FROM qv_html_table_proofs WHERE proof_id=%s',(proof_id,)).fetchone()
    if not row:raise ValueError('No durable derived table proof')
    path=native._inside(row['envelope_path']);envelope=json.loads(path.read_text('utf-8'))
    return {'url':row['source_url'],'title':envelope['document']['title'],'publisher':publisher,'source_type':source_type,'method':METHOD,'capture_mode':MODE,'table_proof_id':proof_id,'parent_receipt_id':row['parent_receipt_id'],'fetched_at':str(row['parent_observed_at']),'access_status':'READ','http_status':200,'request_sent':False,'network_requests':0,'raw_path':str(path),'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text']}

def _proof(source,conn):
    pid=source.get('table_proof_id')
    if pid:row=conn.execute('SELECT * FROM qv_html_table_proofs WHERE proof_id=%s',(pid,)).fetchone()
    else:
        rows=conn.execute('SELECT * FROM qv_html_table_proofs WHERE envelope_path=%s AND envelope_sha256=%s AND source_url=%s LIMIT 2',(str(Path(source.get('raw_path','')).resolve()),source.get('raw_sha256'),native.canonical(source.get('url','')))).fetchall();row=rows[0] if len(rows)==1 else None
    if not row:raise ValueError('Table evidence requires a durable app-owned derived proof')
    return row

def _location(doc,evidence):
    loc=evidence.get('location') or evidence.get('evidence_location')
    if not isinstance(loc,dict):raise ValueError('Table quote requires explicit table/row/cell location')
    ti=loc.get('table_index');ri=loc.get('row_index');ci=loc.get('column_index')
    if type(ti) is not int or type(ri) is not int or not 0<=ti<len(doc['tables']):raise ValueError('Table/row location invalid')
    table=doc['tables'][ti]
    if not 0<=ri<len(table['rows']):raise ValueError('Table row location invalid')
    row=table['rows'][ri];target=row
    if ci is not None:
        if type(ci) is not int:raise ValueError('Table column location invalid')
        target=next((cell for cell in row['cells'] if cell['column_index']==ci),None)
        if target is None:raise ValueError('Table column does not identify an original cell origin')
        if loc.get('cell_id')!=target['cell_id']:raise ValueError('Cell identity does not match original table coordinates')
    start=loc.get('text_start');end=loc.get('text_end')
    if type(start) is not int or type(end) is not int or start!=target['text_start'] or end!=target['text_end']:raise ValueError('Table quote offset differs from deterministic row/cell bounds')
    if evidence.get('quote')!=target['text'] or not evidence.get('quote') or doc['text'][start:end]!=evidence['quote']:raise ValueError('Table quote differs from actual original row/cell text')
    return target

def _validated_document(source,conn):
    row=_proof(source,conn)
    if row['parser_version']!=VERSION or row['capture_mode']!=MODE or source.get('method')!=METHOD or source.get('capture_mode',MODE)!=MODE:raise ValueError('Derived table parser/method/mode mismatch')
    if source.get('parent_receipt_id',row['parent_receipt_id'])!=row['parent_receipt_id']:raise ValueError('Derived table parent receipt mismatch')
    if native.canonical(source.get('url',''))!=row['source_url']:raise ValueError('Derived table URL differs from captured source')
    if source.get('access_status')!='READ' or source.get('http_status')!=200 or source.get('request_sent',False) is not False or source.get('network_requests',0)!=0:raise ValueError('Derived table cannot claim a new HTTP request or false status')
    if datetime.fromisoformat(str(source.get('fetched_at')).replace('Z','+00:00'))!=row['parent_observed_at']:raise ValueError('Derived table read date must preserve actual parent date')
    path=native._inside(source.get('raw_path',''))
    if str(path)!=row['envelope_path'] or native.sha(path.read_bytes())!=row['envelope_sha256'] or source.get('raw_sha256')!=row['envelope_sha256']:raise ValueError('Derived table envelope path/SHA does not match DB')
    envelope=json.loads(path.read_text('utf-8'));parent,original,body=_parent(row['parent_receipt_id'],conn)
    checks={'schema':VERSION,'database_schema':db.SCHEMA,'proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'parent_body_sha256':parent['body_sha256'],'parent_envelope_sha256':parent['envelope_sha256'],'parent_capture_mode':parent['capture_mode'],'parent_final_url':parent['final_url'],'parent_fetched_at':original['fetched_at'],'capture_mode':MODE,'parent_http_status':200,'request_sent':False,'network_requests':0}
    if any(envelope.get(k)!=v for k,v in checks.items()):raise ValueError('Derived table envelope differs from durable parent provenance')
    if row['parent_body_sha256']!=parent['body_sha256'] or row['parent_envelope_sha256']!=parent['envelope_sha256'] or row['parent_capture_mode']!=parent['capture_mode'] or row['parent_observed_at']!=datetime.fromisoformat(original['fetched_at']):raise ValueError('Derived DB parent binding mismatch')
    doc=_document(parent,original,body)
    if doc!=envelope.get('document') or native.sha(doc['text'])!=row['table_text_sha256'] or len(doc['tables'])!=row['table_count']:raise ValueError('Derived tables differ from recomputed original HTML cells')
    if source.get('text')!=doc['text']:raise ValueError('Derived table source text substitution rejected')
    return row,parent,doc

def validate_table_document(source,conn=None):
    """For internal source inventories only: no claim/quote is admitted here."""
    if conn is None:
        with db.connection() as c:return validate_table_document(source,c)
    row,parent,doc=_validated_document(source,conn)
    return {'table_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'capture_mode':MODE,'network_requests':0,'parent_capture_mode':parent['capture_mode'],'fetched_at':str(row['parent_observed_at']),'table_text_sha256':row['table_text_sha256'],'document_binding_validated':True,'quote_location_validated':False,'fact_verified':False,'independently_verified':False}

def validate_table_source(source,evidence,conn=None):
    if conn is None:
        with db.connection() as c:return validate_table_source(source,evidence,c)
    row,parent,doc=_validated_document(source,conn)
    target=_location(doc,evidence)
    return {'table_proof_id':row['proof_id'],'parent_receipt_id':row['parent_receipt_id'],'capture_mode':MODE,'network_requests':0,'parent_capture_mode':parent['capture_mode'],'fetched_at':str(row['parent_observed_at']),'table_text_sha256':row['table_text_sha256'],'cell_id':target.get('cell_id'),'fact_verified':False,'independently_verified':False}

def table_evidence(source,table_index,row_index,column_index=None,*,relation='CONTEXT',reason,conn=None):
    if conn is None:
        with db.connection() as c:return table_evidence(source,table_index,row_index,column_index,relation=relation,reason=reason,conn=c)
    row=_proof(source,conn);envelope=json.loads(native._inside(row['envelope_path']).read_text('utf-8'));table=envelope['document']['tables'][table_index];target=table['rows'][row_index]
    location={'table_index':table_index,'row_index':row_index}
    if column_index is not None:
        target=next(x for x in target['cells'] if x['column_index']==column_index);location.update({'column_index':column_index,'cell_id':target['cell_id']})
    location.update({'text_start':target['text_start'],'text_end':target['text_end']})
    return {'source':source,'quote':target['text'],'relation':relation,'reason':reason,'location':location}
