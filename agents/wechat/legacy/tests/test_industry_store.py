"""Meaningful isolated PostgreSQL integration; synthetic fixtures never touch production rows."""
import sys,json,uuid,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_industry_store as store

class IndustryStorePGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
    @classmethod
    def tearDownClass(cls):
        from psycopg import sql
        with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        db.SCHEMA=cls.previous
    def make_item(self,slug=None,body=True):
        slug=slug or uuid.uuid4().hex
        doc={'url':'https://research.example.test/news/'+slug,'title':'大模型推理优化技术路线与成本结构研究','publisher':'Synthetic Research Lab',
          'source_kind':'official','published_at':'2025-08-01','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL',
          'paragraphs':[{'id':'p1','text':'本文比较大模型推理优化技术路线。量化降低内存成本，但精度存在局限。'},
                        {'id':'p2','text':'机构预测2025年AI推理市场规模达到100亿美元，统计口径为全球推理服务。'}],
          'markdown':'本文比较大模型推理优化技术路线。量化降低内存成本，但精度存在局限。\n机构预测2025年AI推理市场规模达到100亿美元，统计口径为全球推理服务。'}
        doc['markdown']+='\n独立测试编号 '+slug
        doc['paragraphs'].append({'id':'p3','text':'独立测试编号 '+slug})
        row=db.save_article(doc)
        item=store._article_input(row,{'text_complete':body,'quality_level':3})
        return item,row
    def save(self,item):
        with db.connection() as c:return store.index_item(item,c)
    def test_company_free_industry_saved_and_exact_evidence(self):
        item,raw=self.make_item();before=db.one('SELECT * FROM articles WHERE id=%s',(raw['id'],))
        row=self.save(item);detail=store.detail(row['id'])
        self.assertTrue(row['industry_relevant']);self.assertFalse(row['metadata_only'])
        self.assertTrue(detail['observations']);self.assertEqual(detail['source_document']['url'],raw['url'])
        text={p['id']:p['text'] for p in raw['document']['paragraphs']}
        self.assertTrue(all(o['quote'] in text[o['paragraph_id']] for o in detail['observations']))
        self.assertTrue(all(o['verification_status']=='UNVERIFIED' for o in detail['observations']))
        self.assertEqual(db.one('SELECT * FROM articles WHERE id=%s',(raw['id'],)),before)
    def test_retry_idempotent_and_metadata_does_not_downgrade_full(self):
        item,raw=self.make_item();first=self.save(item);second=self.save(item)
        self.assertEqual(first['id'],second['id'])
        metadata={**item,'source_hash':'metadata-'+item['source_hash'],'metadata_only':True,'body_complete':False}
        newer=self.save(metadata);self.assertEqual(first['id'],newer['id'])
        listed=store.documents(q=raw['url'].rsplit('/',1)[1]);self.assertEqual(listed['total'],1);self.assertEqual(listed['items'][0]['id'],first['id'])
        self.assertEqual(db.one('SELECT count(*) n FROM research_documents WHERE identity_key=%s',(item['identity_key'],))['n'],1)

    def legacy_metadata_shadow(self,item):
        metadata={**item,'source_hash':'legacy-metadata-'+item['source_hash'],'metadata_only':True,'body_complete':False}
        with db.connection() as c:
            # Reproduce the pre-fix append in an isolated test schema only.
            row=store._append_index(metadata,store._source_document(metadata,c),c,store.version())
        return metadata,row

    def test_source_precedence_appends_restore_with_same_real_hash(self):
        item,article=self.make_item();first=self.save(item)
        metadata,shadow=self.legacy_metadata_shadow(item)
        restored=self.save(item)
        self.assertGreater(restored['revision'],shadow['revision'])
        self.assertEqual(restored['source_hash'],first['source_hash'])
        self.assertEqual(restored['source_version'],first['source_version'])
        self.assertEqual(restored['provenance']['source_content_hash'],first['provenance']['source_content_hash'])
        self.assertTrue(restored['analyzer_version'].endswith('/'+store.SOURCE_PRECEDENCE_POLICY))
        self.assertEqual(db.one('SELECT count(*) n FROM research_observations WHERE document_id=%s',(restored['id'],))['n'],0)
        self.assertEqual(store.documents(source=article['url'])['items'][0]['id'],first['id'])
        self.assertEqual(restored['provenance']['index_restoration']['restored_from_document_id'],first['id'])
        self.assertEqual(db.one('SELECT * FROM research_documents WHERE id=%s',(first['id'],)),first)
        self.assertEqual(self.save(metadata)['id'],restored['id'])
        self.assertEqual(self.save(item)['id'],restored['id'])
        self.assertEqual(db.one('SELECT count(*) n FROM research_documents WHERE identity_key=%s',(item['identity_key'],))['n'],3)

    def test_source_precedence_does_not_resurrect_quarantined_body(self):
        item,_=self.make_item();first=self.save(item)
        metadata,shadow=self.legacy_metadata_shadow(item)
        db.one("UPDATE corpus_record_state SET quality_status='QUARANTINED' WHERE record_type='DOCUMENT' AND record_id=%s RETURNING record_id",(first['id'],))
        result=self.save(metadata)
        self.assertEqual(result['id'],shadow['id'])
        self.assertTrue(result['metadata_only'])
        self.assertEqual(db.one('SELECT count(*) n FROM research_documents WHERE identity_key=%s',(item['identity_key'],))['n'],2)

    def test_source_precedence_does_not_restore_obsolete_article_version(self):
        item,article=self.make_item();first=self.save(item)
        metadata,shadow=self.legacy_metadata_shadow(item)
        changed=dict(article['document']);changed['title']+='Updated'
        changed['markdown']+=' 新版本新增事实。'
        newer=db.save_article(changed)
        self.assertGreater(newer['version'],first['source_version'])
        result=self.save(metadata)
        self.assertEqual(result['id'],shadow['id'])
        self.assertTrue(result['metadata_only'])
        self.assertEqual(db.one('SELECT count(*) n FROM research_documents WHERE identity_key=%s',(item['identity_key'],))['n'],2)

    def test_immutable_source_tampering_rejected(self):
        item,_=self.make_item();item['article_document_hash']='f'*64
        with self.assertRaisesRegex(ValueError,'Immutable'):self.save(item)
    def test_filters_and_unknown_date_not_inferred(self):
        item,_=self.make_item(body=False);item['document']['published_at']=None;row=self.save(item)
        self.assertEqual(store.documents(q=row['title'],source=row['url'])['items'][0]['id'],row['id'])
        self.assertIsNone(row['published_at'])
        self.assertNotIn(row['id'],[r['id'] for r in store.documents(published_after='2025-01-01')['items']])
        with self.assertRaises(ValueError):store.documents(published_after='not-a-date')
    def test_durable_batches_resume_without_duplicate_observations(self):
        items=[self.make_item()[0] for _ in range(3)]
        with patch.object(store,'build_plan',return_value=('2026-11-05T12:00:00+08:00',items)):
            result=store.create_reclassification(2)
        jobs=db.rows("SELECT * FROM jobs WHERE kind='research_reclassify' AND payload->>'run_id'=%s ORDER BY (payload->>'start')::int",(result['run_id'],))
        self.assertEqual(len(jobs),2);store.run_batch(jobs[0]);one=db.one('SELECT * FROM research_runs WHERE id=%s',(result['run_id'],))
        self.assertEqual(one['processed'],2);self.assertEqual(one['status'],'RUNNING')
        count=db.one('SELECT count(*) n FROM research_observations')['n'];store.run_batch(jobs[0]);self.assertEqual(db.one('SELECT count(*) n FROM research_observations')['n'],count)
        store.run_batch(jobs[1]);self.assertEqual(db.one('SELECT status FROM research_runs WHERE id=%s',(result['run_id'],))['status'],'COMPLETED')
    def test_no_fake_verified_numbers(self):
        item,_=self.make_item();self.save(item);metrics=store.overview()
        self.assertGreater(metrics['reported_quantitative_documents'],0)
        self.assertEqual(metrics['reliable_quantitative_documents'],0);self.assertEqual(metrics['key_facts_verified_documents'],0)
        self.assertTrue(metrics['multi_label_counts_are_not_additive'])
    def test_verification_queue_local_durable_not_fake_success(self):
        item,_=self.make_item();doc=self.save(item);obs=store.detail(doc['id'])['observations'][0]
        job=store.queue_verification(obs['id'],'https://original.example.test/research/evidence')
        self.assertEqual(job['kind'],'research_verify');self.assertEqual(job['network_attempts'],0);self.assertEqual(job['payload']['channel_id'],'verification_reads')
        self.assertEqual(store.detail(doc['id'])['verification_links'],[])
        with self.assertRaises(ValueError):store.record_evidence(obs['id'],'missing','p1','invented','SUPPORTS','reason why')
    def test_markdown_only_evidence_keeps_core_paragraph_ids(self):
        item,raw=self.make_item();doc=dict(raw['document']);doc.pop('paragraphs')
        doc['title']+='Markdown';doc['url']+='-markdown';doc['markdown']+='\n\n推理优化在2025年降低成本20%，但模型精度有局限。'
        row=db.save_article(doc);item=store._article_input(row,{'text_complete':True,'quality_level':3})
        result=self.save(item);observations=store.detail(result['id'])['observations']
        self.assertTrue(observations);self.assertTrue(all(o['paragraph_id'].startswith('markdown-') for o in observations))
        self.assertTrue(any(o['data'].get('raw_value') for o in observations))

    def test_string_paragraphs_normalize_without_dropping_evidence(self):
        item,raw=self.make_item();doc=dict(raw['document']);doc['title']+='String';doc['url']+='-string'
        doc['paragraphs']=['大模型推理优化技术路线比较表明，模型压缩成本降低20%，但精度存在局限。'];doc['markdown']+='String'
        row=db.save_article(doc);item=store._article_input(row,{'text_complete':True,'quality_level':3})
        result=self.save(item);self.assertTrue(store.detail(result['id'])['observations'])

    def test_topic_family_finds_related_verifier_research_without_rsi_word(self):
        item,raw=self.make_item();doc=dict(raw['document']);doc['title']='智能体验证器与奖励模型技术路线比较研究';doc['url']+='-verifier'
        doc['markdown']='本文比较AI智能体验证器与奖励模型技术路线，通过验证信号优化模型训练，数据自生成可提高样本多样性，但存在奖励噪声局限。'
        doc['paragraphs']=[{'id':'p1','text':doc['markdown']}]
        row=db.save_article(doc);item=store._article_input(row,{'text_complete':True,'quality_level':3});stored=self.save(item)
        self.assertIn(stored['id'],[x['id'] for x in store.documents(topic='RSI',track='industry',limit=200)['items']])
        self.assertTrue(store.topics()['families'])
        with self.assertRaises(ValueError):store.documents(track='invalid')

    def test_late_old_analyzer_revision_does_not_hide_new_classifier(self):
        import wi_industry_research as core
        with patch.object(core,'VERSION','industry-evidence-rules-1.10'):
            item,raw=self.make_item();newer=self.save(item)
        with patch.object(core,'VERSION','industry-evidence-rules-1.9'):
            old=store._article_input(raw,{'text_complete':True,'quality_level':3});late_old=self.save(old)
        self.assertGreater(late_old['revision'],newer['revision'])
        chosen=store.documents(source=raw['url'])['items']
        self.assertEqual(len(chosen),1);self.assertEqual(chosen[0]['id'],newer['id'])

    def test_source_verification_dedup_and_stage_terminal(self):
        item,_=self.make_item();doc=self.save(item);obs=store.detail(doc['id'])['observations'][0]
        first=store.queue_verification(obs['id'],'https://primary.example.test/report');again=store.queue_verification(obs['id'],'https://primary.example.test/report')
        self.assertEqual(first['id'],again['id']);rid=first['payload']['quality_run_id']
        self.assertEqual(db.one("SELECT count(*) n FROM quality_runs WHERE parameters->>'observation_id'=%s",(obs['id'],))['n'],1)
        source=db.one("INSERT INTO verification_sources(id,run_id,url,canonical_url,http_status,access_status,independence_group,text_hash) VALUES(%s,%s,%s,%s,200,'READ','synthetic-isolated','hash') RETURNING *",(db.uid(),rid,'https://primary.example.test/report','https://primary.example.test/report'))
        with patch('wi_verification_net.read_source',return_value=source):result=store.run_verification(first)
        self.assertFalse(result['fact_verified']);run=db.one('SELECT * FROM quality_runs WHERE id=%s',(rid,));self.assertEqual(run['status'],'COMPLETED');self.assertIsNotNone(run['finished_at'])
        with patch('wi_verification_net.read_source',side_effect=RuntimeError('Synthetic retry failure')):
            with self.assertRaises(RuntimeError):store.run_verification(first)
        self.assertEqual(db.one('SELECT status FROM quality_runs WHERE id=%s',(rid,))['status'],'FAILED')

    def test_legacy_arxiv_article_label_is_only_projected_as_research_resource(self):
        item,raw=self.make_item();doc=dict(raw['document']);doc['url']='https://arxiv.org/html/2501.12345v2';doc['markdown']+='Paper'
        article=db.save_article(doc)
        observed={'article_id':article['id'],'url':article['url'],'title':article['title'],'source_kind':article['source_kind'],'quality':{'text_complete':True,'quality_level':3}}
        snapshot={'observed_at':'2026-11-05','articles':[article],'leads':[]}
        groups={'records':[{'key':article['url'],'documents':[observed]}],'material_leads':[],'excluded':[]}
        with patch('wi_article_quality.load_snapshot',return_value=snapshot),patch('wi_article_quality._collect',return_value=groups):at,plan=store.build_plan()
        self.assertEqual(plan[0]['record_type'],'DOCUMENT_LINK');self.assertEqual(plan[0]['original_record_type'],'ARTICLE')
        self.assertEqual(db.one('SELECT document FROM articles WHERE id=%s',(article['id'],))['document'],doc)

    def test_z_industry_source_run_cannot_become_legacy_quality_parent(self):
        import wi_quality_schedule as old_schedule
        rid=db.uid()
        original=db.one("INSERT INTO quality_runs(id,agent_version,window_start,window_end,status) VALUES(%s,'synthetic','2025-01-01 00:00+08','2026-11-05 00:00+08','REVIEW_REQUIRED') RETURNING *",(rid,))
        db.one("INSERT INTO quality_runs(id,agent_version,window_start,window_end,status,parameters) VALUES(%s,'industry-source',now()-interval '1 second',now(),'RUNNING',%s) RETURNING id",(db.uid(),db.Jsonb({'purpose':'industry_citation_read'})))
        db.one("INSERT INTO companies(id,name,data) VALUES(%s,'SyntheticIndependentResearchCompany','{}') RETURNING id",(db.uid(),))
        result=old_schedule.schedule_quality_incremental()
        self.assertEqual(result['root_run_id'],rid);new=db.one('SELECT * FROM quality_runs WHERE id=%s',(result['run_id'],))
        self.assertEqual(new['window_start'],original['window_start']);self.assertNotEqual(result['queued'],0)

    def test_search_projection_fallback_keeps_real_term_results_and_unique_counts(self):
        item,raw=self.make_item();stored=self.save(item)
        projected=store.documents(q='推理优化',topic='AI算力',limit=200)
        ids={r['id'] for r in projected['items']};self.assertIn(stored['id'],ids)
        before=store.documents(limit=200)['total']
        db.one("UPDATE research_documents SET search_text='' WHERE id=%s RETURNING id",(stored['id'],))
        fallback=store.documents(q='推理优化',topic='AI算力',limit=200)
        self.assertEqual({r['id'] for r in fallback['items']},ids)
        self.assertEqual(store.documents(limit=200)['total'],before)
        with db.connection() as c:
            expected=c.execute('''SELECT DISTINCT ON (r.identity_key) r.id FROM research_documents r LEFT JOIN articles a ON a.id=r.source_article_id
                WHERE (a.id IS NULL OR a.duplicate_of IS NULL) AND NOT (r.metadata_only AND r.source_article_id IS NULL AND EXISTS(SELECT 1 FROM article_aliases known JOIN research_documents represented ON represented.source_article_id=known.article_id WHERE known.url=r.url)) ORDER BY r.identity_key,r.body_complete DESC,
                COALESCE((regexp_match(r.analyzer_version,'([0-9]+)[.]([0-9]+)$'))::int[],ARRAY[0,0]) DESC,r.revision DESC''').fetchall()
            actual=c.execute(store.CURRENT+'SELECT id FROM current').fetchall()
        self.assertEqual({r['id'] for r in actual},{r['id'] for r in expected})

    def test_rsi_topic_does_not_match_version_key_or_university(self):
        doc={'url':'https://example.test/news/'+uuid.uuid4().hex,'title':'AI公司宣布种子轮融资','publisher':'University Ventures',
          'analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','source_kind':'official',
          'paragraphs':[{'id':'p1','text':'AI公司完成种子轮融资100万美元，投资方为University Ventures。'}],
          'markdown':'AI公司完成种子轮融资100万美元，投资方为University Ventures。'+uuid.uuid4().hex}
        raw=db.save_article(doc);stored=self.save(store._article_input(raw,{'text_complete':True,'quality_level':3}))
        db.one("UPDATE research_documents SET search_text='' WHERE id=%s RETURNING id",(stored['id'],))
        self.assertNotIn(stored['id'],[x['id'] for x in store.documents(topic='RSI',limit=200)['items']])

    def test_known_alias_metadata_is_not_counted_twice_but_history_remains(self):
        item,raw=self.make_item();primary=self.save(item);alias_url='https://alias.example.test/'+uuid.uuid4().hex
        alias={'identity_key':alias_url,'source_article_id':None,'source_version':None,'source_hash':uuid.uuid4().hex,
          'source_kind':'public_republication','metadata_only':True,'body_complete':False,'record_type':'ARTICLE_LEAD',
          'document':{'title':raw['title'],'url':alias_url,'summary':'大模型推理优化技术路线研究'}}
        old=self.save(alias)
        self.assertEqual(store.documents(source=alias_url)['total'],1)
        db.one('INSERT INTO article_aliases(url,article_id) VALUES(%s,%s) RETURNING url',(alias_url,raw['id']))
        self.assertEqual(store.documents(source=alias_url)['total'],0)
        self.assertEqual(store.documents(source=raw['url'])['items'][0]['id'],primary['id'])
        self.assertIsNotNone(db.one('SELECT id FROM research_documents WHERE id=%s',(old['id'],)))

    def test_single_pass_category_aggregation_matches_prior_per_category_counts(self):
        from wi_industry_research import ARTICLE_TYPES
        self.save(self.make_item()[0]);self.save(self.make_item(body=False)[0])
        result={x['code']:x for x in store.overview()['category_counts']}
        with db.connection() as c:
            for code in ARTICLE_TYPES:
                expected=c.execute(store.CURRENT+'SELECT count(*) unique_documents,count(*) FILTER(WHERE body_complete) fulltext_documents,count(*) FILTER(WHERE metadata_only) metadata_candidates FROM current WHERE article_types @> %s',(db.Jsonb([{'code':code}]),)).fetchone()
                for field in expected:self.assertEqual(result[code][field],expected[field])

    def test_article_and_article_lead_roles_share_the_same_article_family_counter(self):
        before=store.overview()
        bulk=self.make_item(body=False)[0];bulk['record_type']='ARTICLE';self.save(bulk)
        incremental=self.make_item(body=False)[0];incremental['record_type']='ARTICLE_LEAD';self.save(incremental)
        resource=self.make_item(body=False)[0];resource['record_type']='DOCUMENT_LINK';self.save(resource)
        after=store.overview()
        self.assertEqual(after['unique_documents']-before['unique_documents'],3)
        self.assertEqual(after['unique_articles']-before['unique_articles'],2)
        self.assertEqual(after['fulltext_article_documents'],before['fulltext_article_documents'])
        self.assertEqual(after['fulltext_resource_documents'],before['fulltext_resource_documents'])
        self.assertEqual(db.one('SELECT record_type FROM research_documents WHERE source_hash=%s',(incremental['source_hash'],))['record_type'],'ARTICLE_LEAD')

    def test_existing_application_api_routes_work(self):
        from fastapi.testclient import TestClient
        import server
        client=TestClient(server.app)
        response=client.get('/api/research/overview');self.assertEqual(response.status_code,200)
        self.assertIn('category_counts',response.json())
        self.assertEqual(client.get('/api/research/documents?limit=500').status_code,400)
        self.assertEqual(client.get('/api/research/documents/missing').status_code,404)

if __name__=='__main__':unittest.main(verbosity=2)
