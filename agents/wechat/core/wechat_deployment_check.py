"""Read-only installation checks; does not authenticate or start collection."""
import sys,json,ast,hashlib,importlib,importlib.metadata,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parent;BASE=ROOT.parent
sys.path[:0]=[str(ROOT),str(BASE/'wechat-intelligence'),str(BASE/'.local-deps')]
import wi_db as db

def inspect():
    result={'checks':[],'dependencies':{},'services':{},'paid_calls':0}
    def check(name,ok):
        result['checks'].append({'name':name,'passed':bool(ok)})
    check('single_original_db_module',Path(db.__file__).resolve().parent==BASE/'wechat-intelligence')
    for distribution in ['fastapi','uvicorn','psycopg','python-multipart','python-dotenv','httpx','beautifulsoup4','pypdf','mcp']:
        result['dependencies'][distribution]=importlib.metadata.version(distribution)
    for name in ['wechat_collector_shared','wechat_shared_queue','wechat_business_extract','wechat_split_api','wechat_research_history']:
        importlib.import_module(name);check('import:'+name,True)
    tables=['agents','whitelist','article_memberships','collection_plans','shared_requests','plan_requests','batch_items',
            'companies','company_aliases','financing_events','investors','company_investors','financing_evidence',
            'financing_disclosures','company_profile_evidence','research_extractions','research_articles','investment_articles']
    for table in tables:
        check('database:'+table,db.one('SELECT to_regclass(%s) present',('wechat_agent_business.'+table,))['present'])
    fields={r['column_name'] for r in db.rows("SELECT column_name FROM information_schema.columns WHERE table_schema='wechat_agent_business' AND table_name='financing_events'")}
    check('financing_fields',{'financing_amount','valuation','cumulative_financing','registered_capital','fund_use','disclosure'}<=fields)
    check('pg_trgm',db.one("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_trgm') ok")['ok'])
    check('oauth_code', (BASE/'wechat-intelligence/runtime/alphapai-lite/oauth_connection.py').is_file())
    result['oauth_credential_file_present']=(BASE/'wechat-intelligence/runtime/alphapai-lite/credentials.dpapi').is_file()
    result['oauth_note']='File presence is not proof of valid authorization; credentials are not read or exported.'
    ports=[]
    for agent in ['research','investment']:
        folder=BASE/('wechat-'+agent+'-agent');config=json.loads((folder/'agent-config.json').read_text('utf-8'));ports.append(config['port'])
        check('identity:'+agent,config['agent_id']==agent)
        for path in ['server.py','run.py','mcp_server.py','Start-Agent.cmd','Status-Agent.cmd','web/index.html','web/collection.html','web/business.html','web/collected-articles.html','web/research.js','web/quality.js']:
            check(agent+':'+path,(folder/path).is_file())
        for path in folder.glob('*.py'):ast.parse(path.read_text('utf-8-sig'))
        with urllib.request.urlopen(f"http://127.0.0.1:{config['port']}/api/health",timeout=10) as response:health=json.load(response)
        result['services'][agent]=health
        check('live:'+agent,health['agent_id']==agent and health['shared_worker_alive'] and health['local_scheduler_alive'])
    check('distinct_ports',len(set(ports))==2)
    result['counts']=db.one('''SELECT (SELECT count(*) FROM articles) raw_articles,
      (SELECT count(*) FROM wechat_agent_business.article_memberships WHERE agent_id='research') research_articles,
      (SELECT count(*) FROM wechat_agent_business.article_memberships WHERE agent_id='investment') investment_articles,
      (SELECT count(*) FROM (SELECT article_id FROM wechat_agent_business.article_memberships GROUP BY article_id HAVING count(*)=2) x) dual_references,
      (SELECT count(*) FROM wechat_agent_business.financing_events WHERE verification_status='SOURCE_REPORTED') financing_candidates''')
    check('real_dual_references',result['counts']['dual_references']>0)
    result['status']='VERIFIED' if all(c['passed'] for c in result['checks']) else 'FAILED'
    return result
if __name__=='__main__':
    report=inspect();target=ROOT/'acceptance/deployment-check.json';target.write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(report,ensure_ascii=False));sys.exit(0 if report['status']=='VERIFIED' else 1)
