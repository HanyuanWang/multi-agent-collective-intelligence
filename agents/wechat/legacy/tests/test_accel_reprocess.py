"""Offline publisher-template recovery preserves evidence and rejects catalogs."""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_accel_reprocess as reprocess


def article_row():
    body='''<main><section><a href="/news">Back to News</a>
      <div class="lg:col-start-1"><div class="bg-accel-white p-4">
      <div class="border-b"><span>PUBLISHED ON: November 12, 2025</span><h1>Real article</h1></div>
      <p>First complete paragraph about the company.</p>
      <h2>Product</h2><p>Second complete paragraph with the product evidence.</p>
      <img src="https://www.accel.com/image.png" /></div></div>
      <aside><h3>You might also like:</h3><a href="/news/other">Other post</a></aside>
      </section></main>'''
    return {'id':'synthetic','version':3,'url':'https://www.accel.com/news/real-article',
            'title':'Real article','source_kind':'official','content_hash':'prior-content-hash',
            'document':{'title':'Real article','source_kind':'official','html':body,'collected_at':'2026-11-01T00:00:00+00:00',
             'published_at':None,'publisher':'Accel','metadata':{'provider':'public_url','http_status':200,
             'content_storage_allowed':True,'permission_state':'USER_AUTHORIZED_LOCAL_STORAGE'},
             'assets':[{'type':'img','url':'https://www.accel.com/image.png','verified':False}]}}


