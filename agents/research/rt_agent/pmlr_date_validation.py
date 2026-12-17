"""Verify cached PMLR primary publication dates; never invent submission dates.

Dry runs inspect only source/date fields and exact publisher-page membership.
Applying a reviewed immutable plan changes only index status and date evidence,
after retaining a complete gzip backup of the affected index rows.
"""
import gzip,hashlib,html,io,json,os,re,uuid
from collections import Counter
from datetime import date,datetime,timezone
from functools import lru_cache
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import urljoin,urlsplit,urlunsplit
from bs4 import BeautifulSoup,SoupStrainer
from psycopg.types.json import Jsonb
from . import acquisition,store

RAW_ROOT=store.ROOT/'data/raw'
WEAK=('unverified_source_claim','unverified_official_publication_date','unknown_date')
START=date(2024,11,3);END=date(2026,11,2)
MAX_ROWS=10000
VERSION='pmlr-primary-publication-cache-1'


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def _paper_url(value):
    parts=urlsplit(str(value));host=(parts.hostname or '').lower()
    if parts.scheme not in ('http','https') or host!='proceedings.mlr.press' or parts.username or parts.password:
        raise ValueError('not_official_pmlr_url')
    return urlunsplit(('https',host,parts.path,'',''))


@lru_cache(maxsize=128)
def _read_volume(path,expected_sha,size,mtime_ns,volume_url):
    raw=stored_path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected_sha:raise ValueError('cached_volume_digest_mismatch')
    soup=BeautifulSoup(raw,'lxml',parse_only=SoupStrainer(['meta','a','title']))
    description=soup.select_one('meta[name="description"]')
    description=description.get('content','') if description else ''
    match=re.search(r'Published as Volume\s+(\d+).*?\bon\s+(\d{1,2})\s+([A-Za-z]+)\s+(20\d{2})',description,re.I)
    if not match:raise ValueError('no_explicit_primary_online_publication_day')
    volume=re.fullmatch(r'/v(\d+)/',urlsplit(volume_url).path)
    if not volume or match[1]!=volume[1]:raise ValueError('primary_header_volume_mismatch')
    try:published=datetime.strptime(' '.join(match.group(i) for i in (2,3,4)),'%d %B %Y').date().isoformat()
    except ValueError:raise ValueError('invalid_primary_publication_day')
    links={}
    for ordinal,anchor in enumerate(soup.find_all('a',href=True),1):
        href=html.unescape(anchor['href'])
        try:target=_paper_url(urljoin(volume_url,href))
        except ValueError:continue
        if anchor.get_text(' ',strip=True)=='abs' and re.fullmatch(r'/v'+re.escape(volume[1])+r'/[^/]+\.html',urlsplit(target).path):
            links.setdefault(target,{'type':'html','selector':'a[href="'+anchor['href']+'"]',
              'anchor_href':anchor['href'],'anchor_ordinal':ordinal,'anchor_text':anchor.get_text(' ',strip=True)[:200]})
    return {'source_url':volume_url,'raw_path':path,'raw_sha256':expected_sha,'raw_bytes':len(raw),
      'publication_date':published,'quote':match[0],'description':description,
      'locator':{'type':'html','selector':'meta[name="description"]','attribute':'content'},
      'paper_links':links,'paper_link_count':len(links)}


def volume_evidence(evidence):
    if not isinstance(evidence,dict):raise ValueError('missing_primary_publication_evidence')
    volume_url=_paper_url(evidence.get('url') or evidence.get('source_url'))
    if not re.fullmatch(r'/v\d+/',urlsplit(volume_url).path):raise ValueError('not_official_volume_url')
    path=stored_path(evidence.get('raw_path') or '').resolve();root=RAW_ROOT.resolve()
    if not (path.is_relative_to(root) or acquisition.allowed_raw_path(path)) or not path.is_file():raise ValueError('cached_primary_volume_missing_or_outside_raw_root')
    expected=evidence.get('raw_sha256')
    if not isinstance(expected,str) or not re.fullmatch('[a-f0-9]{64}',expected):raise ValueError('missing_primary_raw_digest')
    stat=path.stat();result=_read_volume(str(path),expected,stat.st_size,stat.st_mtime_ns,volume_url)
    if evidence.get('online_publication_date')!=result['publication_date']:raise ValueError('claimed_primary_day_differs_from_cached_header')
    if evidence.get('publication_evidence')!=result['quote']:raise ValueError('claimed_primary_quote_differs_from_cached_header')
    return result


