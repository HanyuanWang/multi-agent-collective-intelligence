"""Verification regressions; fake sources live only in an isolated test schema."""
import json,sys,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_verification as verify
import wi_verification_net as net


def claim(field='identity',raw='TestAI',event=None):
    return {'id':'claim','run_id':'run','record_type':'company' if field in ('identity','website','ai_relevance','founders','core_product','canonical_name') else 'funding',
        'raw_record_id':'raw','field':field,'raw_value':raw,'subject_name':'TestAI',
        'context':{'contexts':[{'quote':'TestAI builds software.','source_url':'https://reported.test/original'}],
            'raw_fact_refs':[{'quote':'TestAI raised a Series B in 2025.'}],
            'assessment':{'normalized_name':'TestAI','entity_type':'Company','status':'CANDIDATE'},
            'event':event or {'round':'Series B','event_date':'2025-02-01'}}}


def source(text,url='https://testai.example/about',brand='TestAI'):
    return {'id':'source','run_id':'run','url':url,'canonical_url':url,'access_status':'READ',
        'published_at':'2025-02-01','independence_group':'one-announcement',
        'document':{'site_name':brand,'text':text,'paragraphs':[{'id':'p1','text':text}]}}


class VerificationPureTests(unittest.TestCase):
    def test_primary_company_self_description_confirms_name_domain(self):
        rows=verify.candidate_evidence(claim(),source('TestAI is a company building AI infrastructure.'))
        self.assertEqual(rows[0]['relation'],'SUPPORTS')
        self.assertEqual(rows[0]['value']['name'],'TestAI')

    def test_nonmatching_website_needs_observed_navigation_brand(self):
        c=claim();s=source('TestAI is a software company.','https://withtest.example/about',brand=None)
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'CORROBORATES')
        s['document']['brand_anchors']=[{'name':'TestAI','href':'https://withtest.example/','location':'site_navigation_brand'}]
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'SUPPORTS')

    def test_third_party_application_subdomain_is_not_company_homepage(self):
        c=claim();c['subject_name']='OpenAI';c['context']['assessment']['normalized_name']='OpenAI'
        s=source('OpenAI is a company building AI models.','https://openai.smapply.org/',brand='OpenAI')
        s['document']['brand_anchors']=[{'name':'OpenAI','href':'https://openai.smapply.org/','location':'site_navigation_brand'}]
        for field in ('identity','canonical_name','website'):
            c['field']=field
            self.assertFalse(any(r['relation']=='SUPPORTS' for r in verify.candidate_evidence(c,s)))
        s['url']=s['canonical_url']='https://openai.com/'
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'SUPPORTS')

    def test_grant_program_and_resources_are_not_core_product(self):
        c=claim('core_product');c['subject_name']='OpenAI';c['context']['assessment']['normalized_name']='OpenAI'
        s=source('OpenAI is a company that sometimes provides grants to researchers. Our application platform lists active grant programs and resources.','https://openai.com/grants',brand='OpenAI')
        self.assertEqual(verify.candidate_evidence(c,s),[])
        s=source('OpenAI released the ChatGPT software product.','https://openai.com/chatgpt',brand='OpenAI')
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'SUPPORTS')

    def test_original_article_cannot_be_its_own_independent_evidence(self):
        c=claim();c['context']['contexts'][0]['source_url']='https://testai.example/about?utm_campaign=tracking'
        self.assertEqual(verify.candidate_evidence(c,source('TestAI is a company building software.')),[])

    def test_invalid_the_is_not_added_to_queries_or_aliases(self):
        c=claim();c['subject_name']='the';c['context']['assessment']={'status':'INVALID_CANDIDATE','context_entity_proposals':[{'name':'Orb','entity_type':'Company'}]}
        c['context']['contexts']=[{'quote':'the CEO and co-founder of Orb.'}]
        self.assertEqual(verify._names(c),['Orb'])
        self.assertNotIn('the Orb',verify._query(c))

    def test_discourse_so_is_removed_only_with_independent_corporate_name(self):
        c=claim();c['subject_name']='the'
        c['context']['assessment']={'status':'INVALID_CANDIDATE','context_entity_proposals':[
            {'name':'Orb','entity_type':'Company','role':'corporate_entity'},
            {'name':'So Orb','entity_type':'Company','role':'funding_recipient'}]}
        c['context']['contexts']=[{'quote':'the CEO and co-founder of Orb. So Orb raised funds.'}]
        self.assertEqual(verify._names(c),['Orb'])

    def test_polluted_name_identity_uses_original_full_executive_and_role(self):
        c=claim();c['subject_name']='the'
        c['context']['assessment']={'status':'INVALID_CANDIDATE','context_entity_proposals':[{'name':'Orb','entity_type':'Company','role':'corporate_entity'}]}
        c['context']['contexts']=[{'quote':'Alvaro Morales, the CEO and co-founder of Orb, discusses billing and pricing.'}]
        text='Orb’s revenue design platform helps eliminate friction in pricing and billing.'
        good=source(text,'https://www.withorb.com/',brand='Orb')
        good['document']['text']=text+'\n\nImage†cdn.sanity.ioAlvaro MoralesCEO & Co-founder'
        good['document']['paragraphs'].append({'id':'p2','text':'Image†cdn.sanity.ioAlvaro MoralesCEO & Co-founder'})
        self.assertEqual(verify.candidate_evidence(c,good)[0]['relation'],'SUPPORTS')
        other=source('See how the Orb Cloud platform can work for you.','https://orb.net/',brand='Orb')
        self.assertTrue(all(r['relation']=='CORROBORATES' for r in verify.candidate_evidence(c,other)))
        other['document']['paragraphs'].append({'id':'p2','text':'Alvaro Morales CEO & Co-founder of DifferentCo'})
        self.assertTrue(all(r['relation']=='CORROBORATES' for r in verify.candidate_evidence(c,other)))

    def test_chinese_round_spaces_and_project_finance_boundary(self):
        c=claim('amount_original',event={'round':'B 轮','event_date':'2025年'})
        rows=verify.candidate_evidence(c,source('TestAI在2025年完成US$25 million B 轮融资。'))
        self.assertEqual(rows[0]['relation'],'SUPPORTS')
        self.assertEqual(verify.candidate_evidence(c,source('TestAI在2025年完成US$38 billion B 轮项目融资。')),[])

    def test_field_amount_can_be_supported_while_event_date_remains_unknown(self):
        c=claim('amount_original',event={'round':'Series B','event_date':None})
        s=source('TestAI raises $25M in Series B funding.')
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'SUPPORTS')
        c['field']='event_date'
        self.assertEqual(verify.candidate_evidence(c,s),[])

    def test_transaction_participant_statement_not_lawfirm_domain_alone(self):
        c=claim('amount_original',event={'round':'Seed','event_date':'2025'})
        s=source('Fenwick represented TestAI in a US$2 billion seed financing in 2025.','https://www.fenwick.com/work/testai',brand='Fenwick')
        self.assertEqual(verify.candidate_evidence(c,s)[0]['relation'],'SUPPORTS')
        s=source('TestAI raised US$2 billion seed financing in 2025.','https://www.fenwick.com/news/industry',brand='Fenwick')
        self.assertTrue(all(r['relation']!='SUPPORTS' for r in verify.candidate_evidence(c,s)))

    def test_lawfirm_represents_investor_in_named_company_possessive_round(self):
        c=claim('amount_original',raw='$20',event={'round':'Seed','event_date':'2025'})
        c['subject_name']='Thinking Machines Lab';c['context']['assessment']['normalized_name']='Thinking Machines Lab'
        text='Fenwick represented Cisco Systems, Inc. (Nasdaq: CSCO), a worldwide leader in technology, in Thinking Machines Lab’s $2 billion Seed funding. The round was led by Andreessen Horowitz.'
        s=source(text,'https://www.fenwick.com/insights/experience/thinking-machines-lab',brand='Fenwick')
        s['published_at']='2025-07-15'
        rows=verify.candidate_evidence(c,s)
        self.assertEqual(rows[0]['relation'],'SUPPORTS')
        self.assertEqual(verify._number(rows[0]['value'])['amount_base'],'2000000000')

    def test_bing_dictionary_results_are_not_company_search_success(self):
        bad=[{'title':'生（汉语文字）_百度百科','url':'https://baike.baidu.com/item/生/2654','snippet':'生字的解释'}]
        self.assertEqual(net.relevant_results('"生数科技" official company AI',bad,['生数科技']),[])
        good=[{'title':'生数科技完成新一轮融资','url':'https://news.example/shengshu','snippet':'公司研发视频生成模型'}]
        self.assertEqual(len(net.relevant_results('生数科技',good,['生数科技'])),1)

    def test_valid_company_is_not_relinked_to_a_nearby_company(self):
        c=claim();c['context']['assessment']['context_entity_proposals']=[{'name':'OtherCo','entity_type':'Company'}]
        c['context']['contexts']=[{'quote':'TestAI competes with OtherCo, a company founded by Example.'}]
        self.assertEqual(verify._names(c),['TestAI'])
        self.assertEqual(verify.candidate_evidence(c,source('OtherCo is a software company.','https://otherco.example/',brand='OtherCo')),[])

    def test_product_pollution_does_not_relink_to_its_maker(self):
        c=claim();c['subject_name']='inkling是前OpenAI'
        c['context']['assessment']={'status':'INVALID_CANDIDATE','context_entity_proposals':[{'name':'Thinking Machines Lab','entity_type':'Company'}]}
        c['context']['contexts']=[{'quote':'inkling是前OpenAI CTO创立的Thinking Machines Lab发布的首款模型'}]
        self.assertEqual(verify._names(c),['inkling'])

    def test_actual_maker_product_statement_confirms_product_not_company(self):
        c=claim();c['subject_name']='inkling是前OpenAI'
        c['context']['assessment']={'status':'INVALID_CANDIDATE','entity_type':'Other','context_entity_proposals':[{'name':'Thinking Machines Lab','entity_type':'Company'}]}
        c['context']['contexts']=[{'quote':'inkling是前OpenAI CTO创立的Thinking Machines Lab发布的首款模型'}]
        s=source('Inkling is our first model and software product.','https://thinkingmachines.ai/news/introducing-inkling/',brand='Thinking Machines')
        result=verify.candidate_evidence(c,s)
        self.assertEqual(result[0]['relation'],'SUPPORTS')
        self.assertEqual(result[0]['value']['entity_type'],'Product')
        self.assertEqual(result[0]['value']['name'],'Inkling')

    def test_funding_uses_only_the_original_event_context(self):
        c=claim('round');c['subject_name']='the';c['context']['contexts']=[{'quote':'the CEO and founder of Unrelated.'}]
        c['context']['raw_fact_refs']=[{'quote':'the CEO and founder of Orb.'}]
        self.assertEqual(verify._names(c),['Orb'])

    def test_product_company_context_is_used_for_funding_not_product_prefix(self):
        c=claim('company_name');c['subject_name']='inkling是前OpenAI'
        c['context']['raw_fact_refs']=[{'quote':'inkling是前OpenAI CTO Mira Murati创立的Thinking Machines Lab发布的首款模型，该公司2025年完成20亿美元种子轮融资。'}]
        self.assertEqual(verify._names(c),['Thinking Machines Lab'])

    def test_present_tense_raises_and_funding_announcement_are_amount_evidence(self):
        c=claim('amount_original',raw='$25M')
        for statement in ('TestAI raises $25M in Series B funding in 2025.',
                          'TestAI announces $25 million in Series B financing in 2025.'):
            with self.subTest(statement=statement):
                rows=verify.candidate_evidence(c,source(statement))
                self.assertEqual(rows[0]['relation'],'SUPPORTS')
                self.assertEqual(verify._number(rows[0]['value'])['amount_base'],'25000000')

    def test_reported_investor_names_are_read_and_roles_are_not_invented(self):
        event={'round':'Series B','event_date':'2025-02-01','investors':[{'reported_name':'Investor A','standard_name':'Investor A','role':'lead'}]}
        c=claim('investors',event=event)
        good=source('TestAI raises $25M in Series B funding in 2025 led by Investor A.')
        self.assertEqual(verify.candidate_evidence(c,good)[0]['relation'],'SUPPORTS')
        wrong=source('TestAI raises $25M in Series B funding in 2025 led by Investor B with participation from Investor A.')
        self.assertEqual(verify.candidate_evidence(c,wrong),[])
        event['investors']=[{'reported_name':'红杉中国参','role':'领投'}]
        c=claim('investors',event=event)
        self.assertEqual(verify.candidate_evidence(c,source('TestAI在2025年完成Series B融资，由红杉中国参与领投。')),[])

    def test_null_raw_round_can_only_use_the_same_original_fact_round(self):
        c=claim('round',event={'round':None,'event_date':None})
        c['context']['raw_fact_refs']=[{'quote':'TestAI完成B 轮融资，金额未公开。'}]
        self.assertEqual(verify.candidate_evidence(c,source('TestAI宣布完成B轮融资。'))[0]['relation'],'SUPPORTS')
        self.assertEqual(verify.candidate_evidence(c,source('TestAI宣布完成A轮融资。')),[])

    def test_name_amount_cooccurrence_and_valuation_are_not_a_funding_amount(self):
        c=claim('amount_original',raw='US$1 billion')
        for text in ('TestAI has a US$1 billion valuation after its Series B in 2025.',
                     'TestAI raised funding at US$1 billion valuation in its Series B in 2025.'):
            self.assertEqual(verify.candidate_evidence(c,source(text)),[])

    def test_explicit_closed_round_amount_preserves_unit(self):
        c=claim('amount_original',raw='US$25 million')
        rows=verify.candidate_evidence(c,source('TestAI raised US$25 million in Series B funding in 2025.'))
        self.assertEqual(rows[0]['relation'],'SUPPORTS')
        self.assertEqual(verify._number(rows[0]['value'])['amount_base'],'25000000')

    def test_dollar_amount_evidence_does_not_invent_currency(self):
        text='TestAI raised $25 million in Series B funding in 2025.'
        self.assertTrue(verify.candidate_evidence(claim('amount_original'),source(text)))
        self.assertEqual(verify.candidate_evidence(claim('currency'),source(text)),[])

    def test_amount_formatting_unknown_currency_does_not_mean_quantity_error(self):
        self.assertTrue(verify._same_money('1600万美元','$16 million'))
        self.assertTrue(verify._same_money('7 亿人民币','7亿元'))
        self.assertFalse(verify._same_money('USD16 million','EUR16 million'))
        self.assertFalse(verify._same_money('$20','$2 billion'))
        self.assertFalse(verify._same_money('约1600万美元','1600万美元'))

    def test_different_round_or_year_cannot_confirm_amount(self):
        c=claim('amount_original')
        self.assertEqual(verify.candidate_evidence(c,source('TestAI raised US$25 million in Series B funding in 2024.')),[])
        rows=verify.candidate_evidence(c,source('TestAI raised US$25 million in Series A funding in 2025.'))
        self.assertTrue(all(r['relation']!='SUPPORTS' for r in rows))

    def test_search_snippets_are_not_read_sources(self):
        s=source('TestAI raised US$25 million in Series B funding in 2025.');s['access_status']='SNIPPET_ONLY'
        self.assertEqual(verify.candidate_evidence(claim('amount_original'),s),[])

    def test_ai_customer_mention_does_not_make_ai_native_company(self):
        c=claim('ai_relevance')
        self.assertEqual(verify.candidate_evidence(c,source('TestAI is a billing company. One of its customers builds AI models.')),[])


class VerificationDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_schema=db.SCHEMA;db.SCHEMA='wi_test_'+uuid.uuid4().hex;cls.schema=db.SCHEMA;db.migrate()
    @classmethod
    def tearDownClass(cls):db.SCHEMA=cls.old_schema
    def setUp(self):
        self.assertEqual(db.SCHEMA,self.schema)
        self.run=db.uid()
        db.one("INSERT INTO quality_runs(id,agent_version,window_start,window_end) VALUES(%s,%s,'2025-01-01','2026-11-03') RETURNING id",(self.run,verify.VERSION))
        self.temp=tempfile.TemporaryDirectory();self.patch=patch.object(db,'ROOT',Path(self.temp.name));self.patch.start()
    def tearDown(self):self.patch.stop();self.temp.cleanup()

    def admit_subject(self,kind,record_id):
        decision=db.uid()
        db.one("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,'synthetic-test','APPLY','COMPLETED') ON CONFLICT DO NOTHING RETURNING run_id",(self.run,))
        db.one("INSERT INTO corpus_review_items(decision_id,run_id,record_type,record_id,record_sha256,quality_status,reason_code,reason) VALUES(%s,%s,%s,%s,%s,'ACTIVE','SYNTHETIC','Synthetic isolated admission') RETURNING decision_id",(decision,self.run,kind,record_id,'0'*64))
        db.one("INSERT INTO corpus_record_state(record_type,record_id,quality_status,decision_id,reason_code,reason) VALUES(%s,%s,'ACTIVE',%s,'SYNTHETIC','Synthetic isolated admission') ON CONFLICT(record_type,record_id) DO UPDATE SET quality_status='ACTIVE',decision_id=EXCLUDED.decision_id RETURNING record_id",(kind,record_id,decision))

    def newclaim(self,field='amount_original',value='US$25 million'):
        c=claim(field,value);c['run_id']=self.run
        return verify._claim(self.run,c['record_type'],'raw-'+db.uid(),field,value,value,c['subject_name'],c['context'])

    def add(self,c,text):
        s=source(text);saved=net.store_source(self.run,s['url'],s['document'],200,'text/html')
        for finding in verify.candidate_evidence(c,saved):verify.add_evidence(c,saved,finding,'synthetic test only')
        return saved

    def test_no_evidence_is_unknown_and_raw_value_preserved(self):
        c=self.newclaim();result=verify.decide(c['id'])
        self.assertEqual(result['status'],'INSUFFICIENT_EVIDENCE')
        self.assertEqual(db.one('SELECT raw_value FROM verification_claims WHERE id=%s',(c['id'],))['raw_value'],'US$25 million')
        self.assertIn('未知',result['reason'])

    def test_funding_audit_repair_only_reclassifies_equivalent_amounts(self):
        cases=[('1600万美元','$16 million','NORMALIZATION_ONLY'),('7 亿人民币','7亿元','NORMALIZATION_ONLY'),
               ('USD16 million','EUR16 million','APPLIED_TO_TRUSTED_LAYER')]
        rows=[];claims=[]
        for old,new,expected in cases:
            c=self.newclaim('amount_original',old);claims.append(c)
            db.one("UPDATE verification_claims SET status='VERIFIED',proposed_value=%s WHERE id=%s RETURNING id",(db.Jsonb(new),c['id']))
            row=db.one('''INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,reason,agent_version,status)
                VALUES(%s,%s,'funding',%s,'amount_original',%s,%s,'previous audit retained','test','APPLIED_TO_TRUSTED_LAYER') RETURNING *''',
                (db.uid(),self.run,c['raw_record_id'],db.Jsonb(old),db.Jsonb(new)))
            rows.append((row,expected))
        before=db.rows('SELECT * FROM verification_claims WHERE run_id=%s ORDER BY id',(self.run,))
        with patch.object(verify,'_project',side_effect=AssertionError('Funding audit repair must not reproject')):
            result=verify.repair_projection_audit(self.run,record_type='funding')
        self.assertEqual(len(result['normalization_only_audit_ids']),2)
        for old,expected in rows:
            actual=db.one('SELECT * FROM quality_corrections WHERE id=%s',(old['id'],))
            self.assertEqual(actual['status'],expected)
            for key in ('old_value','new_value','reason','evidence_ids','corrected_at'):self.assertEqual(actual[key],old[key])
        self.assertEqual(db.rows('SELECT * FROM verification_claims WHERE run_id=%s ORDER BY id',(self.run,)),before)

    def test_conflicting_primary_amounts_are_retained_not_voted(self):
        c=self.newclaim();self.add(c,'TestAI raised US$25 million in Series B funding in 2025.')
        self.add(c,'TestAI raised US$30 million in Series B funding in 2025.')
        result=verify.decide(c['id'])
        self.assertEqual(result['status'],'CONFLICT')
        self.assertEqual(db.one('SELECT count(*) AS n FROM verification_evidence WHERE claim_id=%s',(c['id'],))['n'],2)

    def test_equivalent_dollar_millions_do_not_create_false_conflict(self):
        c=self.newclaim();self.add(c,'TestAI raised $25 million in Series B funding in 2025.')
        self.add(c,'TestAI raised $25M in Series B funding in 2025.')
        self.assertEqual(verify.decide(c['id'])['status'],'VERIFIED')

    def test_verified_field_resolves_previous_review_without_removing_history(self):
        c=self.newclaim();self.assertEqual(verify.decide(c['id'])['status'],'INSUFFICIENT_EVIDENCE')
        review=db.one('SELECT * FROM human_review_tasks WHERE claim_id=%s',(c['id'],))
        self.add(c,'TestAI raised US$25 million in Series B funding in 2025.')
        self.assertEqual(verify.decide(c['id'])['status'],'VERIFIED')
        resolved=db.one('SELECT * FROM human_review_tasks WHERE id=%s',(review['id'],))
        self.assertEqual(resolved['status'],'AUTO_RESOLVED');self.assertEqual(resolved['reason'],review['reason'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM verification_decisions WHERE claim_id=%s',(c['id'],))['n'],2)

    def test_complementary_product_descriptions_are_not_contradictions(self):
        c=self.newclaim('core_product',None)
        self.add(c,'TestAI is a software platform for billing.')
        self.add(c,'TestAI provides a software platform with usage analytics.')
        self.assertEqual(verify.decide(c['id'])['status'],'CORROBORATED')

    def test_republication_does_not_duplicate_identical_evidence(self):
        c=self.newclaim();self.add(c,'TestAI raised US$25 million in Series B funding in 2025.')
        self.add(c,'TestAI raised US$25 million in Series B funding in 2025.')
        self.assertEqual(db.one('SELECT count(*) AS n FROM verification_evidence WHERE claim_id=%s',(c['id'],))['n'],1)

    def test_tool_actual_access_flag_without_ref_query_hash_is_rejected(self):
        folder=Path(self.temp.name)/'acceptance';folder.mkdir();path=folder/'unproven.json'
        path.write_text(json.dumps({'sources':[{'actual_access':True,'url':'https://testai.example/','text':'TestAI company'}]}),encoding='utf-8')
        with self.assertRaises(ValueError):verify.import_tool_evidence(self.run,path)

    def test_full_raw_scope_is_seeded_without_touching_raw_rows(self):
        cid=db.uid();fid=db.uid()
        db.one('INSERT INTO companies(id,name,data) VALUES(%s,%s,%s) RETURNING id',
               (cid,'SyntheticCompany-'+cid,db.Jsonb({'raw':'unchanged'})))
        db.one('''INSERT INTO funding_events(id,event_key,company_name,round,amount_original,currency,data,evidence_group)
            VALUES(%s,%s,%s,'Series B','USD25 million','USD',%s,'synthetic-only') RETURNING id''',
               (fid,'test-'+fid,'SyntheticCompany-'+cid,db.Jsonb({'event_date':'2025-02-01'})))
        before=db.one('SELECT * FROM companies WHERE id=%s',(cid,))
        result=verify.start_quality_run()
        self.assertEqual(db.one('SELECT * FROM companies WHERE id=%s',(cid,)),before)
        company_claims=db.rows("SELECT field FROM verification_claims WHERE run_id=%s AND raw_record_id=%s",(result['run_id'],cid))
        self.assertEqual({r['field'] for r in company_claims},{'identity','canonical_name','website','ai_relevance','founders','core_product'})
        self.assertEqual(len(db.rows('SELECT id FROM jobs WHERE payload->>\'run_id\'=%s',(result['run_id'],))),result['companies']+result['funding_events'])

    def test_verified_identity_projection_keeps_original_company_name(self):
        cid=db.uid();name='TestAI'
        db.one('INSERT INTO companies(id,name,data) VALUES(%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING id',
               (cid,name,db.Jsonb({'raw':'unchanged'})))
        raw=db.one('SELECT * FROM companies WHERE name=%s',(name,))
        c=claim();context=c['context']
        db.one('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,assessment)
            VALUES(%s,%s,%s,%s,%s) RETURNING id''',(db.uid(),self.run,raw['id'],name,db.Jsonb(context['assessment'])))
        saved=verify._claim(self.run,'company',raw['id'],'identity',name,name,name,context)
        self.add(saved,'TestAI is a company building AI infrastructure.')
        self.assertEqual(verify.decide(saved['id'])['status'],'VERIFIED')
        self.assertEqual(db.one('SELECT * FROM companies WHERE id=%s',(raw['id'],)),raw)
        self.assertEqual(db.one('SELECT identity_status FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(self.run,raw['id']))['identity_status'],'VERIFIED')

    def test_six_company_fields_use_identity_status_and_actual_correction_values(self):
        cid=db.uid();name='TestAI'
        db.one('INSERT INTO companies(id,name,data) VALUES(%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING id',
               (cid,name,db.Jsonb({'raw':'unchanged'})))
        raw=db.one('SELECT * FROM companies WHERE name=%s',(name,));context=claim()['context']
        db.one('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,assessment)
            VALUES(%s,%s,%s,%s,%s) RETURNING id''',(db.uid(),self.run,raw['id'],name,db.Jsonb(context['assessment'])))
        claims=[]
        for field in ('identity','canonical_name','website','ai_relevance','founders','core_product'):
            value=name if field in ('identity','canonical_name') else None
            claims.append(verify._claim(self.run,'company',raw['id'],field,value,value,name,context))
        self.add(claims[0],'TestAI builds a software platform.')
        wrong_id=db.uid()
        db.one('''INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,reason,agent_version,status)
            VALUES(%s,%s,'company',%s,'website','null',%s,'synthetic previous audit bug','test','ENRICHED_TRUSTED_FIELD') RETURNING id''',
            (wrong_id,self.run,raw['id'],db.Jsonb(name)))
        self.admit_subject('COMPANY',raw['id'])
        job={'id':'synthetic-six-field-job','payload':{'run_id':self.run,'record_type':'company',
              'raw_record_id':raw['id'],'claim_ids':[c['id'] for c in claims]}}
        with patch.object(net,'search',return_value={'id':'synthetic-search','results':[]}):
            result=verify.run_verification_job(job)
        statuses={d['field']:d['status'] for d in result['decisions']}
        self.assertEqual(statuses['ai_relevance'],'INSUFFICIENT_EVIDENCE')
        self.assertEqual(statuses['identity'],'VERIFIED')
        assessment=db.one('SELECT * FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(self.run,raw['id']))
        self.assertEqual(assessment['identity_status'],'VERIFIED')
        self.assertIn('last_check',assessment['assessment'])
        wrong=db.one('SELECT * FROM quality_corrections WHERE id=%s',(wrong_id,))
        self.assertEqual(wrong['status'],'SUPERSEDED')
        self.assertEqual(wrong['new_value'],name)
        fixed=db.one("SELECT * FROM quality_corrections WHERE run_id=%s AND raw_record_id=%s AND field='website' AND status='ENRICHED_TRUSTED_FIELD'",(self.run,raw['id']))
        self.assertEqual(fixed['new_value'],'https://testai.example')
        product=db.one("SELECT * FROM quality_corrections WHERE run_id=%s AND raw_record_id=%s AND field='core_product' AND status='ENRICHED_TRUSTED_FIELD'",(self.run,raw['id']))
        self.assertIsInstance(product['new_value'],dict)
        self.assertEqual(db.one('SELECT * FROM companies WHERE id=%s',(raw['id'],)),raw)

    def test_old_false_official_evidence_is_retracted_with_trust_and_audit(self):
        cid=db.uid();name='OpenAI'
        db.one('INSERT INTO companies(id,name,data) VALUES(%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING id',(cid,name,db.Jsonb({'raw':'unchanged'})))
        raw=db.one('SELECT * FROM companies WHERE name=%s',(name,));context=claim()['context']
        context['assessment']['normalized_name']=name
        db.one('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,assessment)
            VALUES(%s,%s,%s,%s,%s) RETURNING id''',(db.uid(),self.run,raw['id'],name,db.Jsonb(context['assessment'])))
        c=verify._claim(self.run,'company',raw['id'],'identity',name,name,name,context)
        text='OpenAI is a company building AI models. We sometimes provide grants through our application platform.'
        s=net.store_source(self.run,'https://openai.smapply.org/',source(text,brand=name)['document'],200,'text/html')
        value={'name':name,'website':'https://openai.smapply.org','entity_type':'Company'}
        finding={'relation':'SUPPORTS','value':value,'quote':text,'paragraph_id':'p1','independent_external':True}
        e=verify.add_evidence(c,s,finding,'synthetic historical false official source')
        db.one("UPDATE verification_evidence SET validated_by='verification-agent-1.1' WHERE id=%s RETURNING id",(e['id'],))
        db.one("UPDATE verification_claims SET status='VERIFIED',proposed_value=%s WHERE id=%s RETURNING id",(db.Jsonb(value),c['id']))
        verify._project(c,value,[e])
        old_entity=db.one('SELECT verified_entity_id FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(self.run,raw['id']))['verified_entity_id']
        correction_id=db.uid()
        db.one('''INSERT INTO quality_corrections(id,run_id,record_type,raw_record_id,field,old_value,new_value,reason,evidence_ids,agent_version,status)
            VALUES(%s,%s,'company',%s,'website','null',%s,'synthetic previous false official decision',%s,'verification-agent-1.1','ENRICHED_TRUSTED_FIELD') RETURNING id''',
            (correction_id,self.run,raw['id'],db.Jsonb(value['website']),db.Jsonb([e['id']])))
        result=verify.decide(c['id']);self.assertNotEqual(result['status'],'VERIFIED')
        original=db.one('SELECT * FROM verification_evidence WHERE id=%s',(e['id'],))
        self.assertEqual(original['validity_status'],'RETRACTED');self.assertEqual(original['relation'],'SUPPORTS');self.assertEqual(original['quote'],text)
        a=db.one('SELECT * FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(self.run,raw['id']))
        self.assertIsNone(a['verified_entity_id']);self.assertIsNone(a['website'])
        entity=db.one('SELECT * FROM verified_entities WHERE id=%s',(old_entity,));self.assertEqual(entity['review_status'],'UNVERIFIED');self.assertEqual(entity['trusted_fields'],{})
        correction=db.one('SELECT * FROM quality_corrections WHERE id=%s',(correction_id,))
        self.assertEqual(correction['status'],'RETRACTED_BY_POLICY');self.assertEqual(correction['new_value'],value['website'])
        self.assertEqual(db.one('SELECT * FROM companies WHERE id=%s',(raw['id'],)),raw)

    def test_persistent_revalidation_mode_makes_zero_network_calls_and_keeps_last_check(self):
        cid=db.uid();context=claim()['context'];last={'attempted_at':'2026-11-03T09:00:00Z','search_id':'previous-real-search'}
        context['assessment']['last_check']=last
        db.one('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,assessment)
            VALUES(%s,%s,%s,'TestAI',%s) RETURNING id''',(db.uid(),self.run,cid,db.Jsonb(context['assessment'])))
        c=verify._claim(self.run,'company',cid,'identity','TestAI','TestAI','TestAI',context)
        self.add(c,'TestAI builds a software platform.')
        self.admit_subject('COMPANY',cid)
        payload={'run_id':self.run,'record_type':'company','raw_record_id':cid,'claim_ids':[c['id']],
                 'channel_id':'local_processing','revalidation_only':True}
        with patch.object(net,'search') as search,patch.object(net,'read_source') as read:
            result=verify.run_verification_job({'id':'synthetic-persistent-revalidation','payload':payload})
        search.assert_not_called();read.assert_not_called()
        self.assertTrue(result['revalidation_only']);self.assertIsNone(result['search_id'])
        a=db.one('SELECT * FROM entity_assessments WHERE run_id=%s AND raw_company_id=%s',(self.run,cid))
        self.assertEqual(a['assessment']['last_check'],last);self.assertIn('last_revalidation_at',a['assessment'])
        self.assertEqual(a['identity_status'],'VERIFIED')


if __name__=='__main__':unittest.main()
