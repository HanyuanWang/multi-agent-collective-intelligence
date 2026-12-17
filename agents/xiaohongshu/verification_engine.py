"""Event/field verification, independent of model inference and browser access.

Completed attempts are terminal regardless of evidence outcome. Changed facts/sources create new work.
Public identity is distinct from registry certification and financing confirmation.
"""
import datetime,hashlib,json,re,time,uuid,urllib.parse,difflib
import pg_store as s
import durable_pipeline as p
from psycopg.types.json import Jsonb
from funding_rounds import round_signature

VERSION='field-verification-v2.2-audited-core'
CHECKER_VERSION='field-checks-v2.4-literal-qualitative-amount'
RANK={'issuer_filing':100,'company_statement':95,'investor_statement':90,'government_publication':85,'media_original':75,'media_republication':40,'directory':10}
TRANS=str.maketrans({'億':'亿','萬':'万','幣':'币','輪':'轮','資':'资','體':'体','計':'计','額':'额','近':'近','種':'种','聯':'联','營':'营','開':'开','發':'发','與':'与','後':'后','總':'总','超':'超'})
def compact(x):return re.sub(r'\s+','',str(x or '').translate(TRANS)).casefold()
def facts_hash(e):return p.digest([e.get('subject'),e['kind'],e['fields']])
def query_key(subject):return p.digest(compact(subject))
def search_cache_key(query):return p.digest(['exact-query-v2',compact(query)])
def authority(rule):return RANK.get(rule.get('authority'),0)

def article_publication_day(content):
    # Require an actual timestamp/weekday header, not a year inferred from the company description.
    m=re.search(r'(20\d{2})[-年](\d{1,2})[-月](\d{1,2})(?:日)?\s*(?:\d{1,2}:\d{2}|星期)',content[:2200])
    if not m:return None
    try:return datetime.date(*map(int,m.groups())).isoformat()
    except ValueError:return None

def same_public_disclosure(event,left,right):
    fields=event['fields'];investors=fields.get('investors') or []
    day=article_publication_day(left['content'])
    if len(investors)<2 or not day or day!=article_publication_day(right['content']):return None
    # Shared wording must itself contain the round, amount, completion and investor roles.
    a=compact(left['content']);b=compact(right['content'])
    for block in difflib.SequenceMatcher(None,a,b,autojunk=False).get_matching_blocks():
        if block.size<60:continue
        common=a[block.a:block.a+block.size]
        if (round_signature(common)==round_signature(fields.get('round'))
          and amount_check(fields.get('amount_text'),common)[0].startswith('SUPPORTED')
          and re.search(r'完成.{0,90}融资',common)
          and re.search('领投|跟投',common)
          and sum(compact(i) in common for i in investors)>=2):
            return {'publication_day':day,'shared_financing_text':common,'source_urls':[left['url'],right['url']],'scope':'same_disclosure_not_financing_occurrence_date_or_independent_corroboration'}
    return None


def money_parts(value):
    t=compact(value).replace(',','').replace('美金','美元')
    t=re.sub(r'累计|合计|总额|总计|融资金额|金额|人民币|rmb|cny|美元|usd|\$|元','',t)
    m=re.search(r'(超|逾|超过|近|约)?(\d+(?:\.\d+)?|数千|数百|数十|数)(亿|万|百万|千万|million|billion|m\b)?',t,re.I)
    if not m:return None
    qual=m[1] or '';num=m[2];unit=m[3] or ''
    number=None
    if re.fullmatch(r'\d+(?:\.\d+)?',num):
        from decimal import Decimal
        number=Decimal(num)*{'亿':Decimal('1e8'),'万':Decimal('1e4'),'百万':Decimal('1e6'),'千万':Decimal('1e7'),'million':Decimal('1e6'),'m':Decimal('1e6'),'billion':Decimal('1e9')}.get(unit,1)
    return {'qualifier':'超' if qual in ('超','逾','超过') else qual,'number':str(number) if number is not None else None,'lexeme':num+unit}

