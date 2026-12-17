"""Small, explicit query synonyms; no embedding or model calls."""
GROUPS=(
 ('机器人','robotics'),('具身智能','embodied intelligence','embodied AI'),
 ('AI for Science','AI4S','科学智能'),('AI Coding','AI编程','编程助手'),
 ('AI Agent','智能体'),('多智能体','multi-agent','multi agent'),
 ('RSI','递归自我改进'),('世界模型','world model'),
 ('大语言模型','LLM','large language model'),('视觉语言动作','VLA'),
 ('蛋白质设计','protein design'),('推理优化','inference optimization'),
)
def terms(query):
 query=query.strip()
 for group in GROUPS:
  if query.casefold() in {x.casefold() for x in group}:return list(group)
 return [query]

def patterns(query):
 # Treat wildcard characters as user text, not permission to match every row.
 return ['%'+t.replace('\\','\\\\').replace('%',r'\%').replace('_',r'\_')+'%' for t in terms(query)]
