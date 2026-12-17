"""Full text exports require exact saved versions and local storage evidence."""
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_article_quality as quality
from wi_article_text_delivery import resolve_text_record


def saved():
    doc={'url':'https://publisher.example/news/actual-publication','title':'Isolated export test',
        'source_kind':'official','integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','analysis_allowed':True,
        'markdown':'真实正文测试。\n\n第二段。','paragraphs':[{'text':'真实正文测试。'},{'text':'第二段。'}],
        'metadata':{'http_status':200,'content_storage_allowed':True}}
    version={'version':2,'content_hash':'saved-content-hash','document':doc}
    discovery={'key':doc['url'],'documents':[{'article_id':'isolated-article','url':doc['url'],'title':doc['title'],
        'source_kind':'official','quality':{'text_complete':True,'quality_level':3},
        'eligibility':{'article_version':2,'document_hash':quality.digest(doc)}}]}
    return discovery,{('isolated-article',2):version}


class ActualTextDeliveryTests(unittest.TestCase):
    def test_actual_text_keeps_source_scope_and_does_not_assert_redistribution_rights(self):
        discovery,versions=saved();before=copy.deepcopy(versions)
        result,error=resolve_text_record(discovery,versions)
        self.assertIsNone(error);self.assertEqual(result['text'],'真实正文测试。\n\n第二段。')
        self.assertEqual(result['quality_level'],3);self.assertEqual(result['content_relation'],'OFFICIAL_INDEPENDENT_CONTENT')
        self.assertEqual(result['publisher_redistribution_licence'],'NOT_ESTABLISHED_BY_THIS_EXPORT')
        self.assertEqual(versions,before)

    def test_snapshot_hash_mismatch_cannot_silently_use_the_newer_body(self):
        discovery,versions=saved();versions[('isolated-article',2)]['document']['markdown']='Changed later'
        result,error=resolve_text_record(discovery,versions)
        self.assertIsNone(result);self.assertEqual(error,'EXACT_SNAPSHOT_VERSION_OR_DOCUMENT_HASH_UNAVAILABLE')

    def test_observed_fulltext_flag_does_not_override_storage_permission(self):
        discovery,versions=saved();doc=versions[('isolated-article',2)]['document']
        doc['metadata']['content_storage_allowed']=False
        discovery['documents'][0]['eligibility']['document_hash']=quality.digest(doc)
        result,error=resolve_text_record(discovery,versions)
        self.assertIsNone(result);self.assertEqual(error,'LOCAL_FULL_TEXT_STORAGE_PERMISSION_NOT_ESTABLISHED')


if __name__=='__main__':unittest.main()