def amount_check(value,text):
    target=money_parts(value)
    # Valuation and cumulative amounts cannot silently substantiate single-round funding.
    usable=re.sub(r'(?:估值|valuation|累计|合计|此前|上一轮)[^。；\n]{0,120}','',text,flags=re.I)
    if not target:
        # An identical qualitative disclosure can be checked without inventing a number.
        literal=compact(value)
        if re.fullmatch(r'(?:近|约|超|逾)(?:十|百|千)?亿元(?:人民币)?',literal) and literal in compact(usable):
            return 'SUPPORTED',str(value)
        return 'UNVERIFIED',None
    tokens=re.findall(r'(?:US\$|\$)?(?:超|逾|超过|近|约)?(?:\d+(?:\.\d+)?|数千|数百|数十|数)\s*(?:亿|万|million|billion|M\b)\s*(?:元人民币|人民币|美元|美金|元|USD|RMB)?',usable,re.I)
    for token in tokens:
        observed=money_parts(token)
        if not observed:continue
        from decimal import Decimal
        same_number=(observed['number'] is not None and Decimal(target['number'])==Decimal(observed['number']) if target['number'] is not None else target['lexeme']==observed['lexeme'])
        target_cur='USD' if re.search(r'美元|美金|USD|\$',str(value),re.I) else 'CNY' if re.search(r'人民币|RMB|CNY',str(value),re.I) else None
        source_cur='USD' if re.search(r'美元|美金|USD|\$',token,re.I) else 'CNY' if re.search(r'人民币|RMB|CNY',token,re.I) else None
        if not target_cur and '元' in str(value) and source_cur=='USD':continue
        if target_cur and source_cur and target_cur!=source_cur:continue
        if target_cur and not source_cur:continue
        if same_number and target['qualifier']==observed['qualifier']:return 'SUPPORTED',token
        if target['qualifier']=='超' and observed['qualifier'] in ('','超') and observed['number'] is not None and target['number'] is not None:
            from decimal import Decimal
            if Decimal(observed['number'])>Decimal(target['number']):return 'SUPPORTED_BOUND',token
    return 'UNVERIFIED',None

def source_context(event,source,rule):
    names=[event.get('subject') or '',*rule.get('aliases',[])];text=source['content']
    candidates=[]
    for name in names:
        if not name:continue
        for m in list(re.finditer(re.escape(name),text,re.I))[:50]:
            start=text.rfind('\n',0,m.start())+1
            ends=[x for x in (text.find('\n\n',m.end()),text.find('\n',m.end()+700)) if x>=0]
            end=min(ends) if ends else min(len(text),m.end()+1400)
            end=max(end,min(len(text),m.end()+400));quote=text[start:min(end,start+2300)]
            boundary=text.find('[非连续摘录分隔]',m.end())
            if boundary>=0:quote=text[start:min(end,start+2300,boundary)].rstrip()
            if not re.search(r'融资|投资|funding|raised|financing|subscription|公司|成立|company',quote,re.I):continue
            score=10*bool(re.search(r'完成|宣布|raised|closed',quote,re.I))+15*bool(re.search('公司|成立|company',quote,re.I))
            if event['fields'].get('round') and round_signature(event['fields']['round'])==round_signature(quote):score+=30
            if event['fields'].get('amount_text') and amount_check(event['fields']['amount_text'],quote)[0].startswith('SUPPORTED'):score+=30
            score+=sum(2 for i in event['fields'].get('investors',[]) if compact(i) in compact(quote))
            candidates.append((score,quote))
    return max(candidates,key=lambda x:x[0])[1] if candidates else None

def date_proof(soup,content):
    for attrs in ({'property':'article:published_time'},{'name':'pubdate'},{'name':'publishdate'},{'name':'date'}):
        tag=soup.find('meta',attrs=attrs) if soup else None
        val=tag.get('content','') if tag else ''
        m=re.search(r'(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})',val)
        if m:
            try:return datetime.date(*map(int,m.groups())).isoformat(),val
            except ValueError:pass
    m=re.search(r'(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})',content[:2200])
    if m:
        try:return datetime.date(*map(int,m.groups())).isoformat(),m[0]
        except ValueError:pass
    return None,None

