"""Versioned fulltext processing and conservative dual-track delivery accounting."""
import json
from psycopg.types.json import Jsonb
import wi_db as db

STARTUP_FIELDS=('legal_name','aliases','founded_at','industry','business','product','team_member',
 'team_background','team_size','funding_event','valuation_disclosure','commercial_relationship',
 'customer','pilot','intention','order','delivery','revenue_disclosure','research_disclosure','patent','people_change')
INDUSTRY_FIELDS=('industry_definition','supply_chain','technology_route','technology_principle',
 'technology_maturity','technology_bottleneck','market_size','growth_rate','price_cost',
 'capacity_shipment','supply_demand','competition','policy_event','commercialization',
 'research_result','attributed_viewpoint')


def judge_relevance(article,facts):
    if not article.get('analysis_allowed') or not article.get('paragraphs'):
        return 'PENDING','正文或关键内容尚不可用，标题与摘要不足以排除',[]
    relevant=[f for f in facts if f.get('track') in ('startup','industry') and f.get('quote')]
    if relevant:
        return 'RELATED','完整文字中发现企业投资或行业信息；附件缺口保留，不代表全部内容均已分析',[
            {'paragraph_id':f['paragraph_id'],'quote':f['quote'],'track':f['track']} for f in relevant[:12]]
    return 'PENDING','已读取文字，但当前规则未识别可定位事实；须复核，不能据此判为不相关',[]


def field_states(facts):
    states={}
    for field in STARTUP_FIELDS+INDUSTRY_FIELDS:
        hits=[f for f in facts if f.get('field')==field]
        states[field]={'state':'EVIDENCE_FOUND' if hits else 'NOT_SEARCHED',
                       'evidence_ids':[f['id'] for f in hits if f.get('id')],
                       'scope':'article_version','reason':'有原文证据' if hits else '规则未确认此字段；尚待模板复核，不等于本文未提及或指定范围未找到'}
    return states


def record_processing(row,job=None):
    import wi_scope as scope
    frozen=scope.current_scope()
    if not frozen:return None
    doc=row['document']
    facts=db.rows('SELECT * FROM facts WHERE article_id=%s AND article_version=%s AND active',(row['id'],row['version']))
    relevance,reason,evidence=judge_relevance({**doc,'analysis_allowed':row['analysis_allowed']},facts)
    paragraphs={str(p['id']):p['text'] for p in doc.get('paragraphs',[])}
    bad=[f['id'] for f in facts if f['quote'] not in paragraphs.get(str(f['paragraph_id']), '')]
    temporal=scope.temporal_class(row.get('published_at'))
    analysis_scope='正文文字；图片、音视频等附件不在已核验范围' if row['integrity_status']=='TEXT_COMPLETE_ASSETS_PARTIAL' else '已取得并经结构审计的文章版本；事实独立核验待完成'
    execution='COMPLETED' if row['analysis_allowed'] else 'BLOCKED'
    # Executing rules is not proof that all applicable templates reached required recall.
    template='PARTIAL' if row['analysis_allowed'] and not bad else 'BLOCKED'
    processing=db.one('''INSERT INTO article_processing(article_id,article_version,scope_version,temporal_class,
      relevance,relevance_reason,execution_status,template_status,field_states,analysis_scope,evidence_checked,evidence_invalid)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT(article_id,article_version,scope_version) DO UPDATE SET relevance=EXCLUDED.relevance,
      relevance_reason=EXCLUDED.relevance_reason,execution_status=EXCLUDED.execution_status,
      template_status=EXCLUDED.template_status,field_states=EXCLUDED.field_states,
      evidence_checked=EXCLUDED.evidence_checked,evidence_invalid=EXCLUDED.evidence_invalid,updated_at=now() RETURNING *''',
      (row['id'],row['version'],frozen['version_id'],temporal,relevance,reason,execution,template,
       Jsonb(field_states(facts)),analysis_scope,len(facts),len(bad)))
    did=(job or {}).get('payload',{}).get('directory_id')
    directories=db.rows('SELECT * FROM directory_articles WHERE article_id=%s',(row['id'],))
    if did and not any(d['id']==did for d in directories):
        d=db.one('SELECT * FROM directory_articles WHERE id=%s',(did,))
        if d: directories.append(d)
    for directory in directories:
        db.one('''UPDATE directory_articles SET article_id=%s,ingested_at=COALESCE(ingested_at,now()),
          url=CASE WHEN url='' THEN %s ELSE url END,published_at=COALESCE(published_at,%s),
          temporal_class=CASE WHEN temporal_class='UNKNOWN' THEN %s ELSE temporal_class END,
          relevance=%s,relevance_reason=%s,relevance_evidence=%s,content_status=%s,processing_status=%s,
          analysis_scope=%s,acquisition_channel=%s WHERE id=%s RETURNING id''',
          (row['id'],row['url'],scope.parse_timestamp(row.get('published_at')),temporal,relevance,reason,Jsonb({'facts':evidence,'audit':{'invalid':bad}}),row['integrity_status'],
           template,analysis_scope,doc.get('acquisition_method') or doc.get('metadata',{}).get('provider',''),directory['id']))
        db.one('''UPDATE history_coverage c SET discovered_count=(SELECT count(*) FROM directory_articles d
          WHERE d.account_id=c.account_id AND d.published_at>=c.range_start AND d.published_at<c.range_end),
          updated_at=now() WHERE c.account_id=%s AND %s::timestamptz>=c.range_start
          AND %s::timestamptz<c.range_end RETURNING id''',
          (directory['account_id'],scope.parse_timestamp(row.get('published_at')),scope.parse_timestamp(row.get('published_at'))))
    return processing


