import ast,datetime,json,shutil
from pathlib import Path
root=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence')
backup=root/'runtime/source-backups'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-priority');backup.mkdir(parents=True)
files={name:(root/name).read_text(encoding='utf-8-sig') for name in ['worker.py','browser_executor.py','relevance_rules.py']}
for name in files:shutil.copy2(root/name,backup/name)
old="LEFT JOIN source_accounts sa ON sa.id=j.target AND j.kind='account'"
new="LEFT JOIN source_accounts sa ON sa.id=CASE WHEN j.kind='account' THEN j.target WHEN j.kind='detail' THEN j.cursor->>'author_id' ELSE NULL END"
assert old in files['worker.py'];files['worker.py']=files['worker.py'].replace(old,new)
old="CASE WHEN j.kind='detail' THEN -coalesce((j.cursor->>'research_signal')::int,0) WHEN sa.research_status='priority_candidate' THEN -5 WHEN sa.research_status='promising_candidate' THEN -4 ELSE 0 END,"
new="CASE WHEN j.kind='detail' THEN -coalesce((j.cursor->>'research_signal')::int,0)+CASE WHEN coalesce((j.cursor->>'research_signal')::int,0)<0 THEN 15 WHEN sa.research_status='priority_candidate' THEN -30 WHEN sa.research_status='promising_candidate' THEN -15 WHEN sa.research_status='low_signal' THEN 15 ELSE 0 END WHEN sa.research_status='priority_candidate' THEN -5 WHEN sa.research_status='promising_candidate' THEN -4 ELSE 0 END,\n  CASE WHEN j.kind IN ('account','detail') THEN -coalesce(sa.research_score,0) ELSE 0 END,"
assert old in files['worker.py'];files['worker.py']=files['worker.py'].replace(old,new)
old="'research_signal':item['priority']"
new="'research_signal':item['priority'],'author_id':item.get('author_id')"
assert old in files['browser_executor.py'];files['browser_executor.py']=files['browser_executor.py'].replace(old,new)
files['relevance_rules.py']='''import re
VENTURE=r'融资|获投|领投|跟投|创业|创始|初创|新公司|新团队|离职|首批客户|商业化|订单|收入|开源模型|产品发布|开放测试|公测|路演|Demo Day|孵化|扩招|招聘'
TUTORIAL=r'教程|科普|入门|学习路线|面试|提示词|工具清单|小白|学习顺序|一分钟看懂|零基础|赚钱攻略|赚钱秘籍|注册什么公司|低成本创业'
TECH=r'AI|人工智能|大模型|智能体|Agent|具身|机器人|世界模型|芯片|蛋白质|科学智能|推理加速|多模态|算力|机器学习|自动化科研|VLA'
FINANCING=r'完成.{0,15}融资|获投|领投|种子轮|天使轮|天使[+]轮|Pre.?A|[AB]轮融资'
LIFESTYLE=r'咖啡店|美食|旅游|旅行日记|生活记录|穿搭'

def discovery_priority(title):
 event=bool(re.search(VENTURE,title,re.I));tutorial=bool(re.search(TUTORIAL,title,re.I));tech=bool(re.search(TECH,title,re.I));funding=bool(re.search(FINANCING,title,re.I))
 if tutorial:return -6
 if not tech and re.search(LIFESTYLE,title,re.I):return -3
 if tech and funding:return 10
 if tech and event:return 5
 if funding:return 2
 return 1 if tech else 0
'''
for text in files.values():ast.parse(text)
for name,text in files.items():(root/name).write_text(text,encoding='utf-8')
print(json.dumps({'backup':str(backup),'changed':list(files)},ensure_ascii=True))