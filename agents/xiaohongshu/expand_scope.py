import calendar,datetime,hashlib,json,uuid
import pg_store as s
from psycopg.types.json import Jsonb
GROUPS={
'基础模型':['大语言模型','多模态模型','推理模型','世界模型','视频生成','语音模型','小模型','端侧模型','模型压缩','稀疏模型','长上下文模型','扩散模型','视觉语言模型','中文基础模型','模型蒸馏'],
'Agent与自进化':['AI Agent','Multi-Agent','Agent框架','RSI','递归自我改进','模型自进化','自动化科研','AI Coding','Agent开发工具','编程智能体','智能体记忆','智能体评测','自主智能体','智能体工作流','计算机操作智能体'],
'AI基础设施':['AI芯片','GPU','国产算力','推理优化','AI编译器','算子优化','模型训练平台','推理服务','数据基础设施','向量数据库','模型部署','算力调度','训练数据平台','AI服务器','高速互联'],
'具身智能':['人形机器人','机器人基础模型','VLA','灵巧手','机器人操作','机器人仿真','机器人数据采集','自动驾驶','具身大模型','机器人控制','机器人强化学习','移动机器人','机器人传感器','机器人末端执行器','机器人训练平台'],
'AI for Science':['AI制药','蛋白质设计','材料科学AI','科学智能体','自动化实验','生命科学基础模型','分子生成','AI生物计算','AI化学','AI物理','AI细胞模型','AI基因组','自动化实验室','AI抗体设计','AI药物研发'],
'垂直行业AI':['金融AI','医疗AI','教育AI','法律AI','工业AI','企业级AI','营销AI','AI SaaS','AI客服','AI销售','AI财税','AI设计','AI办公','AI供应链','AI医疗器械']}
EVENTS=['融资','离职创业 团队','产品发布 开放测试','首批客户 商业落地','开源模型 招聘 路演']
def expand():
 s.migrate()
 with s.db() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS coverage_shards(keyword text,sector text,start_at date,end_at date,status text NOT NULL DEFAULT 'uncovered',limitation text NOT NULL DEFAULT 'Browser search has no verified month filter; local date attribution only',PRIMARY KEY(keyword,start_at))''')
  today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date();total=0
  for sector,terms in GROUPS.items():
   for term in terms:
    for event in EVENTS:
     kw=term+' '+event;total+=1
     c.execute('INSERT INTO search_keywords(keyword,layer) VALUES(%s,%s) ON CONFLICT DO NOTHING',(kw,sector))
     c.execute("INSERT INTO daily_schedules(kind,target) VALUES('keyword',%s) ON CONFLICT DO NOTHING",(kw,))
     active=c.execute("SELECT 1 FROM collection_jobs WHERE kind='keyword' AND target=%s AND status IN ('queued','running','blocked','retry','paused')",(kw,)).fetchone()
     if not active:c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end,task_key) VALUES(%s,'scope-20250101-v1','keyword',%s,'2025-01-01T00:00:00+08:00',now(),%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),kw,'history:'+hashlib.sha256(kw.encode()).hexdigest()))
     month=datetime.date(2025,1,1)
     while month<=today:
      nxt=(month.replace(day=28)+datetime.timedelta(days=4)).replace(day=1)
      c.execute('INSERT INTO coverage_shards(keyword,sector,start_at,end_at) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(kw,sector,month,min(nxt,today+datetime.timedelta(days=1))))
      month=nxt
  # Name-only registry entries cannot be sent to an author URL.
  c.execute("UPDATE daily_schedules SET enabled=false WHERE kind='account' AND target IN (SELECT id FROM source_accounts WHERE profile_url IS NULL)")
  c.execute("UPDATE collection_jobs SET status='blocked',blocked_reason='STABLE_PROFILE_ID_REQUIRED' WHERE kind='account' AND target IN (SELECT id FROM source_accounts WHERE profile_url IS NULL) AND status<>'running'")
  c.execute("UPDATE collection_jobs SET status='queued',blocked_reason=NULL WHERE kind='keyword' AND blocked_reason LIKE 'DISCOVERY_ADAPTER_NOT_IMPLEMENTED%'")
 print(json.dumps({'generated_combinations':total,'sectors':{k:len(v) for k,v in GROUPS.items()}}))
if __name__=='__main__':expand()
