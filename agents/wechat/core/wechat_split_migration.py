"""Apply additive business schema after verified backup; raw records unchanged."""
import json,sys,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'wechat-intelligence'),str(ROOT.parent/'.local-deps')]
import wi_db as db

def migrate(backup):
 backup=Path(backup);manifest=json.loads((backup/'manifest.json').read_text('utf-8'))
 if manifest.get('phase')!='BACKUP_VERIFIED':raise RuntimeError('Verified backup required')
 if not (backup/'database.dump').is_file():raise RuntimeError('Backup missing')
 digest=hashlib.sha256()
 with (backup/'database.dump').open('rb') as source:
  for block in iter(lambda:source.read(8*1024*1024),b''):digest.update(block)
 if digest.hexdigest()!=manifest['database_sha256']:raise RuntimeError('Backup checksum mismatch')
 with db.connection() as c:
  c.execute("SELECT pg_advisory_xact_lock(hashtext('wechat-business-migration'))")
  c.execute((ROOT/'wechat_split_schema.sql').read_text('utf-8'))
  accounts=c.execute('SELECT * FROM alpha_whitelist_accounts').fetchall()
  investment=['红杉','启明','IDG','源码','真格','峰瑞','绿洲','锦秋','百度风投','经纬','高榕','五源','顺为','金沙江','光速','蓝驰','线性','奇绩','创新工场','北极光','36氪','Founder Park','甲子光年','极客公园','晚点','投资界']
  for a in accounts:
   for agent in ['research','investment']:
    if agent=='investment' and not any(n.casefold() in (a['account_name']+' '+(a['matched_name'] or '')).casefold() for n in investment):continue
    c.execute("INSERT INTO wechat_agent_business.whitelist(agent_id,whitelist_id,enabled,priority) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
      (agent,a['whitelist_id'],a['enabled'] and a['identity_status']=='MATCHED',a['priority']))
 print('Business schema and scoped whitelist created; no raw articles updated.')
if __name__=='__main__':migrate(sys.argv[1])