def check_source(event,source,rule):
    q=source_context(event,source,rule)
    if not q:return None
    text=compact(q);fields=event['fields'];checks={}
    def add(field,value,status,observed=None):
        checks[field]={'claimed':value,'observed':observed,'status':status,'source_id':str(source['id']),'quote':q,'authority':authority(rule)}
    add('subject',event['subject'],'SUPPORTED',rule.get('standard_name') or event['subject'])
    for key,value in fields.items():
        if value in (None,'',[]):continue
        result='UNVERIFIED';observed=None
        if key=='status':
            conditional=bool(re.search(r'尚未完成|仍在进行|仍在推进|还在进行|融资.{0,8}进行中|签署.{0,20}协议|拟引入|subject to|conditions precedent|agreed to subscribe',q,re.I))
            completed=bool(re.search(r"完成.{0,90}融资|完成.{0,40}轮|已获.{0,20}融资|has raised|have raised|we['’]ve raised|closed.{0,40}(round|funding)",q,re.I))
            if value=='completed_claim' and conditional:result='COMPLETION_UNCONFIRMED';observed='agreement_or_conditions_only'
            elif value=='completed_claim' and completed:result='SUPPORTED';observed='public_completed_disclosure'
            elif value=='unknown':result='NOT_ASSERTED'
        elif key=='round':
            target=round_signature(value);obs=round_signature(q)
            if target and target==obs:result='SUPPORTED';observed=obs
        elif key=='amount_text':result,observed=amount_check(value,q)
        elif key=='currency':
            if compact(value) in ('元','人民币元'):
                if re.search(r'人民币|RMB|CNY',q,re.I):result='SUPPORTED';observed='人民币'
                else:result='UNIT_ONLY_CURRENCY_UNSPECIFIED';observed='元'
            elif compact(value) in text:result='SUPPORTED';observed=value
        elif key in ('investors','investor_roles'):
            matched=[]
            for v in value:
                clauses=re.split('[。；;\n]',q)
                hits=[z for z in clauses if compact(v) in compact(z) and re.search(r'领投|跟投|投资|参与|加注|加码|led|invest',z,re.I)]
                if hits and not all(re.search(r'此前|上一轮|此前一轮',z) and not re.search(r'本轮|继续|持续',z) for z in hits):matched.append(v)
            observed=matched;result='SUPPORTED' if len(matched)==len(value) else 'PARTIAL' if matched else 'UNVERIFIED'
        elif key=='event_date_text':
            if re.fullmatch(r'近日|近期|最近|今日|今年|本月',str(value)):result='RELATIVE_DATE_WITHHELD'
            elif not re.search(r'20\d{2}[-/年.]\d{1,2}[-/月.]\d{1,2}',str(value)):result='PARTIAL_DATE_WITHHELD'
            elif compact(value) in text:result='SUPPORTED';observed=value
        elif compact(value) in text:result='SUPPORTED';observed=value
        add(key,value,result,observed)
        if key=='status' and conditional and completed:checks[key]['conflict']='completion_headline_or_phrase_vs_ongoing_conditions'
    return checks,q

def read_source(work_id,rule):
    from public_verify import fetch,source
    url=rule['url'];now=datetime.datetime.now(datetime.timezone.utc)
    with s.db() as c:
        # Legal saved evidence remains processable even if fresh access is currently restricted.
        cache=c.execute("SELECT * FROM verification_sources WHERE url=%s AND source_type<>'search_index_only' AND collected_at>now()-interval '24 hours' ORDER BY collected_at DESC LIMIT 1",(url,)).fetchone()
        if cache:
            c.execute("INSERT INTO verification_reads(work_id,url,source_id,provider,status,cache_hit,finished_at) VALUES(%s,%s,%s,'source_cache','obtained',true,now())",(work_id,url,cache['id']));return cache
        paused=c.execute("SELECT reason FROM adapter_status WHERE provider=%s AND NOT enabled AND checked_at>now()-interval '1 day'",('public_url:'+p.digest(url),)).fetchone()
        if paused:
            c.execute("INSERT INTO verification_reads(work_id,url,provider,status,error,cache_hit,finished_at) VALUES(%s,%s,'public_html','blocked',%s,true,now())",(work_id,url,paused['reason']));return None
        previous_failure=c.execute("SELECT error FROM verification_reads WHERE url=%s AND status='failed' AND transport_version=%s ORDER BY id DESC LIMIT 1",(url,VERSION)).fetchone()
        if previous_failure:
            c.execute("INSERT INTO verification_reads(work_id,url,provider,status,error,cache_hit,finished_at) VALUES(%s,%s,'failure_cache','blocked',%s,true,now())",(work_id,url,'NO_CONDITION_CHANGE:'+previous_failure['error']));return None
        old=c.execute("SELECT v.*,r.context FROM verification_sources v JOIN verification_work r ON r.id=%s WHERE v.url=%s AND v.source_type<>'search_index_only' AND v.collected_at>now()-interval '24 hours' ORDER BY v.collected_at DESC LIMIT 1",(work_id,url)).fetchone()
        if old:
            c.execute("INSERT INTO verification_reads(work_id,url,source_id,provider,status,cache_hit,finished_at) VALUES(%s,%s,%s,'source_cache','obtained',true,now())",(work_id,url,old['id']));return old
        rid=c.execute("INSERT INTO verification_reads(work_id,url,provider,status) VALUES(%s,%s,'public_html','running') RETURNING id",(work_id,url)).fetchone()['id']
    try:
        try:
            title,content,soup=fetch(url)
        except Exception as initial:
            # No fallback after HTTP denial, login, CAPTCHA, or rate limiting.
            reason=type(initial).__name__+':'+str(initial)
            eligible=('No such file or directory' in reason or 'HTML_REQUIRED' in reason)
            if not eligible:raise
            with s.db() as c:
                c.execute("UPDATE verification_reads SET status='failed',error=%s,finished_at=now() WHERE id=%s",(reason[:240],rid))
                attempted=c.execute("SELECT 1 FROM verification_reads WHERE url=%s AND provider='public_browser_dom' AND status='failed' AND started_at>now()-interval '1 day'",(url,)).fetchone()
                if attempted:raise RuntimeError('PUBLIC_RENDERER_PREVIOUS_FAILURE_NO_CONDITION_CHANGE')
                rid=c.execute("INSERT INTO verification_reads(work_id,url,provider,status) VALUES(%s,%s,'public_browser_dom','running') RETURNING id",(work_id,url)).fetchone()['id']
            from public_browser import fetch as render_public
            title,content,soup=render_public(url)
        announced,proof=date_proof(soup,content)
        with s.db() as c:
            sid=source(c,url,rule.get('authority','public_pipeline_read'),title,content)
            c.execute("UPDATE verification_reads SET source_id=%s,status='obtained',finished_at=now() WHERE id=%s",(sid,rid))
        return {'id':sid,'url':url,'content':content,'title':title,'announcement_date':announced,'date_proof':proof}
    except Exception as e:
        error=type(e).__name__+':'+str(e)[:240]
        with s.db() as c:
            c.execute("UPDATE verification_reads SET status='failed',error=%s,finished_at=now() WHERE id=%s",(error,rid))
            if any(x in error for x in ('HTTP_403','HTTP_429','VERIFICATION_REQUIRED')):
                c.execute("INSERT INTO adapter_status(provider,enabled,status,reason) VALUES(%s,false,'access_restricted',%s) ON CONFLICT(provider) DO UPDATE SET enabled=false,reason=excluded.reason,checked_at=now()",('public_url:'+p.digest(url),error))
        return None

