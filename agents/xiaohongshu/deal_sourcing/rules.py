"""Conservative local discovery and evidence-based triage; never an investment rating."""
import re, unicodedata

THEMES = {
 'RSI': ['RSI','递归自我改进','自进化','自我进化','自动化科研','科研智能体','AI Research Agent','recursive self improvement'],
 '具身智能': ['具身智能','机器人','机器人数据','人形','灵巧手','VLA','世界模型','robotics','embodied'],
 'AI for Science': ['AI for Science','AI4S','科学智能','AI制药','蛋白质','材料发现','成果转化','生命科学','drug discovery'],
 'AI芯片': ['AI芯片','GPU','推理加速','推理优化','模型部署','AI编译器','算子优化','算力','半导体','芯片','inference'],
 'AI Coding': ['AI Coding','代码生成','编程智能体','企业级Agent','企业级AI','智能体','AI Agent','coding','开发工具']
}
BAD_NAMES = {'公司','企业','团队','项目','创业','融资','近日','今年','去年','据悉','机器人','人工智能','大模型','智能体','AI','项目团队'}
INSTITUTION = re.compile(r'大学$|学院$|研究院$|实验室$|基金$|资本$|创投$|投资管理|投资合伙')

def norm(v):
 return re.sub(r'\s+','',unicodedata.normalize('NFKC',v or '')).casefold()

def valid_name(name):
 return bool(name and 2 <= len(name) <= 70 and name not in BAD_NAMES and not re.search(r'[，。！？；\n]|完成.{0,15}融资|宣布.{0,15}融资',name))

def mentioned(name,text):
 if not name:return False
 if re.fullmatch(r'[A-Za-z0-9 ._+\-]+',name):
  return bool(re.search(r'(?<![A-Za-z0-9])'+re.escape(name)+r'(?![A-Za-z0-9])',text,re.I))
 return name in text

def terms_for(theme,subtopics=()):
 values=[theme,*subtopics]
 for key,terms in THEMES.items():
  if any(norm(key)==norm(v) or any(norm(t)==norm(v) for t in terms) for v in values):values+=terms
 return list(dict.fromkeys(v.strip() for v in values if v.strip()))

def matching_terms(text,terms):
 return [t for t in terms if mentioned(t,text)]

def screen(evidence,matched,verified_theme_match=False):
 supported=[e for e in evidence if e['verdict']=='VERIFIED']
 dims={
  'identity':[e['evidence_id'] for e in supported if e['field_name'] in ('subject','company_name','identity')],
  'technology':[e['evidence_id'] for e in supported if e['field_name'] in ('technology','technical_achievement','benchmark')],
  'team':[e['evidence_id'] for e in supported if e['field_name'] in ('founder','founders','founding_team','team')],
  'product':[e['evidence_id'] for e in supported if e['field_name'] in ('product','product_name','demo','product_url')],
  'commercialization':[e['evidence_id'] for e in supported if e['field_name'] in ('customers','customer','orders','revenue','commercialization')],
  'theme_match':matched
 }
 conflicts=[e['evidence_id'] for e in evidence if e['verdict']=='CONFLICTED']
 if dims['identity'] and (dims['product'] or dims['technology']) and verified_theme_match and not conflicts:level='A'
 elif dims['identity'] and matched and not conflicts:level='B'
 else:level='C'
 gaps=[]
 for key,label in [('identity','主体身份'),('team','创始团队'),('product','产品或Demo'),('technology','技术成果'),('commercialization','商业化')]:
  if not dims[key]:gaps.append(label+'缺少通过字段核验的原始证据')
 if conflicts:gaps.append('存在未解决的字段冲突')
 return {'category':level,'label':{'A':'优先尽调','B':'继续观察','C':'证据不足'}[level],
  'basis':dims,'verified_theme_match':verified_theme_match,'gaps':gaps,'risks':['公开披露不等于到账审计；技术成果存在不等于技术优势已独立验证']+(['证据冲突未解决'] if conflicts else []),
  'due_diligence_questions':[x+'，应索取何种原始证明？' for x in gaps],
  'method':'evidence_rules_v1','is_investment_recommendation':False}
