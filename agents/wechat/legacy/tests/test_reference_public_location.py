import json, unittest
import wi_reference_retrieval as r

class PublicLocationTests(unittest.TestCase):
    def test_object_and_json_object_preserve_same_whitelisted_scalars(self):
        location={'paragraph_id':'p5','page':2,'line':54,'article_version':3,'quote_sha256':'a'*64,'section':'Disclosure'}
        self.assertEqual(r._public_location(location),location)
        self.assertEqual(r._public_location(json.dumps(location)),location)

    def test_json_object_cannot_leak_legacy_quote_or_nested_content(self):
        location={'line':54,'section':{'quote':'PRIVATE'},'quote':'PRIVATE','analysis':{'text':'PRIVATE'},'source_url':'PRIVATE'}
        self.assertEqual(r._public_location(json.dumps(location)),{'line':54})

    def test_non_object_and_invalid_json_are_not_locations(self):
        for value in ('[]','null','42','true','"section"','{"line":',[],None,42,True):
            with self.subTest(value=value):self.assertEqual(r._public_location(value),{})

    def test_string_values_remain_bounded(self):
        self.assertEqual(r._public_location(json.dumps({'section':'x'*400})),{'section':'x'*240})

    def test_external_projection_parses_string_location_and_omits_raw_quote(self):
        item={'evidence_excerpt':'Verified exact short excerpt','external_verification':[{'source_url':'https://example.org/paper','quote':'PRIVATE','location':json.dumps({'line':54,'quote':'PRIVATE'})}]}
        result=r._public_evidence(item)
        self.assertEqual(result['external_verification'][0]['location'],{'line':54})
        self.assertNotIn('PRIVATE',json.dumps(result))

if __name__=='__main__':unittest.main()