def register_event(c,event,query=None,rules=None,priority=50,context=None):
    if event['verification_status']=='VERIFIED':return None
    fields=event['fields'];essential={k:fields.get(k) for k in ('round','amount_text','currency','event_date_text','status','investors') if fields.get(k)}
    # Query grouping is not factual entity/event merging. Each linked claim is assessed separately.
    key=p.digest([VERSION,CHECKER_VERSION,compact(event['subject']),event['kind'],event['fields'],rules or []])
    query=query or '"'+event['subject']+'" '+('融资 官方' if event['kind']=='funding' else '公司 产品 官网')
    row=c.execute('''INSERT INTO verification_work(work_key,subject,kind,search_query,source_rules,priority,context)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(work_key) DO UPDATE SET priority=least(verification_work.priority,excluded.priority) RETURNING *''',
        (key,event['subject'],event['kind'],query,Jsonb(rules or []),priority,Jsonb(dict(context or {},field_checker_version=CHECKER_VERSION)))).fetchone()
    linked=c.execute('INSERT INTO verification_work_events(work_id,event_id,fields_hash) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING work_id',(row['id'],event['id'],facts_hash(event))).fetchone()
    if linked and row['status']=='succeeded':
        c.execute("UPDATE verification_work SET status='queued',context=context||%s WHERE id=%s",(Jsonb({'condition_changed':'new_raw_claim_linked_reuse_cached_sources'}),row['id']))
    return row['id']