def validate(row):
    """Date-only decision from immutable source evidence and an existing day claim."""
    try:
        meta=row['selected_metadata'];state=row['index_state'];url=_paper_url(row['canonical_url'])
        if state['submission_date_status'] not in WEAK:raise ValueError('existing_verified_or_conflicting_status_preserved')
        if meta.get('metadata_source')!='pmlr':raise ValueError('not_pmlr_metadata')
        if meta.get('publication_date_precision')!='day' or state.get('date_precision')!='day':raise ValueError('coarse_or_unknown_precision_preserved')
        if meta.get('publication_date_basis')!='official_volume_online_publication_date':raise ValueError('bibliographic_or_conference_date_is_not_online_publication_proof')
        if state.get('first_submitted_at') is not None:raise ValueError('existing_first_submission_not_overridden')
        if state.get('date_basis')!='official_publication_date':raise ValueError('different_index_date_basis_requires_separate_review')
        source=volume_evidence(meta.get('publication_date_evidence'));published=source['publication_date']
        if meta.get('publication_date')!=published or str(state.get('publication_date'))!=published or str(state.get('index_date'))!=published:
            raise ValueError('existing_metadata_or_index_day_differs_from_primary_header')
        if not START<=date.fromisoformat(published)<=END or state.get('target_membership')!='in_target':raise ValueError('outside_requested_target_scope')
        if url not in source['paper_links']:raise ValueError('paper_not_listed_in_cached_official_volume')
        if not row.get('current_metadata_version') or not row.get('metadata_hash'):raise ValueError('source_metadata_version_receipt_missing')
        proof={'source_url':source['source_url'],'raw_sha256':source['raw_sha256'],'raw_path':source['raw_path'],
          'quote':source['quote'],'locator':source['locator'],'basis':'official_publication_date',
          'date_basis':'official_publication_date','publication_date':published,'precision':'day',
          'paper_url':url,'paper_membership_locator':source['paper_links'][url],
          'metadata_version_id':row['current_metadata_version'],'metadata_hash':row['metadata_hash'],
          'metadata_version_label':row.get('version_label'),'validator_version':VERSION,
          'scope_boundary':'Official whole-volume online publication day; not arXiv first submission, paper version date, or an independently reproduced result.'}
        claim={'canonical_url':row['canonical_url'],'current_metadata_version':row['current_metadata_version'],
          'metadata_hash':row['metadata_hash'],'selected_metadata':meta}
        return {'accepted':True,'candidate_id':state['candidate_id'],'candidate_key':row['candidate_key'],
          'canonical_url':url,'claim_sha256':digest(claim),'proof':proof}
    except (ValueError,KeyError,TypeError,OSError) as exc:
        return {'accepted':False,'candidate_id':row.get('index_state',{}).get('candidate_id'),'reason':str(exc)}


