"""Strict article-source levels, actual-growth denominators and durable audit."""
import copy,json,sys,unittest,uuid,tempfile
from unittest.mock import patch
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_article_quality as q
import wi_db as db

WX='https://mp.weixin.qq.com/s?__biz=stable_public_biz&mid=123&idx=1&sn=article'


def article(kind='wechat',status='FULL_VERIFIED',url=WX):
    return {'id':'article','url':url,'title':'Synthetic test article','source_kind':kind,'published_at':'2025-02-10',
            'analysis_allowed':True,'integrity_status':status,'version':1,'duplicate_of':None,
            'document':{'url':url,'title':'Synthetic test article','source_kind':kind,'published_at':'2025-02-10',
                        'analysis_allowed':True,'integrity_status':status,'markdown':'Actual paragraph for isolated test.\n\nSecond paragraph.',
                        'paragraphs':[{'id':'p1','text':'Actual paragraph for isolated test.'},{'id':'p2','text':'Second paragraph.'}],
                        'integrity_checks':{'body_locator':'article_container','not_directory_page':True},
                        'metadata':{'http_status':200,'content_storage_allowed':True}}}


class ArticleQualityPureTests(unittest.TestCase):
    def test_full_original_needs_actual_response_and_media_complete(self):
        row=article();self.assertEqual(q.assess_article(row)['quality_level'],1)
        row['document']['metadata'].pop('http_status')
        self.assertEqual(q.assess_article(row)['quality_level'],3)
        row=article(status='TEXT_COMPLETE_ASSETS_PARTIAL');r=q.assess_article(row)
        self.assertEqual(r['quality_level'],3);self.assertTrue(r['text_complete']);self.assertFalse(r['media_complete'])

    def test_account_mapping_is_not_prerequisite_for_body_quality(self):
        row=article();row['document']['metadata']['account_identity_verified']=False
        result=q.assess_article(row)
        self.assertEqual(result['quality_level'],1);self.assertTrue(result['text_complete'])
        self.assertEqual(result['account_attribution_status'],'PENDING')

    def test_official_original_complete_body_is_not_wechat_reprint(self):
        row=article('official',url='https://research.example/news/actual-article')
        result=q.assess_article(row)
        self.assertEqual(result['quality_level'],3);self.assertEqual(result['content_relation'],'OFFICIAL_INDEPENDENT_CONTENT')
        self.assertTrue(result['text_complete']);self.assertFalse(result['original_wechat_url'])

    def test_reprint_requires_body_actual_response_and_explicit_original_credit(self):
        row=article('public_republication',url='https://media.example/story')
        row['document']['original_url']=WX
        row['document']['metadata']['reprint_detected']=True
        self.assertEqual(q.assess_article(row)['quality_level'],3)
        row['document']['markdown']+='\n\n本文转载自测试公众号，原文见链接。'
        r=q.assess_article(row);self.assertEqual(r['quality_level'],2);self.assertEqual(r['original_wechat_url'],q.url_key(WX))
        row['document']['metadata']['content_storage_allowed']=False
        self.assertEqual(q.assess_article(row)['quality_level'],3);self.assertFalse(q.assess_article(row)['text_complete'])

    def test_same_paragraph_credit_html_link_supported_but_related_link_not(self):
        row=article('public_republication',url='https://media.example/story')
        row['document']['html']='<article><p>本文转载自<a href="'+WX+'">测试公众号原文</a></p></article>'
        self.assertEqual(q.assess_article(row)['quality_level'],2)
        row['document']['html']='<article><p>推荐阅读：<a href="'+WX+'">相关原文</a></p></article>'
        self.assertEqual(q.assess_article(row)['quality_level'],3)

    def test_manual_archive_never_becomes_live_original(self):
        row=article('manual');r=q.assess_article(row)
        self.assertEqual(r['quality_level'],3);self.assertTrue(r['text_complete']);self.assertFalse(r['live_wechat_response'])

    def test_summary_never_counts_as_fulltext_and_metadata_only_has_no_media(self):
        row=article();row['document']['markdown']='';row['document']['paragraphs']=[]
        row['document']['summary']='A genuine search summary.'
        result=q.assess_article(row);self.assertEqual(result['quality_level'],3);self.assertFalse(result['text_complete'])
        row['document']['metadata']['authenticated_read']=True
        row['document']['metadata']['content_storage_allowed']=False
        self.assertFalse(q.assess_article(row)['media_complete'])

    def test_title_only_level4_and_failures_differ(self):
        row=article();row.update(integrity_status='TITLE_ONLY',analysis_allowed=False)
        row['document'].update(markdown='',paragraphs=[],integrity_status='TITLE_ONLY',analysis_allowed=False)
        self.assertEqual(q.assess_article(row)['quality_level'],4)
        for status,expected in [(401,'AUTHORIZATION_REQUIRED'),(403,'ACCESS_DENIED'),(404,'PAGE_DELETED_OR_NOT_FOUND'),(429,'RATE_LIMITED')]:
            self.assertEqual(q.failure_kind({'metadata':{'http_status':status}}),expected)
        self.assertEqual(q.failure_kind({'integrity_status':'PARSE_FAILED','metadata':{'http_status':200}}),'PARSE_FAILED')

    def test_merged_links_count_once_and_keep_original_month_over_reprint_date(self):
        original=article(status='TITLE_ONLY');original['analysis_allowed']=False
        original['document'].update(markdown='',paragraphs=[],analysis_allowed=False,integrity_status='TITLE_ONLY')
        reprint=article('public_republication',url='https://media.example/story');reprint['id']='reprint';reprint['published_at']='2026-01-03'
        reprint['document']['original_url']=WX;reprint['document']['markdown']+='\n\n本文转载自某公众号。'
        d={'articles':[original,reprint],'directory':[],'leads':[{'url':WX,'title':'Synthetic test article','snippet':'Search summary.','source_kind':'wechat','article_id':'article'}]}
        result=q.summarize(d,window_end='2026-11-03T00:00:00+08:00')
        self.assertEqual(result['metrics']['discovered_articles'],1);self.assertEqual(result['metrics']['structurally_readable_body_articles'],1)
        self.assertEqual(result['metrics']['original_wechat_links_saved'],1)
        self.assertEqual(next(m for m in result['months'] if m['month']=='2025-02')['discovered'],1)
        self.assertEqual(next(m for m in result['months'] if m['month']=='2026-01')['discovered'],0)

    def test_search_hint_does_not_count_as_covered_account_or_ai_identity(self):
        d={'articles':[],'leads':[{'url':WX,'title':'Synthetic article','snippet':'search summary','source_kind':'wechat','account_name_hint':'An account','account_id':'candidate'}],
           'verified_entities':[{'id':'c1','entity_type':'Company','review_status':'AGENT_VERIFIED','trusted_fields':{'ai_relevance':'UNKNOWN'}}]}
        r=q.summarize(d)
        self.assertEqual(r['metrics']['discovered_articles'],1);self.assertEqual(r['metrics']['live_wechat_accounts_with_text'],0)
        self.assertEqual(r['metrics']['verified_ai_companies'],0);self.assertEqual(r['metrics']['identity_verified_companies'],1)

    def test_missing_baseline_projection_is_unknown_not_zero(self):
        result=q.summarize({'articles':[]})
        self.assertIsNone(result['metrics']['verified_ai_companies'])
        self.assertIsNone(result['metrics']['identity_verified_companies'])
        self.assertIsNone(result['metrics']['fully_verified_funding_events'])

    def test_nonarticle_review_excludes_body_and_linked_search_without_deleting_raw(self):
        row=article('public_media',url='https://issuer.example/filing.pdf')
        review={'article_id':row['id'],'article_version':1,'document_hash':q.digest(row['document']),
                'article_eligible':False,'kind':'NON_ARTICLE_DISCLOSURE','reason':'Real disclosure evidence',
                'evidence_quotes':['Second paragraph.'],'reviewer_version':q.eligibility_policy_version(),'reviewed_at':'2026-11-03'}
        data={'articles':[row],'eligibility_reviews':[review],
              'leads':[{'url':row['url'],'title':row['title'],'article_id':row['id'],'source_kind':'public_media'}]}
        result=q.summarize(data)
        self.assertEqual(result['metrics']['discovered_articles'],0);self.assertEqual(result['metrics']['full_text_available'],0)
        self.assertEqual(result['metrics']['excluded_non_article_materials'],1)
        self.assertEqual(result['metrics']['excluded_materials_with_complete_text'],1)
        self.assertEqual(result['metrics']['unique_library_articles'],1)
        self.assertEqual(data['articles'],[row])

    def test_stale_eligibility_does_not_exclude_new_body_version(self):
        row=article();review={'article_id':row['id'],'article_version':0,'document_hash':'old',
                'article_eligible':False,'kind':'OLD','reason':'old','evidence_quotes':['old'],
                'reviewer_version':'old','reviewed_at':'2025'}
        with patch.object(q,'evaluate_eligibility',return_value={'article_eligible':None,'kind':'UNKNOWN'}):
            result=q.summarize({'articles':[row],'eligibility_reviews':[review]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['excluded_non_article_materials'],0)

    def test_nonarticle_exclusion_requires_quote_in_the_actual_stored_body(self):
        row=article('public_media',url='https://issuer.example/filing.pdf')
        result={'article_eligible':False,'kind':'NON_TARGET_DISCLOSURE','reason':'Observed disclosure',
                'evidence_quotes':['This text is not in the article.'],'reviewer_version':'test-role-1'}
        with patch('wi_body_recovery.article_eligibility',return_value=result,create=True):
            decision=q.evaluate_eligibility(row)
        self.assertIsNone(decision['article_eligible'])
        self.assertEqual(decision['kind'],'UNKNOWN')
        result['evidence_quotes']=['Second paragraph.']
        with patch('wi_body_recovery.article_eligibility',return_value=result,create=True):
            decision=q.evaluate_eligibility(row)
        self.assertIs(decision['article_eligible'],False)
        self.assertEqual(decision['evidence_quotes'],['Second paragraph.'])

    def test_previous_reviewer_policy_cannot_exclude_current_body(self):
        row=article();review={'article_id':row['id'],'article_version':row['version'],'document_hash':q.digest(row['document']),
                'article_eligible':False,'kind':'OLD_POLICY','reason':'Old rule','evidence_quotes':['Second paragraph.'],
                'reviewer_version':'previous-policy','reviewed_at':'2026-11-03'}
        with patch.object(q,'evaluate_eligibility',return_value={'article_eligible':None,'kind':'UNKNOWN'}):
            result=q.summarize({'articles':[row],'eligibility_reviews':[review]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['excluded_non_article_materials'],0)

    def test_title_unknown_original_links_count_independently_but_bad_short_ids_do_not(self):
        valid='https://mp.weixin.qq.com/s/AbCdEfGhIjKlMnOpQrStUv'
        data={'articles':[],'leads':[{'url':valid,'title':'','source_kind':'wechat'},
            {'url':valid.replace('https:','http:'),'title':'','source_kind':'wechat'},
            {'url':valid+'"','title':'Known title','source_kind':'wechat'},
            {'url':valid+'政策解读：https://invalid.example','title':'Known title','source_kind':'wechat'}]}
        result=q.summarize(data)
        self.assertEqual(result['metrics']['original_wechat_links_saved'],1)
        self.assertEqual(result['metrics']['discovered_articles'],0)
        self.assertEqual(result['saved_original_wechat_links'][0]['url'],valid)
        self.assertEqual(len(result['saved_original_wechat_links'][0]['observations']),2)

    def test_real_discovery_classifier_keeps_pages_and_direct_documents_out_of_article_totals(self):
        from wi_article_search import normalize_result
        urls=['https://en.wikipedia.org/wiki/Artificial_intelligence','https://pitchhub.36kr.com/project/123',
              'https://files.example/research.pdf','https://company.example/detail?id=7']
        leads=[]
        for url in urls:
            normalized=normalize_result({'url':url,'title':'Test saved search result','snippet':'Actual tool summary in isolated test'})
            normalized['metadata']={'record_type':normalized['record_type']};leads.append(normalized)
        result=q.summarize({'articles':[],'leads':leads})
        self.assertEqual(result['metrics']['discovered_articles'],0)
        self.assertEqual(result['metrics']['full_text_available'],0)
        self.assertEqual(result['metrics']['discovery_material_leads'],4)
        self.assertEqual(result['discovery_material_types'],{'DISCOVERY_PAGE':2,'DOCUMENT_LINK':1,'UNCLASSIFIED_PAGE':1})

    def test_actual_dynamic_article_structure_can_promote_an_unclassified_search_url(self):
        from wi_acquisition import parse_document
        url='https://media.example/detail?id=7'
        doc=parse_document('<html><head><title>Actual test publication</title></head><body><article><p>A saved article paragraph with complete text.</p><p>The next paragraph provides the publication detail.</p></article></body></html>',url,'public_media')
        doc['metadata'].update(http_status=200,content_storage_allowed=True,record_type='UNCLASSIFIED_PAGE',search_observation_id='isolated-test')
        row={**doc,'document':doc,'id':'dynamic','version':1,'duplicate_of':None}
        result=q.summarize({'articles':[row],'leads':[{'url':url,'title':doc['title'],'article_id':'dynamic','metadata':{'record_type':'UNCLASSIFIED_PAGE'}}]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['structurally_readable_body_articles'],1)
        self.assertEqual(result['metrics']['discovery_material_leads'],0)
        self.assertEqual(doc['metadata']['record_type'],'UNCLASSIFIED_PAGE')

    def test_pdf_complete_text_needs_publication_evidence_to_count_as_an_article(self):
        row=article('public_media',url='https://files.example/research.pdf')
        row['document']['integrity_checks']={'all_pdf_pages_have_text':True,'pdf_pages':20}
        result=q.summarize({'articles':[row]})
        self.assertEqual(result['metrics']['discovered_articles'],0)
        self.assertEqual(result['metrics']['full_text_available'],0)
        self.assertEqual(result['metrics']['research_documents_with_complete_text'],1)
        row['document']['markdown']='新闻中的高质量科学报道并不证明本PDF有文章发布页关联。'
        row['document']['paragraphs']=[{'id':'p1','text':row['document']['markdown']}]
        result=q.summarize({'articles':[row]})
        self.assertEqual(result['metrics']['discovered_articles'],0)
        self.assertEqual(result['metrics']['research_documents_with_complete_text'],1)
        row['document']['metadata']['embedded_document_recovery']={'parent_url':'https://publisher.example/news/real-published-report',
            'parent_response_sha256':'1'*64,'request_sent':True,'http_status':200}
        result=q.summarize({'articles':[row]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['structurally_readable_body_articles'],1)

    def test_unknown_publication_stays_unknown_and_directory_not_article(self):
        row=article();row['published_at']=None;row['document']['published_at']=None
        directory=article('official',url='https://media.example/news/');directory['id']='dir'
        result=q.summarize({'articles':[row,directory]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['publication_date_unknown_or_conflicting'],1)
        self.assertEqual(sum(m['discovered'] for m in result['months']),0)


class ArticleQualityPostgresTests(unittest.TestCase):
    def test_additive_idempotent_quality_and_failed_reread_observation(self):
        old_schema=db.SCHEMA;db.SCHEMA='wi_test_'+uuid.uuid4().hex
        try:
            db.migrate();row=article();saved=db.save_article(row['document'] | {'content_hash':'synthetic-body'})
            before=db.one('SELECT * FROM articles WHERE id=%s',(saved['id'],));first=q.record_article_quality(saved['id']);second=q.record_article_quality(saved['id'])
            self.assertEqual(first['id'],second['id']);self.assertEqual(first['quality_level'],1)
            failed={'url':WX,'integrity_status':'ACCESS_RESTRICTED','error':'Explicit 403 access restriction',
                    'metadata':{'http_status':403,'content_type':'text/html'}}
            q.record_article_quality(saved['id'],attempted_document=failed,job_id='local-test-job')
            self.assertEqual(before,db.one('SELECT * FROM articles WHERE id=%s',(saved['id'],)))
            self.assertEqual(db.one('SELECT count(*) n FROM article_quality_assessments')['n'],1)
            self.assertEqual(db.one('SELECT * FROM article_acquisition_observations')['failure_kind'],'ACCESS_RESTRICTED')
            before_backfill=db.one('SELECT * FROM articles WHERE id=%s',(saved['id'],))
            batch=q.backfill_article_quality()
            self.assertEqual(batch['quality_rows_inserted'],0);self.assertEqual(batch['existing_quality_rows_reused'],1)
            self.assertEqual(batch['new_articles_from_this_operation'],0);self.assertEqual(batch['raw_articles_modified'],0)
            self.assertEqual(db.one('SELECT count(*) n FROM article_quality_assessments')['n'],1)
            self.assertEqual(before_backfill,db.one('SELECT * FROM articles WHERE id=%s',(saved['id'],)))
            self.assertEqual(db.one('SELECT count(*) n FROM article_eligibility_reviews')['n'],1)
            with tempfile.TemporaryDirectory() as temp:
                baseline=Path(temp)/'before.json'
                baseline.write_text(json.dumps({'observed_at':'2026-11-03T00:00:00+08:00',
                    'articles':[{k:before[k] for k in ('id','url','title','source_kind','integrity_status','analysis_allowed','published_at','version','content_hash')}],
                    'directory':[],'jobs':[],'stats':{'text_complete':1}},ensure_ascii=False,default=str),'utf-8')
                result=q.export_snapshot(Path(temp)/'export',baseline)
                payload=json.loads(Path(result['path']).read_text('utf-8'))
                self.assertEqual(payload['before']['immutable_baseline_document_resolution']['resolved'],1)
                self.assertEqual(payload['before']['metrics']['structurally_readable_body_articles'],1)
                self.assertTrue(Path(result['monthly_csv']).is_file());self.assertTrue(Path(result['report']).is_file())
        finally:
            with db.connection() as conn:conn.execute('DROP SCHEMA '+db.SCHEMA+' CASCADE')
            db.SCHEMA=old_schema


if __name__=='__main__':unittest.main()
