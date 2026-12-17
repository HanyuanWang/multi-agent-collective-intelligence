"""Idempotent admission of reviewed founders into the existing shared registry.

This module accepts an explicit evidence review, never raw model search output.
Shared-master creation commits first. A deterministic operation key permits retry
if the research transaction fails; no finance event or source paper is copied.
"""
import hashlib,json,uuid
from datetime import datetime,timezone
from urllib.parse import urlparse
from psycopg.types.json import Jsonb

VERSION='weekly-founder-admission-v1'

def validate_review(review,fact):
    required=('author_id','fact_id','evidence_id','source_url','source_sha256','quote',
              'company_name','role','reviewed_at','reviewer','identity_reason','relationship_reason')
    if any(not review.get(k) for k in required):raise ValueError('Incomplete founder review')
    if review['role'] not in {'FOUNDER','COFOUNDER'}:raise ValueError('Only founders may be admitted')
    if fact['identity_status']!='confirmed':raise ValueError('Author identity is unresolved')
    for key in ('author_id','fact_id','evidence_id'):
        if str(fact[key])!=str(review[key]):raise ValueError('Review identity changed: '+key)
    if fact['source_review_status']=='rejected':raise ValueError('Rejected source')
    if fact['source_url']!=review['source_url'] or fact['source_sha256']!=review['source_sha256']:
        raise ValueError('Reviewed source changed')
    if not review['quote'].strip() or review['quote'] not in fact['snapshot_text']:
        raise ValueError('Founder quote absent from saved source')
    if hashlib.sha256(fact['snapshot_text'].encode()).hexdigest()!=fact['source_sha256']:
        raise ValueError('Source snapshot hash mismatch')
    if not review.get('person_confirmed') or not review.get('company_confirmed') or not review.get('relationship_confirmed'):
        raise ValueError('Explicit identity, company and relationship review required')
    website=review.get('official_website')
    if website:
        parsed=urlparse(website)
        if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username:
            raise ValueError('Invalid official website')
        if not review.get('website_source_url') or not review.get('website_evidence_quote'):
            raise ValueError('Website identity evidence required')
    return review

def _fact(c,review,lock=False):
    row=c.execute('''SELECT f.*,a.identity_status,e.source_url,e.quote,e.snapshot_text,
     e.source_sha256,e.source_review_status FROM author_facts f
     JOIN author_profiles a USING(author_id) JOIN author_evidence e USING(evidence_id)
     WHERE f.fact_id=%s'''+(' FOR UPDATE OF f,e' if lock else ''),(review['fact_id'],)).fetchone()
    if not row:raise ValueError('Source fact does not exist')
    validate_review(review,row)
    return row