def normalization_decision(candidate,version,previous=None):
    """Validate fresh PMLR date claims and retain independently valid old proof.

This returns an effective publication claim, not a candidate metadata rewrite.
An explicit day conflicting with a previously verified day stays a conflict.
"""
    previous=previous or {};meta=candidate.get('metadata') or {};url=candidate.get('url')
    old_status=previous.get('submission_date_status');old_proof=previous.get('submission_date_evidence') or {}
    if old_status in ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history',
                      'verified_official_publication_interval','date_conflict_needs_review'):
        old_day=previous.get('index_date') or previous.get('first_submitted_at') or previous.get('publication_date') or previous.get('date_lower_bound')
        effective=dict(meta,publication_date=str(old_day) if old_day else None,
          publication_date_precision=previous.get('date_precision'))
        return {'status':old_status,'evidence':old_proof,'effective_metadata':effective,'preserve_previous_date':True}
    def check(claim):
        published=claim.get('publication_date')
        return validate({'candidate_key':'normalization-context','canonical_url':url,
          'current_metadata_version':version.get('id'),'metadata_hash':version.get('metadata_hash'),
          'version_label':version.get('version_label'),'selected_metadata':claim,
          'index_state':{'candidate_id':previous.get('candidate_id'),'submission_date_status':'unverified_official_publication_date',
            'first_submitted_at':None,'publication_date':published,'index_date':published,
            'date_basis':'official_publication_date','date_precision':claim.get('publication_date_precision'),
            'target_membership':'in_target' if published and str(START)<=str(published)<=str(END) else 'out_of_target'}})
    decision=check(meta)
    if old_status=='verified_official_publication' and previous.get('publication_date'):
        old_day=str(previous['publication_date']);new_day=meta.get('publication_date')
        old_source=old_proof.get('source_evidence')
        if not isinstance(old_source,dict):
            old_source={'url':old_proof.get('source_url'),'raw_path':old_proof.get('raw_path'),
              'raw_sha256':old_proof.get('raw_sha256'),'online_publication_date':old_proof.get('publication_date'),
              'publication_evidence':old_proof.get('quote')}
        old_meta=dict(meta,publication_date=old_day,publication_date_precision='day',
          publication_date_basis='official_volume_online_publication_date',publication_date_evidence=old_source)
        prior=check(old_meta)
        if new_day and str(new_day)!=old_day:
            return {'status':'date_conflict_needs_review','preserve_previous_date':True,'effective_metadata':old_meta,
              'evidence':{'source_url':old_proof.get('source_url'),'basis':'conflicting_publisher_publication_date_claims',
                'prior':old_proof,'incoming':decision,'prior_date':old_day,'incoming_date':new_day}}
        if not decision['accepted'] and prior['accepted']:
            return {'status':old_status,'evidence':old_proof,'effective_metadata':old_meta,'preserve_previous_date':True}
    if decision['accepted']:
        return {'status':'verified_official_publication','evidence':dict(decision['proof'],verification_performed_at=store.timestamp()),
          'effective_metadata':meta,'preserve_previous_date':False}
    return {'status':'unverified_official_publication_date','effective_metadata':meta,'preserve_previous_date':False,
      'evidence':{'source_url':url,'basis':'publisher_claim_not_primary_online_publication_verified',
        'reason':decision['reason'],'original_publication_evidence':meta.get('publication_date_evidence')}}


def rows(conn,ids=None,lock=False):
    sql='''SELECT s.*,c.candidate_key,c.canonical_url,c.current_metadata_version,
      v.metadata_hash,v.version_label,v.source_url AS version_source_url,
      jsonb_build_object('metadata_source',c.metadata->'metadata_source','publication_date',c.metadata->'publication_date',
        'publication_date_precision',c.metadata->'publication_date_precision','publication_date_basis',c.metadata->'publication_date_basis',
        'publication_date_evidence',c.metadata->'publication_date_evidence','citation_issued_date',c.metadata->'citation_issued_date',
        'raw_sha256',c.metadata->'raw_sha256','raw_path',c.metadata->'raw_path','source_url',c.metadata->'source_url') selected_metadata
      FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
      LEFT JOIN candidate_versions v ON v.id=c.current_metadata_version
      WHERE c.kind='paper' AND lower(c.canonical_url) LIKE 'https://proceedings.mlr.press/%%'
        AND c.metadata->>'metadata_source'='pmlr' AND s.target_membership='in_target'
        AND s.submission_date_status=ANY(%s)'''
    args=[list(WEAK)]
    if ids is not None:sql+=' AND c.id=ANY(%s)';args.append(ids)
    sql+=' ORDER BY s.candidate_id LIMIT %s';args.append(MAX_ROWS+1)
    if lock:sql+=' FOR UPDATE OF s,c SKIP LOCKED'
    data=conn.execute(sql,args).fetchall()
    if len(data)>MAX_ROWS:raise ValueError('bounded_backfill_limit_exceeded')
    source_fields={'candidate_key','canonical_url','current_metadata_version','metadata_hash','version_label','version_source_url','selected_metadata'}
    return [{**{k:v for k,v in item.items() if k in source_fields},'index_state':{k:v for k,v in item.items() if k not in source_fields}} for item in data]


