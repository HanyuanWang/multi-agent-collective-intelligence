"""Durable full-corpus quality review and removal from the formal evidence set.

This module makes no network requests. Structural/source checks do not verify truth.
Raw sources, immutable versions and all prior verification cases are retained.
"""
from __future__ import annotations
import argparse,hashlib,json,re,sys
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
VERSION='corpus-quality-1.1'
TABLES=[
 ('ARTICLE','articles','id'),('ARTICLE_VERSION','article_versions','id'),
 ('DOCUMENT','research_documents','id'),('OBSERVATION','research_observations','id'),
 ('CLAIM','rq_claims','research_id'),('QUANTITY','rq_quantities','research_id'),
 ('LEGACY_FACT','facts','id'),('CITATION','research_citations','id'),
 ('EXTERNAL_SOURCE','rq_sources','id'),('EXTERNAL_EVIDENCE','rq_external_evidence','id'),
 ('LEGACY_SOURCE','verification_sources','id'),('LEGACY_EVIDENCE','verification_evidence','id'),
 ('VERIFICATION_LINK','research_verification_links','id'),('COMPANY','companies','id'),
 ('FUNDING_EVENT','funding_events','id'),('PERSON','people','id'),
 ('ENTITY_CANDIDATE','entity_candidates','id'),('FUNDING_CLAIM_VERSION','funding_claim_versions','id'),('CASE','rq_cases','id')]
VIEW_NAMES={t:'cq_active_'+v for t,v in [
 ('research_documents','documents'),('research_observations','observations'),('rq_claims','claims'),
 ('rq_quantities','quantities'),('facts','facts'),('rq_sources','sources'),
 ('rq_external_evidence','external_evidence'),('research_citations','citations'),
 ('research_verification_links','verification_links'),('verification_sources','verification_sources'),
 ('verification_evidence','verification_evidence'),('companies','companies'),('funding_events','funding_events')]}
def canonical(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':'))
def sha(v):return hashlib.sha256(canonical(v).encode('utf-8')).hexdigest()
def _path(path):
    path=Path(path).resolve()
    if ROOT.drive and path.drive.lower()!=ROOT.drive.lower():raise ValueError('Corpus evidence must stay on the project D drive')
    if not (path==ROOT or ROOT in path.parents):raise ValueError('Archive must stay inside the existing project')
    path.mkdir(parents=True,exist_ok=True);return path
def _available(c,table):return bool(c.execute('SELECT to_regclass(%s) n',(db.SCHEMA+'.'+table,)).fetchone()['n'])
def inventory(c):
    records=[]
    for kind,table,key in TABLES:
        if not _available(c,table):continue
        columns=c.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s',(db.SCHEMA,table)).fetchall()
        cols={x['column_name'] for x in columns}
        if key not in cols:
            # Optional tables with composite/no id are still covered using a stable full-row key.
            key=None
        for row in c.execute('SELECT * FROM '+table+' ORDER BY '+(key if key else '(to_jsonb('+table+'))::text')).fetchall():
            records.append({'record_type':kind,'record_id':str(row[key]) if key else sha(row),'row':row,'table':table})
    return records