def save_reviewed_company(connection,shared_connection,review):
    with connection() as c:
        c.execute("SET LOCAL statement_timeout='5s'")
        _fact(c,review)
    operation=str(uuid.uuid5(uuid.NAMESPACE_URL,'weekly-founder:'+str(review['fact_id'])))
    website=review.get('official_website');domain=(urlparse(website).hostname or '').removeprefix('www.') if website else None
    canonical_key='domain:'+domain if domain else 'name:'+review['company_name'].casefold().strip()
    proposed=review.get('company_id') or str(uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:weekly-company:'+canonical_key))
    with shared_connection() as c:
        c.execute("SET LOCAL statement_timeout='8s'")
        c.execute("SELECT pg_advisory_xact_lock(hashtext('research-startup-shared-registration'))")
        matches=c.execute('''SELECT id,name,legal_name,website,details FROM public.companies
          WHERE id=%s OR lower(name)=lower(%s) OR
          (%s::text IS NOT NULL AND lower(regexp_replace(regexp_replace(coalesce(website,''),'^https?://(www[.])?','','i'),'/.*$',''))=%s)
          LIMIT 3''',(proposed,review['company_name'],domain,domain)).fetchall()
        if len(matches)>1:raise ValueError('Conflicting canonical companies require identity review')
        created=False
        if matches:
            master=matches[0];cid=master['id']
            existing_domain=(urlparse(master.get('website') or '').hostname or '').removeprefix('www.')
            if not (domain and domain==existing_domain) and review.get('company_id')!=cid:
                raise ValueError('Name-only company match requires an explicit canonical ID review')
        else:
            cid=proposed;created=True
            details={'research_startup_origin':True,'weekly_registration_operation':operation,
                     'identity':{'source_url':review['source_url'],'quote':review['quote'],
                     'author_id':str(review['author_id']),'reviewed_at':review['reviewed_at']},
                     'website_identity':{'source_url':review.get('website_source_url'),'quote':review.get('website_evidence_quote')},
                     'registration_scope':'official disclosed company; no registry number asserted'}
            c.execute('''INSERT INTO public.companies(id,name,legal_name,website,details)
              VALUES(%s,%s,%s,%s,%s)''',(cid,review['company_name'],review.get('legal_name'),website,Jsonb(details)))
            master={'id':cid,'details':details}
        created_by_operation=(master.get('details') or {}).get('weekly_registration_operation')==operation
    with connection() as c:
        c.execute("SET LOCAL statement_timeout='8s'")
        fact=_fact(c,review,True)
        existing=c.execute('SELECT * FROM scholar_company_relationships WHERE source_fact_id=%s FOR UPDATE',(review['fact_id'],)).fetchone()
        if existing and existing['verification_status']=='confirmed' and existing['company_id']!=cid:
            raise ValueError('Existing confirmed company differs; explicit conflict review required')
        c.execute('''INSERT INTO research_company_registry_links(company_id,registry_namespace,registry_record_id,identity_evidence,verification_status)
          VALUES(%s,'public.companies',%s,%s,'confirmed') ON CONFLICT(company_id) DO NOTHING''',(cid,cid,Jsonb(review)))
        link=c.execute('SELECT * FROM research_company_registry_links WHERE company_id=%s',(cid,)).fetchone()
        if link['verification_status']!='confirmed' or link['registry_namespace']!='public.companies' or link['registry_record_id']!=cid:
            raise ValueError('Conflicting registry crosswalk')
        rid=existing['relationship_id'] if existing else uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:startup-relationship:'+str(review['fact_id']))
        value={**fact['value'],'name':review['company_name'],'company_id':cid,'official_website':website,
               'relationship_type':'CONFIRMED_COFOUNDER' if review['role']=='COFOUNDER' else 'CONFIRMED_FOUNDER',
               'note':review['relationship_reason'],'related_products':review.get('related_products',[]),
               'product_source_url':review.get('product_source_url')}
        details={'company_name':review['company_name'],'original_value':value,'review':review,'weekly_registration_operation':operation}
        c.execute("UPDATE author_evidence SET source_review_status='reviewed' WHERE evidence_id=%s",(review['evidence_id'],))
        c.execute("UPDATE author_facts SET value=%s,verification_status='verified',updated_at=now() WHERE fact_id=%s AND value IS DISTINCT FROM %s",(Jsonb(value),review['fact_id'],Jsonb(value)))
        c.execute('''INSERT INTO scholar_company_relationships(relationship_id,author_id,company_id,source_fact_id,relationship_type,startup_status,
          relationship_evidence,evidence_id,evidence_url,verification_status,verified_at,details)
          VALUES(%s,%s,%s,%s,%s,'FOUNDER_CONFIRMED',%s,%s,%s,'confirmed',%s,%s)
          ON CONFLICT(source_fact_id) DO UPDATE SET company_id=excluded.company_id,relationship_type=excluded.relationship_type,
          startup_status=excluded.startup_status,relationship_evidence=excluded.relationship_evidence,evidence_id=excluded.evidence_id,
          evidence_url=excluded.evidence_url,verification_status=excluded.verification_status,verified_at=excluded.verified_at,
          details=excluded.details,updated_at=now()
          WHERE scholar_company_relationships.details IS DISTINCT FROM excluded.details OR scholar_company_relationships.verification_status<>'confirmed' ''',
          (rid,review['author_id'],cid,review['fact_id'],review['role'],review['quote'],review['evidence_id'],review['source_url'],review['reviewed_at'],Jsonb(details)))
        sector=review.get('sector')
        if sector:
            from rt_agent.startup_sectors import validate_review as validate_sector, persist_profile_review, PROFILE_VERSION
            evidence=c.execute('SELECT * FROM author_evidence WHERE evidence_id=%s',(sector['evidence_id'],)).fetchone()
            checked=validate_sector(sector,evidence)
            if checked['taxonomy_version']==PROFILE_VERSION:
                persist_profile_review(c,cid,checked,evidence)
            else:
                old=c.execute('SELECT * FROM company_sector_classifications WHERE company_id=%s',(cid,)).fetchone()
                if old and old['classification_status']=='confirmed' and old['primary_sector']!=checked['primary_sector']:
                    raise ValueError('Existing confirmed sector differs')
                c.execute('''INSERT INTO company_sector_classifications(company_id,primary_sector,classification_status,technology_tags,rationale,
                  evidence_id,source_url,evidence_quote,taxonomy_version) VALUES(%s,%s,'confirmed',%s,%s,%s,%s,%s,%s)
                  ON CONFLICT(company_id) DO NOTHING''',(cid,checked['primary_sector'],checked['technology_tags'],checked['rationale'],
                  checked['evidence_id'],checked['source_url'],checked['evidence_quote'],checked['taxonomy_version']))
        else:
            c.execute("INSERT INTO company_sector_classifications(company_id,classification_status,taxonomy_version) VALUES(%s,'PRIMARY_SECTOR_PENDING','pending') ON CONFLICT(company_id) DO NOTHING",(cid,))
        if review.get('core_product'):
            if not sector or review['core_product'] not in sector['evidence_quote']:
                raise ValueError('Product description must appear in its saved source excerpt')
            product={'value':review['core_product'],'source_url':sector['source_url'],
                     'verification_status':'company_self_report','collected_at':review['reviewed_at'],
                     'evidence_id':sector['evidence_id'],'source_scope':'official website search excerpt',
                     'note':'企业公开披露的产品方向；未独立验证性能、客户或销售情况。'}
            c.execute('''INSERT INTO company_technology_profiles(company_id,core_product) VALUES(%s,%s)
              ON CONFLICT(company_id) DO UPDATE SET core_product=excluded.core_product,updated_at=now()
              WHERE company_technology_profiles.core_product IS NULL''',(cid,Jsonb(product)))
        source_hash=hashlib.sha256(json.dumps(review,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        c.execute('''INSERT INTO scholar_startup_verification_logs(source_fact_id,relationship_id,rule_version,source_hash,decision,reasons)
          VALUES(%s,%s,%s,%s,'FOUNDER_CONFIRMED',%s) ON CONFLICT(source_fact_id,rule_version,source_hash) DO NOTHING''',
          (review['fact_id'],rid,VERSION,source_hash,Jsonb([review['identity_reason'],review['relationship_reason']])))
        c.execute('''INSERT INTO author_refresh_queue(author_id) VALUES(%s) ON CONFLICT(author_id) DO UPDATE SET
          revision=author_refresh_queue.revision+1,status=CASE WHEN author_refresh_queue.status='running' THEN 'running' ELSE 'pending' END,
          due_at=now(),updated_at=now()''',(review['author_id'],))
    return {'status':'linked','company_ids':[cid],'relationship_evidence_ids':[review['evidence_id']],
            'created_company_ids':[cid] if created_by_operation else [],'updated_company_ids':[] if created_by_operation else [cid],
            'master_inserted_now':created,'relationship_id':str(rid),'saved_at':datetime.now(timezone.utc).isoformat()}