def _new_json(prefix,value):
    path=store.ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    with path.open('xb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
    return path,hashlib.sha256(raw).hexdigest()


def dry_run():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY');conn.execute("SET LOCAL statement_timeout='15s'")
        source_rows=rows(conn)
    accepted=[];rejected=[];volumes={};states=Counter()
    for row in source_rows:
        state=row['index_state'];states[(state['submission_date_status'],state.get('date_basis'),state.get('date_precision'))]+=1
        decision=validate(row)
        if decision['accepted']:
            accepted.append(decision);proof=decision['proof'];url=proof['source_url']
            if url not in volumes:
                volume=volume_evidence(row['selected_metadata']['publication_date_evidence'])
                volumes[url]={k:v for k,v in volume.items() if k!='paper_links'};volumes[url]['validated_paper_count']=0
            volumes[url]['validated_paper_count']+=1
        else:rejected.append(decision)
    report={'schema_version':VERSION,'checked_at':store.timestamp(),'dry_run':True,'read_only':True,'network_requests':0,
      'target_start':str(START),'target_end':str(END),'source_rows':len(source_rows),'accepted_count':len(accepted),
      'rejected_count':len(rejected),'reason_counts':dict(Counter(row['reason'] for row in rejected)),
      'date_state_counts':[{'status':key[0],'basis':key[1],'precision':key[2],'count':count} for key,count in states.items()],
      'verified_volume_count':len(volumes),'verified_volumes':list(volumes.values()),'accepted_records':accepted,'rejected_records':rejected,
      'sample_records':[{**decision,'original_index_state':row['index_state'],'metadata_date_claims':row['selected_metadata'],
        'version_label':row['version_label'],'version_source_url':row['version_source_url']} for row in
        ([source_rows[i] for i in sorted({0,len(source_rows)//4,len(source_rows)//2,3*len(source_rows)//4,len(source_rows)-1})] if source_rows else [])
        for decision in [validate(row)]],
      'original_dates_preserved':True,'scope_boundary':'Cached primary publisher header and exact paper anchor membership only. No arXiv submission or version history is invented. Legacy index defaults do not prove or disprove the original publisher date.'}
    path,sha=_new_json('pmlr-publication-date-dry-run',report)
    return {'record':str(path),'sha256':sha,'source_rows':len(source_rows),'accepted_count':len(accepted),
      'rejected_count':len(rejected),'verified_volume_count':len(volumes),'reason_counts':report['reason_counts']}


def _backup(source_rows,plan_path,plan_sha):
    directory=store.ROOT/'data/acceptance/pmlr-date-backups';directory.mkdir(parents=True,exist_ok=True)
    path=directory/('before-publication-proof-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json.gz')
    document={'schema_version':VERSION,'created_at':store.timestamp(),'plan_path':str(plan_path),'plan_sha256':plan_sha,
      'source_rows':source_rows,'allowed_changes':['paper_index_state.submission_date_status','paper_index_state.submission_date_evidence']}
    with path.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw,mode='wb',compresslevel=1,mtime=0) as compressed:
            text=io.TextIOWrapper(compressed,encoding='utf-8');json.dump(document,text,ensure_ascii=False,default=str);text.flush();text.detach()
        raw.flush();os.fsync(raw.fileno())
    sha=hashlib.sha256(path.read_bytes()).hexdigest()
    with gzip.open(path,'rb') as stream:
        for _ in iter(lambda:stream.read(1048576),b''):pass
    return {'path':str(path),'sha256':sha,'bytes':path.stat().st_size,'rows':len(source_rows)}


def apply_plan(path,expected_sha):
    path=stored_path(path).resolve();directory=(store.ROOT/'data/acceptance').resolve()
    if not path.is_relative_to(directory):raise ValueError('plan_outside_acceptance_directory')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected_sha:raise ValueError('reviewed_plan_digest_mismatch')
    plan=json.loads(raw)
    if plan.get('schema_version')!=VERSION or not plan.get('dry_run') or plan.get('target_start')!=str(START) or plan.get('target_end')!=str(END):raise ValueError('wrong_reviewed_plan_scope')
    decisions=plan.get('accepted_records') or [];planned={row['candidate_id']:row for row in decisions}
    if not decisions or len(planned)!=len(decisions) or len(decisions)>MAX_ROWS:raise ValueError('invalid_bounded_plan_id_set')
    result={'checked_at':store.timestamp(),'plan_path':str(path),'plan_sha256':expected_sha,'planned':len(planned),'changed':0,'backup':None,'skipped':{}}
    with store.connection() as conn:
        conn.execute("SET LOCAL lock_timeout='2s'");conn.execute("SET LOCAL statement_timeout='30s'")
        lock=conn.execute('SELECT pg_try_advisory_xact_lock(1879002042) acquired').fetchone()
        if not lock['acquired']:raise RuntimeError('another_publication_verification_is_active')
        source_rows=rows(conn,list(planned),True);eligible=[];proofs=[];skip=Counter()
        skip['already_verified_changed_missing_or_locked']=len(planned)-len(source_rows)
        for row in source_rows:
            decision=validate(row);qid=row['index_state']['candidate_id']
            if not decision['accepted']:skip[decision['reason']]+=1;continue
            if decision['claim_sha256']!=planned[qid]['claim_sha256']:skip['metadata_claim_changed_after_review']+=1;continue
            proof=dict(decision['proof'],verification_performed_at=store.timestamp(),reviewed_plan_sha256=expected_sha)
            eligible.append(row);proofs.append((qid,proof))
        result['skipped']=dict(skip)
        if eligible:
            result['backup']=_backup(eligible,path,expected_sha)
            conn.execute('CREATE TEMP TABLE pmlr_verified_date_stage(candidate_id text PRIMARY KEY,evidence jsonb NOT NULL) ON COMMIT DROP')
            with conn.cursor().copy('COPY pmlr_verified_date_stage(candidate_id,evidence) FROM STDIN') as copy:
                copy.set_types(['text','jsonb'])
                for qid,proof in proofs:copy.write_row((qid,Jsonb(proof)))
            changed=conn.execute('''UPDATE paper_index_state s SET submission_date_status='verified_official_publication',
              submission_date_evidence=p.evidence FROM pmlr_verified_date_stage p WHERE s.candidate_id=p.candidate_id
              AND s.submission_date_status=ANY(%s) RETURNING s.*''',(list(WEAK),)).fetchall()
            before={row['index_state']['candidate_id']:row['index_state'] for row in eligible};after={row['candidate_id']:row for row in changed}
            if set(before)!=set(after):raise RuntimeError('locked_index_row_set_changed_update_rolled_back')
            for qid,old in before.items():
                if any(old[key]!=after[qid][key] for key in old if key not in ('submission_date_status','submission_date_evidence')):
                    raise RuntimeError('non_evidence_index_field_changed_update_rolled_back')
            result['changed']=len(changed)
    receipt,sha=_new_json('pmlr-publication-date-application',result)
    return {'record':str(receipt),'sha256':sha,**result}