def register_existing_articles():
    """Observed existing responses remain an observed directory subset, never a full directory."""
    import wi_scope as scope
    frozen=scope.current_scope()
    if not frozen:return {'linked':0}
    linked=0
    members=scope.scope_rows()
    for row in db.rows('SELECT * FROM articles WHERE duplicate_of IS NULL'):
        meta=row['document'].get('metadata',{})
        stable=meta.get('weread_book_id')
        candidates=[m for m in members if stable and m['stable_id']==stable]
        for member in candidates:
            entry=scope.record_directory_entry(member['id'],{
                'review_id':meta.get('weread_review_id',''),'url':row['url'],'title':row['title'],
                'publisher':row['publisher'],'author':row['document'].get('author',''),
                'published_at':row['published_at'],'article_id':row['id'],
                'acquisition_channel':'weread_authenticated_existing_observation',
                'storage_authorized':meta.get('content_storage_allowed'),
                'permission_reason':'已有本人授权会话正文观察；再分发权限不作推断',
                'raw_metadata':{'existing_article_id':row['id'],'collection_time':str(row['collected_at'])}})
            linked+=1
        record_processing(row)
    return {'linked':linked}


def company_collection(name,scope_version=None):
    """Combine this frozen library's facts before considering any external search."""
    import wi_scope as scope
    frozen=scope.current_scope()
    version=scope_version or frozen['version_id']
    facts=db.rows('''SELECT DISTINCT f.*,a.published_at AS announcement_time,a.url
        FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
        JOIN directory_articles d ON d.article_id=a.id
        WHERE d.scope_version=%s AND d.temporal_class IN ('HISTORICAL','INCREMENTAL')
          AND f.entity_name=%s AND f.active ORDER BY f.extracted_at''',(version,name))
    grouped={}
    for fact in facts:grouped.setdefault(fact['field'],[]).append(fact)
    result={}
    for field in STARTUP_FIELDS:
        hits=grouped.get(field,[])
        values={json.dumps(h['value'],sort_keys=True,ensure_ascii=False) for h in hits}
        conflict=field in ('legal_name','founded_at') and len(values)>1
        result[field]={'state':'CONFLICT' if conflict else 'EVIDENCE_FOUND' if hits else 'NOT_SEARCHED',
                       'observations':hits,'scope':'frozen_source_library',
                       'reason':'同库材料已并列汇总；没有事实不代表国内无公开资料'}
    return {'company_name':name,'scope_version':version,'identity_status':'candidate',
            'fields':result,'external_search_performed':False}