class AccelOfflineTests(unittest.TestCase):
    def test_verified_template_recovers_card_without_live_request_or_related_cards(self):
        row=article_row();unchanged=copy.deepcopy(row)
        document=reprocess.reprocess_document(row)
        self.assertTrue(document['analysis_allowed'])
        self.assertEqual(document['source_kind'],'official')
        self.assertEqual(document['acquisition_method'],'public_url')
        self.assertEqual(document['integrity_status'],'TEXT_COMPLETE_ASSETS_PARTIAL')
        self.assertNotIn('You might also like',document['markdown'])
        self.assertNotIn('Back to News',document['markdown'])
        self.assertIn('Second complete paragraph',document['markdown'])
        self.assertEqual(document['metadata']['processing_method'],'offline_snapshot_reparse')
        self.assertFalse(document['metadata']['live_request_sent'])
        self.assertEqual(document['metadata']['offline_reprocess']['source_article_version'],3)
        self.assertEqual(document['metadata']['offline_reprocess']['source_html_sha256'],
                         hashlib.sha256(row['document']['html'].encode()).hexdigest())
        self.assertEqual(row,unchanged)

    def test_visible_date_stays_date_only_without_inventing_timezone(self):
        document=reprocess.reprocess_document(article_row())
        self.assertIsNone(document['published_at'])
        self.assertEqual(document['metadata']['reported_publication_date'],'2025-11-12')
        self.assertIsNone(document['metadata']['publication_timezone'])
        self.assertEqual(document['metadata']['publication_time_precision'],'date_only')

    def test_existing_explicit_publication_timestamp_is_preserved(self):
        row=article_row();row['document']['published_at']='2025-11-12T10:00:00+00:00'
        self.assertEqual(reprocess.reprocess_document(row)['published_at'],'2025-11-12T10:00:00+00:00')

    def test_unknown_or_revoked_storage_permission_is_not_overridden(self):
        for permission in (False,None):
            row=article_row();row['document']['metadata']['content_storage_allowed']=permission
            self.assertIsNone(reprocess.reprocess_document(row))

    def test_navigation_or_another_host_cannot_be_promoted_by_template_class(self):
        for url in ('https://evil.example/news/real-article','https://www.accel.com/news/portfolio',
                    'https://www.accel.com/news/page2','https://www.accel.com/news',
                    'https://person:secret@www.accel.com/news/real-article'):
            row=article_row();row['url']=url
            self.assertIsNone(reprocess.reprocess_document(row))

    def test_single_title_and_actual_published_header_are_required(self):
        transformations=(lambda html:html.replace('Real article','Unrelated title'),
                         lambda html:html.replace('</main>','<h1>Second title</h1></main>'),
                         lambda html:html.replace('PUBLISHED ON:','Other metadata:'),
                         lambda html:html.replace('November 12, 2025','November 99, 2025'),
                         lambda html:html.replace('bg-accel-white','unknown-box'))
        for transform in transformations:
            row=article_row();row['document']['html']=transform(row['document']['html'])
            self.assertIsNone(reprocess.reprocess_document(row))

    def test_related_cards_inside_target_container_are_not_silently_discarded(self):
        row=article_row();row['document']['html']=row['document']['html'].replace('<h2>Product</h2>',
                                                         '<h2>You might also like:</h2>')
        self.assertIsNone(reprocess.reprocess_document(row))

    def test_original_unverified_assets_remain_unverified(self):
        row=article_row();row['document']['assets'].append({'type':'img','url':'https://www.accel.com/old-cover.png','verified':False})
        document=reprocess.reprocess_document(row)
        self.assertEqual({a['url'] for a in document['assets']},
                         {'https://www.accel.com/image.png','https://www.accel.com/old-cover.png'})
        self.assertTrue(all(a['verified'] is False for a in document['assets']))

    def test_queued_document_uses_local_channel_and_preserves_original_directory(self):
        row=article_row();document=reprocess.reprocess_document(row)
        selection={'candidates':[{'article':row,'document':document}],'rejected_article_ids':[]}
        with patch.object(reprocess,'candidate_documents',return_value=selection),\
             patch.object(reprocess.db,'one',return_value={'source_id':'source','payload':{
                 'account_id':'member','scope_version':'frozen','directory_id':'directory'}}),\
             patch.object(reprocess.db,'enqueue',return_value={'id':'document-job'}) as enqueue:
            result=reprocess.queue_reprocess_jobs()
        self.assertEqual(result['queued'],1)
        self.assertEqual(result['network_requests'],0)
        args=enqueue.call_args.args
        self.assertEqual(args[0],'document')
        self.assertEqual(args[1]['channel_id'],'local_processing')
        self.assertEqual(args[1]['directory_id'],'directory')
        self.assertEqual(args[1]['document']['source_kind'],'official')
        self.assertEqual(args[3],'source')
        self.assertIn(':3:',args[2])

    def test_archive_requires_manifest_hash_and_preserves_reprint_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace=Path(temporary);fake_root=workspace/'wechat-intelligence'
            evidence_dir=workspace/'data/sourcing/b4463b8a5e6e44bc8acffe7d943de85a'
            evidence_dir.mkdir(parents=True);text_path=evidence_dir/'doc-3.txt'
            text='First full paragraph about research.\nSecond full paragraph with evidence.\n本文来自微信公众号APPSO，36氪经授权发布。'
            text_path.write_text(text,'utf-8')
            record={'url':'https://www.36kr.com/p/3984454407158787','title':'Synthetic article',
                    'text_path':str(text_path),'sha256':hashlib.sha256(text.encode()).hexdigest(),
                    'published_at':'2026-10-31','review_status':'pending'}
            (evidence_dir/'evidence.json').write_text(json.dumps({'documents':{'one':record}}),'utf-8')
            with patch.object(reprocess.db,'ROOT',fake_root),patch.object(reprocess.db,'one',return_value=None):
                result=reprocess.prepare_36kr_archive()
                doc=result['payload']['document']
                self.assertEqual(doc['source_kind'],'manual')
                self.assertEqual(doc['metadata']['original_publisher_reported'],'APPSO')
                self.assertFalse(doc['metadata']['account_identity_verified'])
                self.assertIsNone(doc['published_at'])
                self.assertNotIn('account_id',result['payload'])
                self.assertFalse(doc['metadata']['live_request_sent'])
                self.assertEqual(doc['integrity_status'],'TEXT_COMPLETE_ASSETS_PARTIAL')
                self.assertEqual(result['document']['acquisition_method'],'lawful_local_archive')
                self.assertEqual(result['provenance']['normalized_text_sha256'],record['sha256'])
                text_path.write_text(text+'tampered','utf-8')
                with self.assertRaisesRegex(ValueError,'哈希'):reprocess.prepare_36kr_archive()

    def test_existing_full_archive_is_not_prepared_again(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'wechat-intelligence'
            folder=root.parent/'data/sourcing/b4463b8a5e6e44bc8acffe7d943de85a'
            folder.mkdir(parents=True)
            (folder/'evidence.json').write_text('{"documents":[]}','utf-8')
            with patch.object(reprocess.db,'ROOT',root),patch.object(reprocess.db,'one',return_value={'id':'existing'}):
                self.assertIsNone(reprocess.prepare_36kr_archive())


if __name__=='__main__':unittest.main()