def public_identity(c,event,source,rule,q,work_id):
    if not event.get('company_id') or authority(rule)<70:return False
    if not re.search(r'公司|有限公司|成立|企业|company|founded|startup',q,re.I):
        names=[event['subject'],*rule.get('aliases',[])]
        identity_segments=[seg.strip() for seg in source['content'].split('[非连续摘录分隔]') if any(compact(n) in compact(seg) for n in names) and re.search(r'公司|成立|企业|company|founded|startup',seg,re.I)]
        if not identity_segments:return False
        q=identity_segments[0]
    # Standard/legal names are observed strings, not a legal certification inferred from financing.
    standard=rule.get('standard_name') or event['subject'];legal=rule.get('legal_name')
    if legal and compact(legal) not in compact(source['content']):legal=None
    aliases=[a for a in rule.get('aliases',[]) if compact(a) in compact(q)]
    relation_pattern=r'([A-Za-z0-9\u4e00-\u9fff（）()·]{2,60}(?:有限责任公司|股份有限公司|有限公司))[（(](?:以下简称|下称|简称)[“\"]?([^”\")）\n]{2,45})[”\"]?[)）]'
    for match in re.finditer(relation_pattern,source['content']):
        legal_observed,alias_observed=match.groups()
        if any(compact(n)==compact(alias_observed) or compact(n) in compact(legal_observed) for n in [event['subject'],*rule.get('aliases',[])]):
            legal=legal_observed;aliases=list(dict.fromkeys([*aliases,alias_observed,legal_observed]));break
    if compact(standard) not in compact(q) and not aliases:return False
    pos=source['content'].find(q)
    if pos<0:return False
    sector=rule.get('sector');patterns={'AI for Science':r'材料|制药|药物|mRNA|生命科学','AI基础设施':r'基础设施|算力|推理|Infra','基础模型/AI应用':r'模型|AI音乐|人工智能','具身智能/机器人':r'机器人|具身|灵巧|丝杠|关节'}
    sector=sector if sector and re.search(patterns.get(sector,r'(?!)'),q,re.I) else None
    checked=c.execute('''INSERT INTO company_identity_checks(company_id,work_id,status,standard_name,legal_name,aliases,sector,source_id,quote,source_char_start,source_char_end)
       VALUES(%s,%s,'VERIFIED',%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
       (event['company_id'],work_id,standard,legal,Jsonb(aliases),sector,source['id'],q,pos,pos+len(q))).fetchone()
    from formal_hold import defer
    if defer(c,event['note_id'],'company_identity',event['company_id'],{'standard_name':standard,'legal_name':legal,'aliases':aliases,'sector':sector,'source_id':str(source['id']),'quote':q}):return bool(checked)
    old=c.execute('SELECT name,status,standard_name,identity_status,sector FROM companies WHERE id=%s',(event['company_id'],)).fetchone()
    if old['identity_status']!='VERIFIED':
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('company',%s,%s,%s,'public identity independently confirmed from actual reliable source; not registry certification or funding verification')",(str(event['company_id']),Jsonb(old),Jsonb({'identity_status':'VERIFIED','standard_name':standard,'source_id':str(source['id'])})))
    c.execute("UPDATE companies SET identity_status='VERIFIED',standard_name=%s,identity_source_id=%s,status=CASE WHEN status='candidate' THEN 'public_identity_verified' ELSE status END WHERE id=%s",(legal or standard,source['id'],event['company_id']))
    if sector and old['sector']!=sector:
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('company_sector',%s,%s,%s,'source-supported taxonomy classification; retain cited description')",(str(event['company_id']),Jsonb({'sector':old['sector']}),Jsonb({'sector':sector,'source_id':str(source['id']),'quote':q})))
        c.execute('UPDATE companies SET sector=%s WHERE id=%s',(sector,event['company_id']))
    # An alias needs an explicit name relationship, not merely two names somewhere on the page.
    canonical=event['company_id']
    body=compact(source['content']).replace('“','').replace('”','').replace('"','').replace('（','(').replace('）',')')
    alternatives=c.execute("SELECT id,name,verified_identity_key FROM companies WHERE id<>%s AND merged_into IS NULL AND status NOT IN ('extraction_rejected','non_company','identity_review_required')",(canonical,)).fetchall()
    own=c.execute('SELECT name,verified_identity_key FROM companies WHERE id=%s',(canonical,)).fetchone()
    for alt in alternatives:
        left=compact(own['name']).replace('（','(').replace('）',')');right=compact(alt['name']).replace('（','(').replace('）',')')
        a=source['content'].find(own['name']);b=source['content'].find(alt['name'])
        linked=any(re.search(re.escape(x)+r'\((?:以下简称|下称|简称)?'+re.escape(y)+r'\)',body) for x,y in ((left,right),(right,left)))
        for full,short in ((left,right),(right,left)):
            if full in body and '(' in full and full.endswith(')') and short in (full.split('(',1)[0],full.split('(',1)[1][:-1]):linked=True
        # Full legal names can include parenthetical cities before the explicit short-name declaration.
        if not linked or not left or not right:continue
        if own['verified_identity_key'] and alt['verified_identity_key'] and own['verified_identity_key']!=alt['verified_identity_key']:continue
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('company',%s,%s,%s,'explicit same-entity alias in reliable public source; preserve old ID and evidence')",(str(alt['id']),Jsonb({'name':alt['name'],'merged_into':None}),Jsonb({'merged_into':str(canonical),'source_id':str(source['id'])})))
        for table in ('candidate_entities','candidate_events','structured_claims','investment_events','technology_events'):
            c.execute('UPDATE '+table+' SET company_id=%s WHERE company_id=%s',(canonical,alt['id']))
        c.execute('INSERT INTO note_company_mentions(note_id,company_id,quote) SELECT note_id,%s,quote FROM note_company_mentions WHERE company_id=%s ON CONFLICT DO NOTHING',(canonical,alt['id']))
        c.execute('INSERT INTO company_aliases(company_id,alias,verified) VALUES(%s,%s,true) ON CONFLICT(company_id,alias) DO UPDATE SET verified=true',(canonical,alt['name']))
        c.execute("UPDATE companies SET merged_into=%s,status='merged' WHERE id=%s",(canonical,alt['id']))
    return bool(checked)

def assess_and_store(c,event,work,sources):
    existing=c.execute('SELECT * FROM event_verification_results WHERE event_id=%s AND work_id=%s AND fields_hash=%s',(event['id'],work['id'],facts_hash(event))).fetchone()
    if existing:return existing['status']
    merged={};identity=0;chosen_sources=[];per_source=[]
    for source,rule in sorted(sources,key=lambda x:-authority(x[1])):
        found=check_source(event,source,rule)
        if not found:continue
        checks,q=found;chosen_sources.append((source,rule,q));per_source.append((source,rule,q,checks));identity+=public_identity(c,event,source,rule,q,work['id'])
        for field,check in checks.items():
            current=merged.get(field)
            # Do not erase a supported field with a lower-authority absence. Conditional issuer disclosures win.
            if current is None or (check['status'].startswith('SUPPORTED') and not current['status'].startswith('SUPPORTED') and not (field=='status' and current['status']=='COMPLETION_UNCONFIRMED')):merged[field]=check
    conflicts=[k for k,v in merged.items() if v['status'].startswith('CONFLICT')]
    status_checks=[checks.get('status',{}) for _,rule,_,checks in per_source if authority(rule)>=75]
    if any(x.get('conflict') for x in status_checks) or (any(x.get('status')=='COMPLETION_UNCONFIRMED' for x in status_checks) and any(x.get('status')=='SUPPORTED' for x in status_checks)):
        conflicts.append('completed_claim_vs_ongoing_or_conditional_disclosure')
    missing=[k for k,val in event['fields'].items() if val not in (None,'',[]) and (k not in merged or merged[k]['status'] not in ('SUPPORTED','SUPPORTED_BOUND','NOT_ASSERTED'))]
    # A missing or relative date never becomes a fully verified event by omission.
    if event['kind']=='funding':
        for k in ('status','round','amount_text','currency','event_date_text','investors'):
            if not event['fields'].get(k) or k not in merged or not merged[k]['status'].startswith('SUPPORTED'):
                if k not in missing:missing.append(k)
    required=['subject']+(['status','round'] if event['kind']=='funding' and event['fields'].get('round') else ['status','amount_text'] if event['kind']=='funding' and event['fields'].get('amount_text') else ['status','missing_event_discriminator'] if event['kind']=='funding' else [])
    complete_sources=[(src,rule,q) for src,rule,q,checks in per_source if authority(rule)>=75 and all(k in checks and checks[k]['status'].startswith('SUPPORTED') for k in required)]
    # Never stitch amounts from one round to a different round's investor list.
    conditional=merged.get('status',{}).get('status')=='COMPLETION_UNCONFIRMED'
    prior_conflict=event['verification_status'] in ('CONFLICTED','EXTRACTION_ERROR')
    if prior_conflict:conflicts.append('prior_extraction_conflict_requires_resolution')
    # Identity evidence alone cannot substantiate a product, team, or technical milestone.
    core_status='VERIFIED' if event['kind']=='funding' and complete_sources and not conflicts and not conditional else 'UNVERIFIED'
    status='CONFLICTED' if conflicts else 'VERIFIED' if core_status=='VERIFIED' and not missing else 'PARTIALLY_VERIFIED' if any(v['status'].startswith('SUPPORTED') for v in merged.values()) else 'UNVERIFIED'
    sid_list=[str(src['id']) for src,_,_ in chosen_sources]
    result=c.execute('''INSERT INTO event_verification_results(event_id,work_id,fields_hash,status,core_status,field_results,source_ids,missing,conflicts)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',(event['id'],work['id'],facts_hash(event),status,core_status,Jsonb(merged),Jsonb(sid_list),Jsonb(missing),Jsonb(conflicts))).fetchone()['id']
    sources_by_id={str(src['id']):src for src,_,_ in chosen_sources}
    for field,check in merged.items():
        source=sources_by_id[check['source_id']];pos=source['content'].find(check['quote'])
        c.execute('''INSERT INTO event_field_checks(result_id,field,claimed_value,observed_value,status,source_id,quote,source_char_start,source_char_end)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(result,field,Jsonb(check['claimed']),Jsonb(check['observed']),check['status'],source['id'],check['quote'],pos,pos+len(check['quote'])))
    if event['verification_status']!=status:
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('candidate_event_verification',%s,%s,%s,'field-level reassessment on changed evidence or corrected rules; preserve every prior result')",(str(event['id']),Jsonb({'status':event['verification_status']}),Jsonb({'status':status,'result_id':result})))
        c.execute('UPDATE candidate_events SET verification_status=%s WHERE id=%s',(status,event['id']))
    if core_status!='VERIFIED' and event.get('formal_event_id'):
        # Missing fields in an older raw claim do not invalidate a later source-gated admission.
        # Actual new conflicting evidence still requires the formal event to be reviewed.
        admitted=c.execute('SELECT 1 FROM financing_admission_reviews WHERE event_id=%s LIMIT 1',(event['formal_event_id'],)).fetchone()
        if conflicts or not admitted:
            c.execute("UPDATE investment_events SET verification_status='partially_verified' WHERE id=%s AND verification_scope='public_disclosure_core_not_bank_settlement'",(event['formal_event_id'],))
    if core_status=='VERIFIED' and event['kind']=='funding':publish_disclosure(c,event,complete_sources,merged)
    return status

def publish_disclosure(c,event,sources,checks):
    from formal_hold import defer
    if defer(c,event['note_id'],'funding',event['id'],{'fields':event['fields'],'checks':checks,'source_ids':[str(x[0]['id']) for x in sources]}):return None
    if not event.get('company_id'):return None
    source,rule,quote=sources[0]
    fields=event['fields'];round_name=checks.get('round',{}).get('observed') if checks.get('round',{}).get('status')=='SUPPORTED' else None
    # Retain the original round wording; observed round signatures are identity keys, not display names.
    if round_name:round_name=fields.get('round')
    money=checks.get('amount_text',{}).get('observed') if checks.get('amount_text',{}).get('status','').startswith('SUPPORTED') else None
    supported_investors=checks.get('investors',{}).get('observed') or []
    if not isinstance(supported_investors,list):supported_investors=[]
    observed=checks.get('amount_text',{}).get('observed') or money
    anchor=p.digest(['verified-public-disclosure-v3',str(event['company_id']),round_signature(round_name),money_parts(observed),source['url'].rstrip('/')])
    c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(anchor,))
    old=c.execute('SELECT event_id id FROM financial_disclosure_anchors WHERE anchor=%s',(anchor,)).fetchone()
    # Upgrade the persisted candidate instead of adding a second copy of the same claim.
    existing=event.get('formal_event_id') or event.get('investment_event_id')
    event_id=old['id'] if old else existing or uuid.uuid4()
    previous=c.execute('SELECT * FROM investment_events WHERE id=%s',(event_id,)).fetchone()
    currency=checks.get('currency',{}).get('observed') if checks.get('currency',{}).get('status')=='SUPPORTED' else None
    if previous:
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('investment_event',%s,%s,%s,'upgrade raw candidate using actual field-level public disclosure evidence; publication date is not financing date')",(str(event_id),Jsonb(json.loads(json.dumps(previous,default=str))),Jsonb({'verification_status':'disclosure_verified','verification_scope':'public_disclosure_core_not_bank_settlement','source_id':str(source['id'])})))
        c.execute("UPDATE investment_events SET verification_status='disclosure_verified',verification_scope='public_disclosure_core_not_bank_settlement',round=%s,amount_text=%s,investors=%s,currency=%s,announcement_status='completion_claim' WHERE id=%s",(round_name,money,Jsonb(supported_investors),currency,event_id))
    else:
        c.execute("INSERT INTO investment_events(id,company_id,event_key,announcement_status,round,amount_text,currency,investors,verification_status,evidence_id,verification_scope,announcement_date) VALUES(%s,%s,%s,'completion_claim',%s,%s,%s,%s,'disclosure_verified',%s,'public_disclosure_core_not_bank_settlement',%s)",
          (event_id,event['company_id'],anchor,round_name,money,currency,Jsonb(supported_investors),event['evidence_id'],None))
    c.execute('INSERT INTO event_evidence(event_id,evidence_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(event_id,event['evidence_id']))
    c.execute('INSERT INTO financial_disclosure_anchors(anchor,event_id,company_id,source_id,round_signature,observed_amount) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(anchor,event_id,event['company_id'],source['id'],round_signature(round_name),Jsonb(money_parts(observed))))
    if existing and str(existing)!=str(event_id):
        c.execute("INSERT INTO pipeline_changes(entity_type,entity_id,old_value,new_value,reason) VALUES('investment_event_duplicate',%s,%s,%s,'same company, exact source disclosure, observed amount and round; retain old row and all original evidence')",(str(existing),Jsonb({'canonical':None}),Jsonb({'canonical':str(event_id)})))
        c.execute("UPDATE investment_events SET announcement_status=%s,verification_status='duplicate_candidate' WHERE id=%s AND verification_scope='raw_author_claim_not_verified'",('duplicate_of:'+str(event_id),existing))
    c.execute('UPDATE candidate_events SET formal_event_id=%s,investment_event_id=%s,event_group=%s WHERE id=%s',(event_id,event_id,'formal:'+str(event_id),event['id']))
    lead=c.execute('SELECT id FROM strict_lead_candidates WHERE note_id=%s AND kind=%s AND quote=%s LIMIT 1',(event['note_id'],event['kind'],event['quote'])).fetchone()
    if lead:
        c.execute('INSERT INTO lead_publications(candidate_id,company_id,investment_event_id,source_id) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(lead['id'],event['company_id'],event_id,source['id']))
        c.execute("UPDATE strict_lead_candidates SET status='admitted',verified_source_id=%s,verification=%s WHERE id=%s",(source['id'],Jsonb({'quote':quote,'source_id':str(source['id']),'verification_level':'public_disclosure_core_not_bank_settlement','field_checks':checks}),lead['id']))
        c.execute("UPDATE note_admission SET status='admitted',reason='融资公开披露核心字段核验通过；缺失字段和原文候选保留' WHERE note_id=%s",(event['note_id'],))
    return event_id

def run_one(work_id=None):
    with s.db() as c:
        c.execute("UPDATE verification_work SET status='queued',error='LEASE_EXPIRED_RESUME' WHERE status='running' AND lease_until<now()")
        work=c.execute("SELECT * FROM verification_work WHERE status='queued' AND (%s::bigint IS NULL OR id=%s) ORDER BY priority,id FOR UPDATE SKIP LOCKED LIMIT 1",(work_id,work_id)).fetchone()
        if not work:return None
        c.execute("UPDATE verification_work SET status='running',attempts=attempts+1,started_at=now(),lease_until=now()+interval '10 minutes' WHERE id=%s",(work['id'],))
    try:
        rules=work['source_rules'];sources=[];search_error=None
        if not rules:
            from pipeline_verify import search
            try:
                with s.db() as c:cached=c.execute("SELECT * FROM verification_searches WHERE query_key=%s AND provider='bing_rss' AND at>now()-interval '24 hours' ORDER BY id DESC LIMIT 1",(search_cache_key(work['search_query']),)).fetchone()
                if cached:
                    rows=cached['results'] if isinstance(cached['results'],list) else [];search_error=cached['error']
                    with s.db() as c:c.execute('UPDATE verification_work SET context=context||%s WHERE id=%s',(Jsonb({'search_cache_id':cached['id'],'new_network_search':False}),work['id']))
                else:
                    url,rows=search(work['search_query'])
                    rows=[r for r in rows if compact(work['subject']) in compact((r.get('title') or '')+' '+(r.get('snippet') or ''))]
                    with s.db() as c:c.execute("INSERT INTO verification_searches(query_key,search_query,provider,results,network_executed) VALUES(%s,%s,'bing_rss',%s,true)",(search_cache_key(work['search_query']),work['search_query'],Jsonb(rows)))
                rules=[{'url':r['url'],'authority':'unreviewed_search_result','aliases':[work['subject']]} for r in rows[:2]]
            except Exception as e:
                search_error=type(e).__name__+':'+str(e)[:200]
                with s.db() as c:c.execute("INSERT INTO verification_searches(query_key,search_query,provider,error,network_executed) VALUES(%s,%s,'bing_rss',%s,true)",(search_cache_key(work['search_query']),work['search_query'],type(e).__name__+':'+str(e)[:200]))
        for rule in rules:
            src=read_source(work['id'],rule)
            if src:sources.append((src,rule))
        with s.db() as c:
            events=c.execute('''SELECT ce.*,e.quote FROM verification_work_events l JOIN candidate_events ce ON ce.id=l.event_id JOIN evidence_records e ON e.id=ce.evidence_id WHERE l.work_id=%s''',(work['id'],)).fetchall()
            statuses=[assess_and_store(c,event,work,sources) for event in events]
            outcome='VERIFIED' if statuses and all(x=='VERIFIED' for x in statuses) else 'PARTIALLY_VERIFIED' if any(x in ('VERIFIED','PARTIALLY_VERIFIED') for x in statuses) else 'CONFLICTED' if 'CONFLICTED' in statuses else 'UNVERIFIED'
            failures=c.execute("SELECT error FROM verification_reads WHERE work_id=%s AND error IS NOT NULL",(work['id'],)).fetchall()
            error=search_error or '; '.join(x['error'] for x in failures)[:700] or None
            c.execute("UPDATE verification_work SET status='succeeded',conclusion=%s,finished_at=now(),lease_until=NULL,error=%s WHERE id=%s",(outcome,error,work['id']))
            return {'work_id':work['id'],'subject':work['subject'],'status':'succeeded','conclusion':outcome,'linked_events':len(events),'sources_read':len(sources)}
    except Exception as e:
        with s.db() as c:c.execute("UPDATE verification_work SET status='failed',error=%s,finished_at=now(),lease_until=NULL WHERE id=%s",(type(e).__name__+':'+str(e)[:400],work['id']))
        return {'work_id':work['id'],'status':'failed','error':type(e).__name__+':'+str(e)[:400]}
