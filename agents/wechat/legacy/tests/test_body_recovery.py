import io,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_acquisition as acquisition
import wi_body_recovery as recovery


def fixture_pdf():
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    writer=PdfWriter()
    for line in ('A factual research document. The first page contains an introduction.','The second page contains the conclusion. Both pages must be extracted.'):
        page=writer.add_blank_page(width=600,height=800)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject();stream.set_data(('BT /F1 12 Tf 30 700 Td ('+line+') Tj ET').encode())
        page[NameObject('/Contents')]=writer._add_object(stream)
    output=io.BytesIO();writer.write(output);return output.getvalue()


def viewer():
    return {'url':'https://publisher.example/stories/agents/','title':'File Systems for Agents','source_kind':'official',
            'published_at':'2026-06-01','publisher':'Publisher','metadata':{'content_storage_allowed':True,'response_sha256':'original'},
            'integrity_status':'PARTIAL_CONTENT','analysis_allowed':False,
            'integrity_checks':{'not_unread_document_placeholder':False},
            'assets':[{'type':'pdf_document','url':'https://publisher.example/agents.pdf'}]}


class BodyRecoveryTests(unittest.TestCase):
    def test_captcha_redirect_keeps_original_identity_and_redacts_receipt(self):
        url='https://mp.weixin.qq.com/s?__biz=ABC&mid=1&idx=1&sn=SN'
        html='<title>环境异常</title><p>请完成验证后继续访问</p>'
        raw={'text':html,'body':html.encode(),'url':'https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=challenge-secret','status_code':200,'content_type':'text/html'}
        with patch.object(acquisition,'fetch_public',return_value=raw):row=acquisition.acquire_url(url)
        self.assertEqual(row['url'],acquisition.canonical_url(url))
        self.assertNotIn('challenge-secret',row['metadata']['actual_response_url'])
        self.assertEqual(row['metadata']['failure_category'],'AUTH_REQUIRED')
        self.assertFalse(row['analysis_allowed'])

    def test_deleted_page_is_not_human_verification(self):
        row=acquisition.parse_document('<title>提示</title><p>该内容已被发布者删除</p>','https://mp.weixin.qq.com/s/real')
        self.assertEqual(row['metadata']['failure_category'],'PAGE_DELETED')
        self.assertEqual(row['metadata']['restriction_category'],'page_deleted')
        self.assertFalse(row['analysis_allowed'])

    def test_explicit_captcha_route_never_passes_large_article_like_dom(self):
        html='<title>验证</title><div id="js_content"><p>'+('normal text '*90)+'</p><p>第二段文字。</p></div>'
        raw={'body':html.encode(),'text':html,'url':'https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=private',
             'status_code':200,'content_type':'text/html'}
        with patch.object(acquisition,'fetch_public',return_value=raw):row=acquisition.acquire_url('https://mp.weixin.qq.com/s/real')
        self.assertFalse(row['analysis_allowed']);self.assertEqual(row['integrity_status'],'ACCESS_RESTRICTED')
        self.assertEqual(row['markdown'],'');self.assertEqual(row['url'],'https://mp.weixin.qq.com/s/real')

    def test_public_media_obeys_robots_and_preserves_source_role(self):
        raw={'text':'<h1>真实报道</h1><article><p>企业公开融资消息。</p><p>正式产品介绍。</p></article>',
             'body':b'article','url':'https://media.example/p/1','status_code':200,'content_type':'text/html'}
        with patch.object(acquisition,'fetch_public',return_value=raw) as request:
            row=acquisition.acquire_url(raw['url'],'public_republication')
        self.assertTrue(request.call_args.kwargs['respect_robots'])
        self.assertEqual(row['source_kind'],'public_republication')

    def test_not_found_does_not_claim_confirmed_deleted(self):
        self.assertEqual(acquisition.failure_category('HTTP 404',404),'PAGE_NOT_FOUND')
        self.assertEqual(acquisition.failure_category('该内容已被发布者删除',200),'PAGE_DELETED')

    def test_actual_public_response_archive_is_not_fulltext_success(self):
        html='<title>Unparsed real-format document</title><div>Body without supported article container</div>'
        raw={'body':html.encode(),'text':html,'url':'https://publisher.example/custom/1','status_code':200,
             'content_type':'text/html','transport_kind':'validated_public_http'}
        with tempfile.TemporaryDirectory() as temp,patch.object(acquisition,'PUBLIC_RESPONSE_ROOT',Path(temp)),patch.object(acquisition,'fetch_public',return_value=raw):
            row=acquisition.acquire_url(raw['url'],'official')
            self.assertFalse(row['analysis_allowed']);self.assertTrue(Path(row['metadata']['public_response_path']).is_file())
            self.assertEqual(Path(row['metadata']['public_response_path']).read_bytes(),raw['body'])
            no_store=acquisition.acquire_url(raw['url'],'official',False)
            self.assertNotIn('public_response_path',no_store['metadata'])

    def test_readable_body_with_pdf_attachment_is_not_replaced(self):
        article=viewer();article['integrity_checks']['not_unread_document_placeholder']=True
        with patch.object(recovery,'fetch_public') as request:
            self.assertIs(recovery.recover_embedded_pdf(article),article)
        request.assert_not_called()

    def test_one_public_pdf_all_pages_text_media_still_pending(self):
        pdf=fixture_pdf();article=viewer();calls=[]
        raw={'body':pdf,'url':'https://publisher.example/agents.pdf','status_code':200,'content_type':'application/pdf'}
        def fetch(url,**kwargs):calls.append((url,kwargs));return raw
        with tempfile.TemporaryDirectory() as temp,patch('wi_channels.record_http_result'):
            result=recovery.recover_embedded_pdf(article,fetcher=fetch,admit=lambda *a,**k:None,evidence_dir=temp)
        self.assertTrue(result['analysis_allowed']);self.assertEqual(result['integrity_status'],'TEXT_COMPLETE_ASSETS_PARTIAL')
        self.assertEqual(result['url'],article['url']);self.assertEqual(result['source_kind'],'official')
        self.assertIn('second page',result['markdown']);self.assertEqual(len(calls),1)
        self.assertTrue(calls[0][1]['respect_robots']);self.assertFalse(result['assets'][-1]['verified'])

    def test_metadata_only_and_multiple_documents_make_no_requests(self):
        for mode in ('metadata','multiple'):
            article=viewer()
            if mode=='metadata':article['metadata']['content_storage_allowed']=False
            else:article['assets'].append({'type':'pdf_document','url':'https://publisher.example/other.pdf'})
            with patch.object(recovery,'fetch_public') as request:
                self.assertIs(recovery.recover_embedded_pdf(article),article)
            request.assert_not_called()

    def test_budget_hold_does_not_request_or_discard_original(self):
        from wi_channels import ChannelBlocked
        def blocked(*args,**kwargs):raise ChannelBlocked('official_articles','QUOTA_EXHAUSTED','local budget',admission_blocked=True)
        with patch.object(recovery,'fetch_public') as request:
            result=recovery.recover_embedded_pdf(viewer(),admit=blocked)
        request.assert_not_called();self.assertFalse(result['metadata']['embedded_document_recovery']['request_sent'])
        self.assertEqual(result['integrity_status'],'PARTIAL_CONTENT')

    def test_html_at_pdf_target_is_not_complete(self):
        raw={'body':b'<html>login</html>','url':'https://publisher.example/agents.pdf','status_code':200,'content_type':'text/html'}
        with patch('wi_channels.record_http_result'):
            result=recovery.recover_embedded_pdf(viewer(),fetcher=lambda *a,**k:raw,admit=lambda *a,**k:None)
        self.assertFalse(result['analysis_allowed'])
        self.assertEqual(result['metadata']['embedded_document_recovery']['status'],'UNSUPPORTED_RESPONSE')


if __name__=='__main__':unittest.main()