class Context:
    def __init__(self,records,c,preload_states=True):
        self.maps={}
        for r in records:self.maps.setdefault(r['record_type'],{})[r['record_id']]=r['row']
        self.decisions={};self.seen={};self.versions={};self.paragraphs={};self.c=c
        self.preloaded_states=preload_states
        self.states={(s['record_type'],s['record_id']):s for s in c.execute('SELECT record_type,record_id,quality_status,reason_code,reason FROM corpus_record_state').fetchall()} if preload_states else {}
        self.claim_by_observation={x['observation_id']:x for x in self.maps.get('CLAIM',{}).values()}
        self.latest_cases={}
        for case in self.maps.get('CASE',{}).values():
            prior=self.latest_cases.get(case['research_id'])
            if not prior or case.get('review_sequence',0)>prior.get('review_sequence',0):self.latest_cases[case['research_id']]=case
        self.case_evidence={}
        for evidence in self.maps.get('EXTERNAL_EVIDENCE',{}).values():self.case_evidence.setdefault(evidence['case_id'],[]).append(evidence)
        self.fact_context={};self.event_context={}
        for f in self.maps.get('LEGACY_FACT',{}).values():
            self.fact_context.setdefault(f.get('entity_name',''),[]).append(f.get('quote',''))
            self.event_context.setdefault(f.get('evidence_group',''),[]).append(f.get('quote',''))
    def source(self,article_id,version):
        key=(article_id,version)
        if key not in self.versions:
            self.versions[key]=self.c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',key).fetchone()
        return self.versions[key]
    def paragraph(self,article_id,version,pid):
        key=(article_id,version)
        if key not in self.paragraphs:
            from wi_industry_research import _paragraphs
            src=self.source(*key)
            self.paragraphs[key]={str(p['id']):p for p in _paragraphs(src['document'])} if src else {}
        return self.paragraphs[key].get(str(pid))
    def previous(self,kind,rid):
        known=self.decisions.get((kind,rid))
        if known is not None:return known
        if (kind,rid) in self.states:return self.states[(kind,rid)]
        if self.preloaded_states or rid is None:return None
        found=self.c.execute('SELECT quality_status,reason_code,reason FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,rid)).fetchone()
        self.states[(kind,rid)]=found
        return found

def verdict(status,code,reason,**checks):
    return {'quality_status':status,'reason_code':code,'reason':reason,
      'checks':{'review_method':'DETERMINISTIC_STRUCTURE_AND_SEMANTIC_SCREEN','external_fact_verified_by_this_review':False,**checks}}
def inherit(parent,relation):
    return verdict(parent['quality_status'],'PARENT_'+parent['reason_code'],
        relation+'；'+parent['reason'],parent_reason_code=parent['reason_code'])
def sentence_quality(quote,paragraph='',title='',kind='p'):
    text=(quote or '').strip();context=(paragraph or text).strip()
    if not text:return verdict('REMOVED','EMPTY_EVIDENCE','证据为空，不能支撑任何研究内容')
    if re.match(r'^\s*\d{1,2}\s*/\s*',text):
        return verdict('REMOVED','SIDEBAR_NAVIGATION','序号/链接侧栏内容，被误抽取为文章正文事实')
    if re.search(r'```|^\s*(?:def |import |from \w+ import |class \w+|const |let |SELECT |curl |pip install)|\b(?:print|json\.dumps|requests\.post)\(',context,re.M):
        return verdict('REMOVED','CODE_SAMPLE','代码/请求示例中的字面值，不能作为真实企业或技术指标')
    if re.search(r'\b(?:documents|query|example_response|example_documents)\s*=\s*[\[{\x22\x27]',context,re.I) or re.search(r'\x22(?:model|messages|role|content|documents)\x22\s*:',context):
        return verdict('REMOVED','CODE_SAMPLE','API文档的示例输入/输出或样本文档，不能作为真实产业指标')
    if text.casefold() in {'gpqa','limitations','benchmark','benchmarks','references','related articles','read more','table of contents','研究结论','更多推荐','返回顶部','订阅我们'} or kind in ('h1','h2','h3','h4','heading','navigation','nav'):
        return verdict('REMOVED','HEADING_OR_NAVIGATION','段落为标题/导航，本身没有形成可核验研究陈述')
    if title and text.casefold()==title.strip().casefold():
        return verdict('REMOVED','ARTICLE_TITLE_AS_FACT','文章标题被重复当作正文研究知识')
    if re.search(r'\b(?:imagine|hypothetical|illustrative example|made.up|fictional)\b|假设一个|虚构示例|举例说明',context,re.I):
        return verdict('QUARANTINED','ILLUSTRATIVE_OR_HYPOTHETICAL','例子或假设情境，须人工辨明后才能作为事实使用')
    if re.match(r'\s*(?:For example[, :]|Examples?:|e\.g\.|示例|例如)',text,re.I):
        return verdict('QUARANTINED','EXAMPLE_CONTEXT_AMBIGUOUS','以示例引入；可能是真实案例，不能自动当实测指标或直接删除')
    if len(text)<50 and not re.search(r'[。.!?！？;；]',text) and len(text.split())<9:
        return verdict('QUARANTINED','SHORT_FRAGMENT_OR_HEADING','短片段缺完整断言，等待人工补足上下文；不据此否定事实')
    return None

def classify(kind,row,rid,ctx):
    if kind in ('ARTICLE','ARTICLE_VERSION'):
        from wi_article_quality import assess_article
        doc=row.get('document') or {}
        assessed=assess_article(row if kind=='ARTICLE' else {**doc,'document':doc})
        return verdict('ACTIVE','RAW_SOURCE_RETAINED_READ_ONLY','原始文章及不可变版本只读复核并完整保留，不因派生清理删除原文',body_quality=assessed,document_sha256=sha(doc),stored_content_hash=row.get('content_hash'),has_public_url=bool(re.match(r'^https?://',row.get('url') or doc.get('url',''))))
    if kind=='DOCUMENT':
        if not re.match(r'^https?://',row.get('url','')):
            return verdict('QUARANTINED','MISSING_PUBLIC_URL','来源缺少合法原始链接')
        if row.get('metadata_only'):
            return verdict('ACTIVE','METADATA_LEAD_ONLY','保留标题摘要候选，禁止当作正文研究知识',body_complete=False)
        if row.get('body_complete'):
            src=ctx.source(row.get('source_article_id'),row.get('source_version'))
            if not src:return verdict('QUARANTINED','IMMUTABLE_VERSION_MISSING','声明全文但不可变正文版本缺失')
            expected=(row.get('provenance') or {}).get('source_content_hash')
            if expected and expected!=src['content_hash']:
                return verdict('QUARANTINED','SOURCE_HASH_MISMATCH','来源不可变正文哈希与派生版本不一致')
        if row.get('body_complete') and src:
            from wi_article_quality import assess_article
            assessment=assess_article({**src['document'],'document':src['document']})
            if not assessment.get('structural_text_complete'):
                return verdict('QUARANTINED','BODY_COMPLETENESS_MISMATCH','派生来源声明完整正文但原始版本结构/范围不支持，保留原始来源',body_quality=assessment)
        return verdict('ACTIVE','SOURCE_RECORD_RETAINED','保留真实来源版本；来源存在并不表示原文各项事实正确',body_complete=row.get('body_complete'))
    if kind in ('OBSERVATION','LEGACY_FACT'):
        if kind=='LEGACY_FACT' and row.get('active') is False:
            return verdict('QUARANTINED','HISTORICAL_FACT_INACTIVE','尊重旧抽取已停用事实，不通过结构匹配恢复正式使用')
        doc=ctx.maps.get('DOCUMENT',{}).get(row.get('document_id'),{})
        parent=ctx.previous('DOCUMENT',row.get('document_id'))
        if parent and parent['quality_status']!='ACTIVE':return inherit(parent,'来源记录未进入正式集合')
        article_id=doc.get('source_article_id') or row.get('article_id')
        version=doc.get('source_version') or row.get('article_version')
        if doc.get('metadata_only') or (doc and not doc.get('body_complete')):
            return verdict('REMOVED','METADATA_GENERATED_CLAIM','仅标题摘要的来源不得生成正文研究断言')
        para=ctx.paragraph(article_id,version,row.get('paragraph_id'))
        quote=row.get('quote','')
        if not para or not quote or quote not in para['text']:
            return verdict('QUARANTINED','ORIGINAL_QUOTE_MISMATCH','原句/段落未在对应不可变正文版本精确定位；不作为有效证据',article_id=article_id,article_version=version,paragraph_id=row.get('paragraph_id'))
        noise=sentence_quality(quote,para['text'],doc.get('title',''),para.get('kind','p'))
        if noise:return noise
        if kind=='LEGACY_FACT' and row.get('track')=='startup' and row.get('entity_name'):
            from wi_entities import assess_entity
            assessment=assess_entity(row['entity_name'],ctx.fact_context.get(row['entity_name'],[quote]))
            if assessment['status'] in ('INVALID_CANDIDATE','ROLE_MISMATCH'):
                return verdict('QUARANTINED','FACT_ENTITY_ROLE_MISMATCH','事实所绑定企业名称无效或为投资方/人物/产品等非企业主体；原文保留待核',assessment=assessment)
        data=row.get('data') or {};value=data.get('raw_value') if kind=='OBSERVATION' else row.get('value')
        key=(kind,row.get('document_id') if kind=='OBSERVATION' else article_id,version,row.get('field'),quote,canonical(value))
        prior=ctx.seen.get(key)
        if prior:return verdict('REMOVED','EXACT_SEMANTIC_DUPLICATE','同一正文版本、同一字段、相同原句和值已保留一条；不把多字段/不同数值合并',duplicate_of=prior)
        ctx.seen[key]=rid
        return verdict('ACTIVE','BODY_QUOTE_RETAINED_PENDING_TRUTH','原句与不可变正文匹配且未发现确定性噪声；仍需外部逐字段核验',article_id=article_id,article_version=version,paragraph_id=row.get('paragraph_id'),quote_sha256=hashlib.sha256(quote.encode()).hexdigest(),assertion_kind=row.get('assertion_kind') or row.get('fact_type'),verification_status=row.get('verification_status','UNVERIFIED'))
    if kind=='CLAIM':
        latest=ctx.latest_cases.get(rid)
        if latest:
            prior_case=ctx.previous('CASE',latest['id'])
            if prior_case and prior_case['quality_status']!='ACTIVE':return inherit(prior_case,'最新核验案例的来源链复核未通过')
        parent=ctx.previous('OBSERVATION',row['observation_id'])
        if parent and parent['quality_status']!='ACTIVE':return inherit(parent,'对应原文观察被移出正式集合')
        obs=ctx.maps.get('OBSERVATION',{}).get(row['observation_id'])
        if not obs or row['original_evidence']!=obs.get('quote') or row['document_id']!=obs.get('document_id'):
            return verdict('QUARANTINED','CLAIM_OBSERVATION_MISMATCH','研究断言与其来源观察内容或document错绑')
        location=row.get('evidence_location') or {}
        para=ctx.paragraph(row.get('article_id'),row.get('article_version'),location.get('paragraph_id'))
        if not para or para['text'][location.get('character_start',0):location.get('character_end',0)]!=row['original_evidence']:
            return verdict('QUARANTINED','CLAIM_LOCATION_MISMATCH','研究证据字符偏移与不可变正文不符')
        return verdict('ACTIVE','CLAIM_CHAIN_RETAINED','保留证据链；原始披露、预测、观点与独立核验状态不互相替代',verification_status=row['verification_status'],claim_kind=row['claim_kind'])
    if kind=='QUANTITY':
        parent=ctx.previous('CLAIM',rid)
        if parent and parent['quality_status']!='ACTIVE':return inherit(parent,'对应研究断言被移出正式集合')
        claim=ctx.maps.get('CLAIM',{}).get(rid)
        if not claim:return verdict('QUARANTINED','QUANTITY_PARENT_MISSING','定量记录缺少研究断言')
        reviewed=(row.get('fields') or {}).get('reviewed_field_context') or {}
        if row.get('verification_status')=='UNVERIFIED' and re.search(r'未拆分|待拆分|无法区分|不可可靠绑定|旧.*合并|ambiguou|unresolved|cannot reliably bind|not split',str(reviewed.get('measurement_basis') or ''),re.I):
            return verdict('QUARANTINED','AMBIGUOUS_METRIC_BINDING','手审已明确数值口径未拆分或无法可靠绑定；不因有旧case而视为可用指标')
        if not (row.get('fields') or {}).get('review_case_id'):
            if str(row.get('value','')) not in row.get('source_expression',''):
                return verdict('QUARANTINED','NUMBER_NOT_IN_QUOTE','数值字面表达未在证据原句中出现，需明确换算或人工核验')
            if row.get('metric_type')=='other_reported_quantity':
                return verdict('QUARANTINED','NUMERIC_ROLE_UNBOUND','数值无法绑定市场/性能/经营等明确指标；不得当有效研究数据')
        return verdict('ACTIVE','QUANTITY_RETAINED_PENDING_FIELD_VERIFICATION','保留数字原文及核验历史；单位/时间/口径仍须外部证据核实',verification_status=row.get('verification_status'),is_estimate=row.get('is_estimate'))
    if kind in ('EXTERNAL_SOURCE','LEGACY_SOURCE'):
        if not re.match(r'^https?://',row.get('url','')):
            return verdict('QUARANTINED','EXTERNAL_SOURCE_URL_MISSING','外部证据缺原始链接')
        access=row.get('access_status','')
        if access!='READ':return verdict('QUARANTINED','SOURCE_NOT_READ','保留访问失败/搜索线索历史，但不作为已读有效证据',access_status=access)
        if kind=='EXTERNAL_SOURCE':
            path=Path(row.get('raw_path',''))
            if not path.is_file():return verdict('QUARANTINED','RAW_SOURCE_FILE_MISSING','核验源响应文件缺失')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=row.get('raw_sha256'):
                return verdict('QUARANTINED','RAW_SOURCE_HASH_MISMATCH','外部源响应文件哈希不符')
            if hashlib.sha256(row.get('source_text','').encode()).hexdigest()!=row.get('text_sha256'):
                return verdict('QUARANTINED','SOURCE_TEXT_HASH_MISMATCH','外部正文哈希不符')
        if kind=='EXTERNAL_SOURCE':
            try:
                from wi_research_quality import _source_proof
                if row.get('method')=='runtime_http_html':
                    from wi_quantitative_html_proof import validate_html_document
                    validate_html_document({**row,'text':row['source_text']})
                elif row.get('method')=='runtime_http_pdf':
                    from wi_quantitative_pdf_proof import validate_pdf_document
                    validate_pdf_document({**row,'text':row['source_text']})
                elif row.get('method')=='runtime_http_table':
                    # This internal branch validates the whole source document;
                    # actual evidence rows below still require exact table location.
                    from wi_quantitative_table_proof import validate_table_document
                    validate_table_document({**row,'text':row['source_text']})
                else:
                    _source_proof({**row,'text':row['source_text']},{'quote':row['source_text'],'relation':'CONTEXT','reason':'全量本地来源绑定复核，不重做事实结论'})
            except (ValueError,OSError) as exc:
                return verdict('QUARANTINED','SOURCE_PROVENANCE_BINDING_FAILED','原始响应/URL/工具引用绑定未通过守卫',error=str(exc))
        return verdict('ACTIVE','READ_SOURCE_RETAINED','保留已读取来源，不能仅据相同转载判独立证据')
    if kind in ('EXTERNAL_EVIDENCE','LEGACY_EVIDENCE','VERIFICATION_LINK'):
        if kind=='LEGACY_EVIDENCE' and row.get('validity_status','UNREVIEWED') not in ('ACTIVE','VALID','VALIDATED'):
            return verdict('QUARANTINED','PRIOR_EVIDENCE_NOT_VALID','尊重旧证据有效性判定，不因引句匹配而恢复撤回或未审证据',prior_validity_status=row.get('validity_status'),prior_reason=row.get('invalid_reason'))
        source_kind='EXTERNAL_SOURCE' if kind=='EXTERNAL_EVIDENCE' else 'LEGACY_SOURCE'
        parent=ctx.previous(source_kind,row.get('source_id'))
        if parent and parent['quality_status']!='ACTIVE':return inherit(parent,'外部来源未进入正式证据集合')
        if kind=='VERIFICATION_LINK':
            op=ctx.previous('OBSERVATION',row.get('observation_id'))
            if op and op['quality_status']!='ACTIVE':return inherit(op,'原始观察无效')
        source=ctx.maps.get(source_kind,{}).get(row.get('source_id'))
        quote=row.get('quote','')
        if quote and source:
            if source_kind=='EXTERNAL_SOURCE':text=source.get('source_text','')
            else:
                from wi_industry_research import _paragraphs
                text='\n'.join(p['text'] for p in _paragraphs(source.get('document') or {}))
            if quote not in text:return verdict('QUARANTINED','EXTERNAL_QUOTE_MISMATCH','外部证据引句未在对应读取来源正文中匹配')
            if source_kind=='EXTERNAL_SOURCE' and source.get('method')=='runtime_http_html':
                try:
                    from wi_quantitative_html_proof import validate_html_source
                    location=row.get('location')
                    if isinstance(location,str):location=json.loads(location)
                    validate_html_source({**source,'text':text},{'quote':quote,'location':location})
                except (ValueError,TypeError,OSError) as exc:
                    return verdict('QUARANTINED','HTML_EVIDENCE_LOCATION_BINDING_FAILED','HTML引句未通过实际原响应、正文DOM节点及精确字符坐标绑定',error=str(exc))
            if source_kind=='EXTERNAL_SOURCE' and source.get('method')=='runtime_http_pdf':
                try:
                    from wi_quantitative_pdf_proof import validate_pdf_source
                    location=row.get('location')
                    if isinstance(location,str):location=json.loads(location)
                    validate_pdf_source({**source,'text':text},{'quote':quote,'location':location})
                except (ValueError,TypeError,OSError) as exc:
                    return verdict('QUARANTINED','PDF_EVIDENCE_LOCATION_BINDING_FAILED','PDF引句未通过原响应、完整页和字符坐标绑定',error=str(exc))
            if source_kind=='EXTERNAL_SOURCE' and source.get('method')=='runtime_http_table':
                try:
                    from wi_quantitative_table_proof import validate_table_source
                    location=row.get('location')
                    if isinstance(location,str):location=json.loads(location)
                    validate_table_source({**source,'text':text},{'quote':quote,'location':location})
                except (ValueError,TypeError,OSError) as exc:
                    return verdict('QUARANTINED','TABLE_EVIDENCE_LOCATION_BINDING_FAILED','表格引句未通过原始响应、表头/行列坐标定位',error=str(exc))
        if not quote:return verdict('QUARANTINED','EMPTY_EXTERNAL_EVIDENCE','无原始证据片段，不进入正式事实证据集合')
        return verdict('ACTIVE','EVIDENCE_HISTORY_RETAINED','引文支持与历史关系保留；矛盾、上下文与独立性仍按原case结论')
    if kind=='CASE':
        claim=ctx.maps.get('CLAIM',{}).get(row.get('research_id'))
        if not claim:return verdict('QUARANTINED','CASE_PARENT_MISSING','历史核验案例缺少研究断言')
        origin=ctx.previous('OBSERVATION',claim.get('observation_id'))
        if origin and origin['quality_status']!='ACTIVE':return inherit(origin,'历史案例原始观察已移出正式集合；旧结论原样保留')
        evidence=ctx.case_evidence.get(rid,[])
        if len(evidence)!=row.get('evidence_count'):
            return verdict('QUARANTINED','CASE_EVIDENCE_COUNT_MISMATCH','案例声明证据数与真实保存行数不符')
        if row.get('outcome') in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT'):
            acceptable=[e for e in evidence if (ctx.previous('EXTERNAL_EVIDENCE',e['id']) or {}).get('quality_status')=='ACTIVE']
            if not acceptable:return verdict('QUARANTINED','CASE_HAS_NO_VALID_READ_EVIDENCE','案例有核验结论但没有通过本地来源绑定复核的有效已读证据')
        return verdict('ACTIVE','HISTORICAL_CASE_CHAIN_RETAINED','旧案例原值完整保留；只检查原句、来源与保存结构，不新增外部事实核验',historical_outcome=row.get('outcome'),history_rewritten=False)
    if kind=='CITATION':
        parent=ctx.previous('DOCUMENT',row.get('document_id'))
        if parent and parent['quality_status']!='ACTIVE':return inherit(parent,'引用所在来源已隔离')
        from wi_citation_quality_v11 import classify_citation
        doc=ctx.maps.get('DOCUMENT',{}).get(row.get('document_id'),{})
        result=classify_citation(row,document_url=doc.get('url',''))
        data=row.get('data') or {}
        if result['quality_status']=='ACTIVE' and result['checks'].get('has_body_location'):
            para=ctx.paragraph(doc.get('source_article_id'),doc.get('source_version'),data.get('paragraph_id'))
            if not para or str(data.get('quote') or '') not in para['text']:
                return verdict('QUARANTINED','CITATION_BODY_QUOTE_MISMATCH','引用声明的段落/原句未在对应不可变正文匹配；保留候选，不视为正文已支持引用')
            result['checks']['body_quote_validation']='IMMUTABLE_PARAGRAPH_EXACT_MATCH'
        return result
    if kind in ('COMPANY','ENTITY_CANDIDATE'):
        from wi_entities import assess_entity
        name=row.get('name') or row.get('raw_name') or row.get('entity_name') or ''
        assessment=assess_entity(name,ctx.fact_context.get(name,[]))
        if assessment.get('status') in ('INVALID_CANDIDATE','ROLE_MISMATCH'):
            return verdict('QUARANTINED','INVALID_ENTITY_CANDIDATE','名称规则识别为普通词/时间短语/文章片段；保留原值待人工核验',assessment=assessment)
        return verdict('ACTIVE','ENTITY_PENDING_IDENTITY_VERIFICATION','结构候选保留；未据名称形状确认企业真实性',assessment=assessment)
    if kind=='PERSON':
        name=row.get('name','').strip()
        if not name or re.search(r'20[0-9]{2}年|近日|公司|融资|资本|基金|[。；;！？!?:：]',name) or len(name)>70:
            return verdict('QUARANTINED','INVALID_PERSON_MENTION','人物名称混入时间/机构/语句，需原文与外证重建身份')
        return verdict('ACTIVE','PERSON_PENDING_IDENTITY_VERIFICATION','保留人物角色原文候选，未确认唯一身份')
    if kind in ('FUNDING_EVENT','FUNDING_CLAIM_VERSION'):
        from wi_entities import funding_claims
        assessment=funding_claims(row,ctx.event_context.get(row.get('evidence_group',''),[]))
        issues=assessment.get('issues',[]) if isinstance(assessment,dict) else []
        if issues:
            return verdict('QUARANTINED','FUNDING_ROLE_OR_SCOPE_REVIEW','融资角色或金额口径存在疑点；不自动改名/金额',assessment=assessment)
        return verdict('ACTIVE','FUNDING_PENDING_FIELD_VERIFICATION','融资候选结构复核；金额、估值与投资角色仍待外部逐字段核验',assessment=assessment)
    return verdict('ACTIVE','STRUCTURE_RETAINED_PENDING_EXTERNAL_REVIEW','结构记录保留，尚未确认身份/事实真实性')

def _save(c,run_id,record,decision,snapshot_path,apply):
    kind=record['record_type'];rid=record['record_id'];fingerprint=decision.get('record_sha256') or sha(record['row'])
    did=hashlib.sha256((run_id+':'+kind+':'+rid).encode()).hexdigest()[:32]
    c.execute('''INSERT INTO corpus_review_items(decision_id,run_id,record_type,record_id,record_sha256,quality_status,reason_code,reason,checks)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(run_id,record_type,record_id) DO NOTHING''',
      (did,run_id,kind,rid,fingerprint,decision['quality_status'],decision['reason_code'],decision['reason'],db.Jsonb(json.loads(canonical(decision['checks'])))))
    if not apply:return
    # Archive full rows before state/membership mutation. Snapshots are written before _save.
    if decision['quality_status']!='ACTIVE':
        c.execute('''INSERT INTO corpus_record_archive(archive_id,decision_id,record_type,record_id,record_sha256,full_row,snapshot_path)
          VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(did,did,kind,rid,fingerprint,db.Jsonb(json.loads(canonical(record['row']))),str(snapshot_path)))
    c.execute('''INSERT INTO corpus_record_state(record_type,record_id,quality_status,decision_id,reason_code,reason)
      VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(record_type,record_id) DO UPDATE SET
      quality_status=excluded.quality_status,decision_id=excluded.decision_id,reason_code=excluded.reason_code,reason=excluded.reason,updated_at=now()''',
      (kind,rid,decision['quality_status'],did,decision['reason_code'],decision['reason']))
    if decision['quality_status']=='ACTIVE':
        c.execute('INSERT INTO corpus_active_evidence(record_type,record_id,decision_id) VALUES(%s,%s,%s) ON CONFLICT(record_type,record_id) DO UPDATE SET decision_id=excluded.decision_id',(kind,rid,did))
    else:
        c.execute('DELETE FROM corpus_active_evidence WHERE record_type=%s AND record_id=%s',(kind,rid))
        if kind=='CITATION' and decision['quality_status']=='REMOVED':
            c.execute('DELETE FROM research_citations WHERE id=%s',(rid,))
        if kind=='CLAIM':
            c.execute("""UPDATE rq_verification_backlog SET status=%s,reason=%s,assigned_batch=NULL,lease_until=NULL,updated_at=now() WHERE research_id=%s""",
              ('REMOVED_LOW_QUALITY' if decision['quality_status']=='REMOVED' else 'QUARANTINED_QUALITY',decision['reason'],rid))
        if kind=='LEGACY_FACT':
            # A genuine persisted withdrawal from legacy active facts as well as the formal membership.
            c.execute('UPDATE facts SET active=false WHERE id=%s',(rid,))

def review(output_dir=None,apply=False,run_id=None):
    out=_path(output_dir or ROOT/'acceptance'/'corpus-quality-20261106')
    run_id=run_id or ('corpus-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    existing=db.one('SELECT * FROM corpus_quality_runs WHERE run_id=%s',(run_id,))
    if existing and existing['status']=='COMPLETED':return overview(run_id=run_id)
    snapshot=out/(run_id+'-full-inventory.jsonl')
    if existing and snapshot.is_file():
        if hashlib.sha256(snapshot.read_bytes()).hexdigest()!=existing['snapshot_sha256']:raise ValueError('Frozen inventory SHA mismatch')
        records=[json.loads(s) for s in snapshot.read_text('utf-8').splitlines() if s]
    else:
        with db.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            records=inventory(c)
        # Complete full-row disk snapshot is durable before any formal evidence withdrawal.
        with snapshot.open('x',encoding='utf-8',newline='\n') as f:
            for item in records:f.write(canonical(item)+'\n')
            f.flush()
            import os
            os.fsync(f.fileno())
        checksum=hashlib.sha256(snapshot.read_bytes()).hexdigest()
        with db.connection() as c:
            c.execute('INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status,inventory_count,snapshot_path,snapshot_sha256) VALUES(%s,%s,%s,\'RUNNING\',%s,%s,%s)',
              (run_id,VERSION,'APPLY' if apply else 'PREVIEW',len(records),str(snapshot),checksum))
    citation_ids=[r['record_id'] for r in records if r['record_type']=='CITATION']
    initial_citations=db.one('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,))['n'] if citation_ids else 0
    counts=Counter()
    try:
        # Deterministic dependency ordering. For duplicate excerpts prefer highest source revision.
        doc_order={r['record_id']:r['row'].get('revision',0) for r in records if r['record_type']=='DOCUMENT'}
        order={k:i for i,k in enumerate(['ARTICLE','ARTICLE_VERSION','DOCUMENT','EXTERNAL_SOURCE','LEGACY_SOURCE','OBSERVATION','LEGACY_FACT','CITATION','EXTERNAL_EVIDENCE','LEGACY_EVIDENCE','VERIFICATION_LINK','CASE','CLAIM','QUANTITY','COMPANY','FUNDING_EVENT','PERSON','ENTITY_CANDIDATE','FUNDING_CLAIM_VERSION'])}
        records.sort(key=lambda r:(order[r['record_type']],-doc_order.get(r['row'].get('document_id'),0),r['record_id']))
        with db.connection() as c:ctx=Context(records,c)
        for start in range(0,len(records),300):
            with db.connection() as c:
                ctx.c=c
                for record in records[start:start+300]:
                    d=classify(record['record_type'],record['row'],record['record_id'],ctx)
                    ctx.decisions[(record['record_type'],record['record_id'])]=d
                    counts[(record['record_type'],d['quality_status'],d['reason_code'])]+=1
                    _save(c,run_id,record,d,snapshot,apply)
                c.execute("UPDATE corpus_quality_runs SET reviewed_count=%s,checkpoint=%s WHERE run_id=%s",
                  (min(start+300,len(records)),db.Jsonb({'last_record_type':record['record_type'],'last_record_id':record['record_id'],'external_fact_checks':0}),run_id))
        result=[{'record_type':k[0],'quality_status':k[1],'reason_code':k[2],'records':v} for k,v in sorted(counts.items())]
        with db.connection() as c:
            remaining=c.execute('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,)).fetchone()['n'] if citation_ids else 0
            c.execute("UPDATE corpus_quality_runs SET status='COMPLETED',finished_at=now(),counts=%s,checkpoint=checkpoint||%s WHERE run_id=%s",
              (db.Jsonb(result),db.Jsonb({'physical_deleted_rows':{'CITATION':initial_citations-remaining},'gross_physical_deleted_rows':{'CITATION':initial_citations-remaining},'restored_rows':{'CITATION':0},'net_physical_deleted_rows':{'CITATION':initial_citations-remaining},'target_citations_before':initial_citations,'target_citations_after':remaining}),run_id))
        report=overview(run_id=run_id)
        (out/(run_id+'-result.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),'utf-8')
        return report
    except Exception as exc:
        with db.connection() as c:c.execute("UPDATE corpus_quality_runs SET status='FAILED',error=%s WHERE run_id=%s",(str(exc)[:2000],run_id))
        raise

def quality_state(record_type,record_id,c=None):
    def get(conn):
        r=conn.execute('SELECT quality_status,reason_code,reason,decision_id FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(record_type,record_id)).fetchone()
        return r or {'quality_status':'NOT_REVIEWED','reason_code':'NOT_REVIEWED','reason':'尚未完成结构和语义质量审查'}
    if c is not None:return get(c)
    with db.connection() as conn:return get(conn)

def _page_queries(limit=50,offset=0,quality_status='',record_type='',run_id=None):
    """Select narrow page keys first; never sort/scan wide checks or archived full rows."""
    historical=run_id is not None
    alias='i' if historical else 's'
    table='corpus_review_items' if historical else 'corpus_record_state'
    conditions=[];args=[]
    if historical:conditions.append('i.run_id=%s');args.append(run_id)
    if quality_status:conditions.append(alias+'.quality_status=%s');args.append(quality_status)
    if record_type:conditions.append(alias+'.record_type=%s');args.append(record_type)
    where=' WHERE '+' AND '.join(conditions) if conditions else ''
    order="CASE "+alias+".quality_status WHEN 'REMOVED' THEN 0 WHEN 'QUARANTINED' THEN 1 ELSE 2 END,"
    if not historical:order+=alias+'.updated_at DESC,'
    order+=alias+'.record_type,'+alias+'.record_id'
    columns=alias+'.decision_id,'+alias+'.quality_status,'+alias+'.record_type,'+alias+'.record_id'
    if not historical:columns+=','+alias+'.updated_at'
    final_order="CASE p.quality_status WHEN 'REMOVED' THEN 0 WHEN 'QUARANTINED' THEN 1 ELSE 2 END,"
    if not historical:final_order+='p.updated_at DESC,'
    final_order+='p.record_type,p.record_id'
    sql='WITH page AS MATERIALIZED (SELECT '+columns+' FROM '+table+' '+alias+where+' ORDER BY '+order+' LIMIT %s OFFSET %s) SELECT i.*,(a.archive_id IS NOT NULL) archived,a.snapshot_path FROM page p JOIN corpus_review_items i ON i.decision_id=p.decision_id LEFT JOIN corpus_record_archive a ON a.decision_id=p.decision_id ORDER BY '+final_order
    return {'count_sql':'SELECT count(*) n FROM '+table+' '+alias+where,'count_args':tuple(args),
      'items_sql':sql,'items_args':(*args,int(limit),int(offset))}

def overview(limit=50,offset=0,quality_status='',record_type='',run_id=None):
    if not 1<=int(limit)<=200 or int(offset)<0:raise ValueError('Invalid pagination')
    with db.connection() as c:
        run=c.execute('SELECT * FROM corpus_quality_runs '+('WHERE run_id=%s ' if run_id else '')+"ORDER BY CASE WHEN mode IN ('APPLY','PREVIEW') THEN 0 ELSE 1 END,started_at DESC LIMIT 1",(run_id,) if run_id else ()).fetchone()
        if not run:return {'latest_run':None,'items':[],'total':0,'definitions':{'external_fact_verified_by_this_review':False}}
        page=_page_queries(limit,offset,quality_status,record_type,run_id)
        total=c.execute(page['count_sql'],page['count_args']).fetchone()['n']
        items=c.execute(page['items_sql'],page['items_args']).fetchall()
        totals=c.execute('SELECT quality_status,count(*) records FROM corpus_review_items WHERE run_id=%s GROUP BY quality_status',(run['run_id'],)).fetchall()
        bytype=c.execute('SELECT record_type,quality_status,count(*) records FROM corpus_review_items WHERE run_id=%s GROUP BY record_type,quality_status ORDER BY record_type,quality_status',(run['run_id'],)).fetchall()
        membership=c.execute('SELECT record_type,count(*) active_records FROM corpus_active_evidence GROUP BY record_type ORDER BY record_type').fetchall()
        unaudited=[]
        for kind,table,key in TABLES:
            if _available(c,table):
                cols={x['column_name'] for x in c.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s',(db.SCHEMA,table)).fetchall()}
                if key in cols:
                    n=c.execute('SELECT count(*) n FROM '+table+' r WHERE NOT EXISTS(SELECT 1 FROM corpus_record_state s WHERE s.record_type=%s AND s.record_id=r.'+key+')',(kind,)).fetchone()['n']
                    unaudited.append({'record_type':kind,'records':n})
        current_states=c.execute('SELECT quality_status,count(*) records FROM corpus_record_state GROUP BY quality_status ORDER BY quality_status').fetchall()
        current_by_type=c.execute('SELECT record_type,quality_status,count(*) records FROM corpus_record_state GROUP BY record_type,quality_status ORDER BY record_type,quality_status').fetchall()
        supplementary=c.execute("SELECT run_id,rule_version,mode,status,started_at,finished_at,inventory_count,reviewed_count,counts,checkpoint FROM corpus_quality_runs WHERE mode IN ('SUPPLEMENT','INCREMENTAL') ORDER BY started_at DESC LIMIT 20").fetchall()
        truth=c.execute("SELECT verification_status,count(*) records FROM cq_active_claims GROUP BY verification_status ORDER BY verification_status").fetchall()
    countmap={x['quality_status']:x['records'] for x in totals}
    run={**run,'active_count':countmap.get('ACTIVE',0),'removed_count':countmap.get('REMOVED',0),'quarantined_count':countmap.get('QUARANTINED',0)}
    return {'latest_run':run,'items':items,'total':total,'limit':limit,'offset':offset,'by_record_type':bytype,'formal_membership':membership,'unaudited_new_records':unaudited,'current_states':current_states,'current_by_record_type':current_by_type,'supplemental_runs':supplementary,
      'external_verification_statuses':truth,'definitions':{
      'reviewed_count':'每个全量快照表行均有持久review记录；不是全部事实被外部核实',
      'removed':'归档完整原行后从正式有效证据集合实际移除；原文章与旧核验历史保留',
      'quarantined':'不进入正式数据/有效证据计数，待人工语义或外部逐字段复核',
      'active':'通过确定性结构/噪声规则，不代表事实正确',
      'external_fact_verified_by_this_review':False,'network_requests':0},
      'sql':{'coverage':'SELECT record_type,quality_status,count(*) FROM corpus_review_items WHERE run_id=$1 GROUP BY record_type,quality_status',
       'archive':'SELECT record_type,count(*) FROM corpus_record_archive GROUP BY record_type',
       'formal':'SELECT record_type,count(*) FROM corpus_active_evidence GROUP BY record_type'}}
def _incremental(records,c,context_rows=None,allow_quantity_restore=False):
    """Local admission gate for future rows, with durable decisions and full-row withdrawal archives."""
    if not records:return
    run_id='corpus-incremental-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('corpus-incremental:'+db.SCHEMA,))
    c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,%s,'INCREMENTAL','RUNNING') ON CONFLICT DO NOTHING",(run_id,VERSION))
    ctx=Context(records,c,preload_states=False)
    for kind,key,row in context_rows or []:ctx.maps.setdefault(kind,{})[key]=row
    out=_path(ROOT/'acceptance'/'corpus-quality-20261106'/'incremental')
    done=0
    for record in records:
        decision=classify(record['record_type'],record['row'],record['record_id'],ctx)
        if record['record_type']=='QUANTITY' and decision['quality_status']=='ACTIVE':
            prior=ctx.previous('QUANTITY',record['record_id'])
            if prior and prior['quality_status']!='ACTIVE':
                latest=ctx.latest_cases.get(record['record_id']) or {}
                reviewed=(record['row'].get('fields') or {}).get('reviewed_field_context') or {}
                read_proof=any((ctx.previous('EXTERNAL_EVIDENCE',e['id']) or {}).get('quality_status')=='ACTIVE' and (ctx.maps.get('EXTERNAL_SOURCE',{}).get(e['source_id']) or {}).get('access_status')=='READ' for e in ctx.case_evidence.get(latest.get('id'),[]))
                explicit_fields=bool(reviewed.get('research_object') and reviewed.get('measurement_basis'))
                allowed=allow_quantity_restore and read_proof and explicit_fields and latest.get('outcome') in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','CONFLICT')
                if not allowed:decision=verdict(prior['quality_status'],prior['reason_code'],prior['reason'],restoration_requires_new_valid_read_case=True)
        ctx.decisions[(record['record_type'],record['record_id'])]=decision
        snap=out/(record['record_type']+'-'+record['record_id']+'-'+sha(record['row'])+'.json')
        if not snap.exists():
            with snap.open('x',encoding='utf-8') as f:
                f.write(canonical(record));f.flush()
                import os
                os.fsync(f.fileno())
        _save(c,run_id,record,decision,snap,True)
        done+=1
    c.execute("UPDATE corpus_quality_runs SET inventory_count=(SELECT count(*) FROM corpus_review_items WHERE run_id=%s),reviewed_count=(SELECT count(*) FROM corpus_review_items WHERE run_id=%s),checkpoint=jsonb_build_object('external_fact_checks',0,'admission_gate',true,'last_updated',now()),status='COMPLETED',finished_at=now() WHERE run_id=%s",(run_id,run_id,run_id))

def gate_document(document_id,c):
    doc=c.execute('SELECT * FROM research_documents WHERE id=%s',(document_id,)).fetchone()
    if not doc:return
    records=[{'record_type':'DOCUMENT','record_id':doc['id'],'row':doc,'table':'research_documents'}]
    for kind,table in [('OBSERVATION','research_observations'),('CITATION','research_citations')]:
        for row in c.execute('SELECT * FROM '+table+' WHERE document_id=%s ORDER BY id',(document_id,)).fetchall():
            records.append({'record_type':kind,'record_id':row['id'],'row':row,'table':table})
    _incremental(records,c)

def gate_claim(research_id,c):
    claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s',(research_id,)).fetchone()
    if not claim:return
    obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone()
    # observation supplies immutable source association without re-reviewing it as a duplicate.
    records=[{'record_type':'CLAIM','record_id':research_id,'row':claim,'table':'rq_claims'}]
    quant=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(research_id,)).fetchone()
    if quant:records.append({'record_type':'QUANTITY','record_id':research_id,'row':quant,'table':'rq_quantities'})
    run_id='corpus-incremental-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('corpus-incremental:'+db.SCHEMA,))
    c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,%s,'INCREMENTAL','RUNNING') ON CONFLICT DO NOTHING",(run_id,VERSION))
    ctx=Context(records,c,preload_states=False)
    if obs:ctx.maps['OBSERVATION']={obs['id']:obs}
    latest=c.execute('SELECT * FROM rq_cases WHERE research_id=%s ORDER BY review_sequence DESC LIMIT 1',(research_id,)).fetchone()
    if latest:ctx.latest_cases[research_id]=latest
    out=_path(ROOT/'acceptance'/'corpus-quality-20261106'/'incremental')
    for record in records:
        decision=classify(record['record_type'],record['row'],record['record_id'],ctx)
        prior=ctx.previous('QUANTITY',record['record_id']) if record['record_type']=='QUANTITY' else None
        if prior and prior['quality_status']!='ACTIVE' and decision['quality_status']=='ACTIVE':
            decision=verdict(prior['quality_status'],prior['reason_code'],prior['reason'],restoration_requires_new_valid_read_case=True)
        ctx.decisions[(record['record_type'],record['record_id'])]=decision
        snap=out/(record['record_type']+'-'+record['record_id']+'-'+sha(record['row'])+'.json')
        if not snap.exists():snap.write_text(canonical(record),'utf-8')
        _save(c,run_id,record,decision,snap,True)
    c.execute("UPDATE corpus_quality_runs SET inventory_count=(SELECT count(*) FROM corpus_review_items WHERE run_id=%s),reviewed_count=(SELECT count(*) FROM corpus_review_items WHERE run_id=%s),checkpoint=jsonb_build_object('external_fact_checks',0,'admission_gate',true,'last_updated',now()),status='COMPLETED',finished_at=now() WHERE run_id=%s",(run_id,run_id,run_id))

def gate_extraction(article_id,version,c):
    """Admission for legacy extract workers, including existing rows reactivated by ON CONFLICT."""
    facts=c.execute('SELECT * FROM facts WHERE article_id=%s AND article_version=%s ORDER BY id',(article_id,version)).fetchall()
    records=[{'record_type':'LEGACY_FACT','record_id':r['id'],'row':r,'table':'facts'} for r in facts]
    names=list({r['entity_name'] for r in facts if r.get('entity_name')})
    groups=list({r['evidence_group'] for r in facts})
    for kind,table,where,args in [
      ('COMPANY','companies','name=ANY(%s)',(names,)),
      ('FUNDING_EVENT','funding_events','evidence_group=ANY(%s)',(groups,)),
      ('PERSON','people','evidence_group=ANY(%s)',(groups,))]:
        for row in c.execute('SELECT * FROM '+table+' WHERE '+where+' ORDER BY id',args).fetchall():
            records.append({'record_type':kind,'record_id':row['id'],'row':row,'table':table})
    _incremental(records,c)

def apply_review(run_id):
    """Apply a completed preview using the same immutable full-row inventory, without a second copy."""
    run=db.one('SELECT * FROM corpus_quality_runs WHERE run_id=%s',(run_id,))
    if not run:raise LookupError('Review run missing')
    if run['mode']=='APPLY' and run['status']=='COMPLETED':return overview(run_id=run_id)
    if run['status'] not in ('COMPLETED','APPLY_FAILED','APPLYING') or run['mode'] not in ('PREVIEW','APPLY'):
        raise ValueError('Only a completed, frozen preview may be applied')
    snapshot=Path(run['snapshot_path'])
    if hashlib.sha256(snapshot.read_bytes()).hexdigest()!=run['snapshot_sha256']:raise ValueError('Frozen full-row snapshot SHA mismatch')
    decisions={(r['record_type'],r['record_id']):r for r in db.rows('SELECT * FROM corpus_review_items WHERE run_id=%s',(run_id,))}
    if len(decisions)!=run['inventory_count']:raise ValueError('Incomplete per-record review coverage')
    with db.connection() as c:c.execute("UPDATE corpus_quality_runs SET mode='APPLY',status='APPLYING' WHERE run_id=%s",(run_id,))
    citation_ids=[rid for (kind,rid),decision in decisions.items() if kind=='CITATION']
    initial_citations=db.one('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,))['n'] if citation_ids else 0
    done=0;batch=[]
    try:
        with snapshot.open(encoding='utf-8') as f:
            for line in f:
                if not line.strip():continue
                record=json.loads(line);batch.append(record)
                if len(batch)<300:continue
                with db.connection() as c:
                    with c.pipeline():
                        for record in batch:_save(c,run_id,record,decisions[(record['record_type'],record['record_id'])],snapshot,True)
                    done+=len(batch);c.execute('UPDATE corpus_quality_runs SET checkpoint=%s WHERE run_id=%s',(db.Jsonb({'applied_records':done,'external_fact_checks':0,'frozen_review_reused':True}),run_id))
                batch=[]
        if batch:
            with db.connection() as c:
                with c.pipeline():
                    for record in batch:_save(c,run_id,record,decisions[(record['record_type'],record['record_id'])],snapshot,True)
                done+=len(batch)
        with db.connection() as c:
            remaining=c.execute('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,)).fetchone()['n'] if citation_ids else 0
            c.execute("UPDATE corpus_quality_runs SET status='COMPLETED',finished_at=now(),checkpoint=%s WHERE run_id=%s",
              (db.Jsonb({'applied_records':done,'external_fact_checks':0,'frozen_review_reused':True,'physical_deleted_rows':{'CITATION':initial_citations-remaining}}),run_id))
        result=overview(run_id=run_id)
        (snapshot.parent/(run_id+'-applied-result.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),'utf-8')
        return result
    except Exception as exc:
        with db.connection() as c:c.execute("UPDATE corpus_quality_runs SET status='APPLY_FAILED',error=%s WHERE run_id=%s",(str(exc)[:2000],run_id))
        raise

def resume_review(run_id):
    """Finish missing decisions from the frozen inventory without overwriting previous decisions."""
    run=db.one('SELECT * FROM corpus_quality_runs WHERE run_id=%s',(run_id,))
    if not run or run['status'] not in ('FAILED','RUNNING'):raise ValueError('No resumable frozen review')
    snapshot=Path(run['snapshot_path'])
    digest=hashlib.sha256()
    with snapshot.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
    if digest.hexdigest()!=run['snapshot_sha256']:raise ValueError('Frozen inventory SHA mismatch')
    done={(r['record_type'],r['record_id']) for r in db.rows('SELECT record_type,record_id FROM corpus_review_items WHERE run_id=%s',(run_id,))}
    missing=[];context_records=[]
    for line in snapshot.open(encoding='utf-8'):
        record=json.loads(line);key=(record['record_type'],record['record_id'])
        if key not in done:missing.append(record)
        if record['record_type'] in ('LEGACY_FACT','COMPANY','FUNDING_EVENT','PERSON','ENTITY_CANDIDATE','FUNDING_CLAIM_VERSION'):
            context_records.append(record)
    if any(x['record_type'] not in ('COMPANY','FUNDING_EVENT','PERSON','ENTITY_CANDIDATE','FUNDING_CLAIM_VERSION') for x in missing):
        raise ValueError('This recovery only resumes final entity/event phase; retain other checkpoints for full frozen replay')
    with db.connection() as c:
        c.execute("UPDATE corpus_quality_runs SET status='RUNNING',error='' WHERE run_id=%s",(run_id,))
        ctx=Context(context_records,c)
    for start in range(0,len(missing),200):
        with db.connection() as c:
            ctx.c=c
            for record in missing[start:start+200]:
                decision=classify(record['record_type'],record['row'],record['record_id'],ctx)
                decision['checks']=json.loads(canonical(decision['checks']))
                ctx.decisions[(record['record_type'],record['record_id'])]=decision
                _save(c,run_id,record,decision,snapshot,run['mode']=='APPLY')
            c.execute("UPDATE corpus_quality_runs SET reviewed_count=%s,checkpoint=%s WHERE run_id=%s",
              (len(done)+min(start+200,len(missing)),db.Jsonb({'resumed_from_saved_decisions':len(done),'last_record_type':record['record_type'],'last_record_id':record['record_id'],'external_fact_checks':0,'transport_fix':'canonical JSON datetime serialization; semantic rules unchanged'}),run_id))
    counts=db.rows('SELECT record_type,quality_status,reason_code,count(*) records FROM corpus_review_items WHERE run_id=%s GROUP BY record_type,quality_status,reason_code ORDER BY record_type,quality_status,reason_code',(run_id,))
    with db.connection() as c:c.execute("UPDATE corpus_quality_runs SET status='COMPLETED',finished_at=now(),counts=%s WHERE run_id=%s",(db.Jsonb(counts),run_id))
    result=overview(run_id=run_id)
    (snapshot.parent/(run_id+'-result.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),'utf-8')
    return result

def review_supplement(records,classify_record,rule_version,run_id):
    """Archive then apply a separately versioned semantic supplement to a frozen full review."""
    out=_path(ROOT/'acceptance'/'corpus-quality-20261106')
    prior=db.one('SELECT * FROM corpus_quality_runs WHERE run_id=%s',(run_id,))
    if prior and prior['status']=='COMPLETED':return overview()
    snapshot=out/(run_id+'-full-inventory.jsonl')
    if snapshot.exists():raise ValueError('Supplement snapshot exists; inspect its persisted checkpoint rather than overwrite')
    with snapshot.open('x',encoding='utf-8',newline='\n') as f:
        for record in records:f.write(canonical(record)+'\n')
        f.flush()
        import os
        os.fsync(f.fileno())
    checksum=hashlib.sha256(snapshot.read_bytes()).hexdigest()
    citation_ids=[r['record_id'] for r in records if r['record_type']=='CITATION']
    initial_citations=db.one('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,))['n'] if citation_ids else 0
    with db.connection() as c:c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status,inventory_count,snapshot_path,snapshot_sha256) VALUES(%s,%s,'SUPPLEMENT','RUNNING',%s,%s,%s)",(run_id,rule_version,len(records),str(snapshot),checksum))
    try:
        counts=Counter()
        for start in range(0,len(records),300):
            decisions=[(r,classify_record(r)) for r in records[start:start+300]]
            with db.connection() as c:
                with c.pipeline():
                    for record,decision in decisions:
                        _save(c,run_id,record,decision,snapshot,True)
                        counts[(record['record_type'],decision['quality_status'],decision['reason_code'])]+=1
                c.execute('UPDATE corpus_quality_runs SET reviewed_count=%s,checkpoint=%s WHERE run_id=%s',(min(start+300,len(records)),db.Jsonb({'last_record_id':record['record_id'],'external_fact_checks':0,'supplement_not_new_articles':True}),run_id))
        result=[{'record_type':k[0],'quality_status':k[1],'reason_code':k[2],'records':v} for k,v in sorted(counts.items())]
        with db.connection() as c:
            remaining=c.execute('SELECT count(*) n FROM research_citations WHERE id=ANY(%s)',(citation_ids,)).fetchone()['n'] if citation_ids else 0
            c.execute("UPDATE corpus_quality_runs SET status='COMPLETED',finished_at=now(),counts=%s,checkpoint=checkpoint||%s WHERE run_id=%s",
              (db.Jsonb(result),db.Jsonb({'physical_deleted_rows':{'CITATION':initial_citations-remaining},'gross_physical_deleted_rows':{'CITATION':initial_citations-remaining},'restored_rows':{'CITATION':0},'net_physical_deleted_rows':{'CITATION':initial_citations-remaining},'target_citations_before':initial_citations,'target_citations_after':remaining}),run_id))
        report=overview();(out/(run_id+'-result.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),'utf-8')
        return report
    except Exception as exc:
        with db.connection() as c:c.execute("UPDATE corpus_quality_runs SET status='FAILED',error=%s WHERE run_id=%s",(str(exc)[:2000],run_id))
        raise

def supplement_citations(run_id=None):
    from wi_citation_quality import classify_citation,CITATION_RULE_VERSION as citation_version
    rows=db.rows('SELECT * FROM research_citations ORDER BY id')
    documents={r['id']:r for r in db.rows('SELECT id,url,source_article_id,source_version FROM research_documents')}
    states={r['record_id']:r for r in db.rows("SELECT record_id,quality_status,reason_code,reason FROM corpus_record_state WHERE record_type='DOCUMENT'")}
    paragraph_cache={}
    def evaluate(record):
        row=record['row'];doc=documents.get(row['document_id'],{})
        decision=classify_citation(row,document_url=doc.get('url',''))
        parent=states.get(row['document_id'])
        if decision['quality_status']=='ACTIVE' and parent and parent['quality_status']!='ACTIVE':return inherit(parent,'引用所在来源未进入正式集合')
        data=row.get('data') or {}
        if decision['quality_status']=='ACTIVE' and decision['checks'].get('has_body_location'):
            key=(doc.get('source_article_id'),doc.get('source_version'))
            if key not in paragraph_cache:
                source=db.one('SELECT document FROM article_versions WHERE article_id=%s AND version=%s',key)
                from wi_industry_research import _paragraphs
                paragraph_cache[key]={str(p['id']):p['text'] for p in _paragraphs(source['document'])} if source else {}
            paragraph=paragraph_cache[key].get(str(data.get('paragraph_id')))
            if not paragraph or str(data.get('quote') or '') not in paragraph:
                return verdict('QUARANTINED','CITATION_BODY_QUOTE_MISMATCH','引用声明段落或原句未在不可变正文精确匹配；不虚称正文出处已确认')
            decision['checks']['body_quote_validation']='IMMUTABLE_PARAGRAPH_EXACT_MATCH'
        return decision
    records=[{'record_type':'CITATION','record_id':r['id'],'row':r,'table':'research_citations'} for r in rows]
    return review_supplement(records,evaluate,citation_version+'+immutable-citation-1.0',run_id or 'corpus-citations-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))

def supplement_ambiguous_quantities(run_id=None):
    rows=db.rows("SELECT * FROM rq_quantities WHERE verification_status='UNVERIFIED' AND fields ? 'review_case_id'")
    records=[];reasons={}
    for row in rows:
        fields=row.get('fields') or {};review=fields.get('reviewed_field_context') or {}
        basis=str(review.get('measurement_basis') or '')
        duplicate_number=str(row['source_expression']).count(str(row['value']))>1
        explicit=bool(re.search(r'未拆分|待拆分|无法区分|不可可靠绑定|旧.*合并|ambiguou|unresolved|cannot reliably bind|not split',basis,re.I))
        # Same literal used for distinct performance and training-step measurements needs two metric records.
        distinct_roles=duplicate_number and bool(re.search(r'performance gap',row['source_expression'],re.I) and re.search(r'(?:train|training).{0,20}steps',row['source_expression'],re.I))
        if not (explicit or (fields.get('metric_binding_needs_review') is True and distinct_roles)):continue
        records.append({'record_type':'QUANTITY','record_id':row['research_id'],'row':row,'table':'rq_quantities'})
        reasons[row['research_id']]=verdict('QUARANTINED','AMBIGUOUS_METRIC_BINDING','手审已明确数值未可靠拆分或同值对应不同指标；保留原文、旧UNVERIFIED案例，移出正式定量数据',measurement_basis=basis,same_literal_occurrences=row['source_expression'].count(str(row['value'])),historical_status=row['verification_status'])
    return review_supplement(records,lambda r:reasons[r['record_id']],'ambiguous-reviewed-metric-1.0',run_id or 'corpus-ambiguous-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))

def archive_quantity_before_update(research_id,c):
    """Preserve a complete old field projection before a proven packet changes it."""
    row=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(research_id,)).fetchone()
    if not row:return
    state=c.execute("SELECT decision_id FROM corpus_record_state WHERE record_type='QUANTITY' AND record_id=%s",(research_id,)).fetchone()
    if not state:return
    record={'record_type':'QUANTITY','record_id':research_id,'row':row,'table':'rq_quantities'}
    out=_path(ROOT/'acceptance'/'corpus-quality-20261106'/'incremental')
    fingerprint=sha(row);path=out/('QUANTITY-'+research_id+'-'+fingerprint+'.json')
    if not path.exists():
        with path.open('x',encoding='utf-8') as f:
            f.write(canonical(record));f.flush()
            import os
            os.fsync(f.fileno())
    archive_id=hashlib.sha256(('before-review:'+state['decision_id']+':'+fingerprint).encode()).hexdigest()[:32]
    c.execute('INSERT INTO corpus_record_archive(archive_id,decision_id,record_type,record_id,record_sha256,full_row,snapshot_path) VALUES(%s,%s,\'QUANTITY\',%s,%s,%s,%s) ON CONFLICT DO NOTHING',
      (archive_id,state['decision_id'],research_id,fingerprint,db.Jsonb(json.loads(canonical(row))),str(path)))

def gate_verification(case_id,c):
    """Recheck a newly validated packet after final source, case and quantity writes."""
    case=c.execute('SELECT * FROM rq_cases WHERE id=%s',(case_id,)).fetchone()
    if not case:return
    claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s',(case['research_id'],)).fetchone()
    observation=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone()
    evidence=c.execute('SELECT * FROM rq_external_evidence WHERE case_id=%s ORDER BY id',(case_id,)).fetchall()
    source_ids=list({e['source_id'] for e in evidence})
    sources=c.execute('SELECT * FROM rq_sources WHERE id=ANY(%s) ORDER BY id',(source_ids,)).fetchall()
    records=[]
    for kind,table,rows in [
      ('EXTERNAL_SOURCE','rq_sources',sources),('EXTERNAL_EVIDENCE','rq_external_evidence',evidence),
      ('CASE','rq_cases',[case]),('CLAIM','rq_claims',[claim])]:
        for row in rows:records.append({'record_type':kind,'record_id':row['research_id'] if kind=='CLAIM' else row['id'],'row':row,'table':table})
    quantity=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(claim['research_id'],)).fetchone()
    if quantity:records.append({'record_type':'QUANTITY','record_id':claim['research_id'],'row':quantity,'table':'rq_quantities'})
    _incremental(records,c,context_rows=[('OBSERVATION',observation['id'],observation)],allow_quantity_restore=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['review','overview','apply','resume','citations','ambiguous-quantities']);p.add_argument('--apply',action='store_true');p.add_argument('--output');p.add_argument('--run-id');a=p.parse_args()
    if a.command=='review':result=review(a.output,a.apply,a.run_id)
    elif a.command=='apply':
        if not a.run_id:p.error('apply requires --run-id of a completed frozen preview')
        result=apply_review(a.run_id)
    elif a.command=='resume':
        if not a.run_id:p.error('resume requires --run-id')
        result=resume_review(a.run_id)
    elif a.command=='citations':result=supplement_citations(a.run_id)
    elif a.command=='ambiguous-quantities':result=supplement_ambiguous_quantities(a.run_id)
    else:result=overview(run_id=a.run_id)
    print(json.dumps(result,ensure_ascii=False,default=str))
if __name__=='__main__':main()
