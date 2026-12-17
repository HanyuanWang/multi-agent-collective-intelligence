"""Import the archived original registry without inventing verified account identities."""
import hashlib
import json
from urllib.parse import urlsplit
import wi_db as db
from psycopg.types.json import Jsonb


def register(data, key=None):
    kind = data['kind']
    if kind not in ('official','wechat','rss','authorized_api'):
        raise ValueError('不支持的信息源类型')
    url = data.get('url','').strip()
    if url and urlsplit(url).scheme not in ('https','http'):
        raise ValueError('信息源地址必须使用 HTTP(S)')
    key = key or hashlib.sha256((kind+'|'+url+'|'+data['name']).encode()).hexdigest()
    return db.one('''INSERT INTO sources(id,registry_key,name,kind,url,account_name,identity_status,
        identity_evidence,capabilities,original_fields,enabled,interval_minutes,store_content)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(registry_key) DO UPDATE SET registry_key=EXCLUDED.registry_key RETURNING *''',
        (db.uid(),key,data['name'],kind,url,data.get('account_name',''),data.get('identity_status','unverified'),
         Jsonb(data.get('identity_evidence',{})),Jsonb(data.get('capabilities',{})),
         Jsonb(data.get('original_fields',{})),data.get('enabled',False),
         max(5,int(data.get('interval_minutes',360))),data.get('store_content',True)))


def import_original():
    base = db.ROOT.parent / 'integrations/ai_info_agent/registry/original-20260826'
    payload = json.loads((base/'sources.json').read_text('utf-8'))
    archive = base/payload['provenance']['archive']
    if hashlib.sha256(archive.read_bytes()).hexdigest() != payload['provenance']['sha256']:
        raise ValueError('原始白名单归档校验失败，停止导入')
    count = 0
    for row in payload['sources']:
        # A website is not a verified WeChat identity, even when brand names match.
        kind = 'wechat' if urlsplit(row['url']).hostname == 'mp.weixin.qq.com' else 'official'
        register({'name':row['name'],'kind':kind,'url':row['url'],
                  'original_fields':{**row,'registry_provenance':payload['provenance']},
                  'capabilities':{'full_text':'untested','history':'untested','subscription':'untested',
                                  'authorization':row['access']},'enabled':False},
                 'original:'+hashlib.sha256(row['url'].encode()).hexdigest())
        count += 1
    accounts = json.loads((db.ROOT.parent/'integrations/ai_info_agent/config/wechat_accounts.json').read_text('utf-8'))
    for row in accounts['accounts']:
        register({'name':row['name'],'account_name':row['name'],'kind':'wechat','url':row.get('seed_url',''),
                  'identity_status':'historical_evidence' if row.get('identity_verification') else 'unverified',
                  'identity_evidence':{'historical_basis':row.get('identity_verification'),
                                       'account_alias':row.get('wechat_alias'),'book_id':row.get('book_id'),
                                       'current_reverification':False},'original_fields':row,
                  'capabilities':{'full_text':'untested','history':'requires_provider',
                                  'subscription':'requires_authorization'}},'account:'+row['name'])
    return {'original_count':count,'account_count':len(accounts['accounts']),
            'original_sha256':payload['provenance']['sha256']}
