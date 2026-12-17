"""Local relevance ordering only; never discard discovered notes or raise access rate."""
import re
AMA=re.compile(r'(?<![a-z0-9])ama(?![a-z0-9])|ask\s*me\s*anything|有问必答|问我任何问题',re.I)
AI=re.compile(r'(?<![a-z])AI(?![a-z])|人工智能|大模型|智能体|机器人|具身|(?<![a-z0-9])(?:AI4S|RSI|VLA|LLM)(?![a-z0-9])|模型自进化|端侧|推理',re.I)
VENTURE=re.compile(r'创业|创始|联创|团队|融资|投资|产品|开发|招聘|招募|科研|研究|技术|开源|模型|公司|Demo|founder|startup',re.I)
def fetch_priority(title,body=''):
 title=title or '';body=body or '';both=title+'\n'+body
 if AMA.search(title):return 100 if AI.search(both) else 60
 if AMA.search(both) and AI.search(both):return 80
 if AI.search(title):
  if re.search(r'融资|创始人|联创|公司|投资|建联|(?:回国|离职).{0,5}创业|产品发布|团队招募|开源|Demo',title,re.I):return 90
  return 50 if VENTURE.search(title) else 40
 if VENTURE.search(title):return 30
 return 10

def prefer_fetch(backlog,high_backlog,step):
 # Urgent bodies first; otherwise preserve one discovery slot per eight steps.
 # Metadata-only low-priority backlog must not starve remaining AMA sources.
 # A 2000-record safety brake remains; comments and navigation pacing are unchanged.
 return high_backlog>0 or backlog>2000 or (backlog>50 and step%8!=1)
