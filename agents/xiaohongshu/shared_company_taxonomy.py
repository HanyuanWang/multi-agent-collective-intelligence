"""Canonical AI company sectors; legacy labels remain accepted at boundaries."""
VERSION='yanxu-ai-primary-9-v1'
LABELS={'embodied':'具身智能','science':'AI for Science','agent':'AI Agent与自进化',
 'models':'AI基础模型','infrastructure':'AI芯片与基础设施','devtools':'AI开发工具',
 'enterprise':'企业级AI应用','vertical':'垂直行业AI','other':'其他AI技术'}
ALIASES={'AI算力与基础设施':'infrastructure'}
PENDING='PRIMARY_SECTOR_PENDING'
def sector_key(value):
 if value in LABELS or value==PENDING:return value
 return ALIASES.get(value) or next((k for k,v in LABELS.items() if v==value),None)
def sector_label(value):
 key=sector_key(value)
 return LABELS.get(key,PENDING if key==PENDING else None)
def legacy_labels():
 # Existing XHS rows/check constraints use this historic label.
 return tuple('AI算力与基础设施' if k=='infrastructure' else v for k,v in LABELS.items())

# Evidence-profile taxonomy. Legacy interfaces above remain stable during migration.
PROFILE_VERSION = 'YX-AI-1.0'
PROFILE_PARENTS = {'A':'AI基础支撑层','B':'AI核心技术与平台层','C':'AI产品与应用层'}
PROFILE_SECTORS = {
 'A1': 'AI算力与硬件基础设施',
 'A2': 'AI数据与开发基础设施',
 'B1': '通用基础模型',
 'B2': '通用Agent与自进化平台',
 'C1': '具身智能与机器人',
 'C2': 'AI for Science',
 'C3': '垂直行业AI',
 'C4': '通用企业级AI应用',
 'C5': '消费级AI应用',
}
PROFILE_GUIDANCE = """按核心产品、主要对外销售服务、主营业务、客户购买的核心价值、应用场景依次判断。
机器人VLA=C1；蛋白质设计=C2；金融投研Agent=C3；通用Agent构建平台=B2；
AI Coding=A2；通用基础模型=B1；个人AI视频应用=C5。
使用某项技术不等于销售该技术。不得凭名称、标题、技术标签或模型记忆分类。
证据不足或业务冲突时保留PRIMARY_SECTOR_PENDING、候选类别及冲突原因。
旧版其他AI技术不能自动映射为消费级AI应用。
B2需要通用Agent构建、编排或通用执行平台证据，单一深度研究任务Agent不因Agent名称归B2。
客服、营销、HR等通用业务功能不能仅凭客户所属行业归C3；C3需要行业专有产品功能或问题证据。
科研文献检索和报告工具不等于用于科学发现的C2平台。
无法区分企业/个人客户或通用平台/单一应用时保留待分类，不推测商业模式。
分类前必须有产品或服务本身的AI能力证据。使用AI Coding开发普通App不等于App提供AI功能。
普通电子展示硬件、名称含AI或AI产品标签不足以证明具体AI业务，证据不足保留待分类。
教育AI、医疗AI、金融AI等行业专有产品不要求客户必须是企业；面向个人的AI英语导师仍需优先核对C3教育AI，而非仅凭个人用户归C5。
RSI和模型自进化属于B2定义范围，但应核对核心交付物；缺乏通用基础模型或自进化系统证据时保留B1/B2候选。"""

def validate_profile_sector(value):
 if value not in PROFILE_SECTORS and value != PENDING:
  raise ValueError('INVALID_PROFILE_PRIMARY_SECTOR')
 return value

# 旧版 9 类 -> 证据型二级赛道。只做等价映射，不新增推断：
# 旧「AI芯片与基础设施」对应 A1，「AI开发工具」对应 A2，其余一一对应；
# 旧「其他AI技术」没有等价二级赛道（分类指引明确禁止自动归入 C5），保持未分类。
LEGACY_TO_PROFILE = {'infrastructure': 'A1', 'devtools': 'A2', 'models': 'B1', 'agent': 'B2',
                     'embodied': 'C1', 'science': 'C2', 'vertical': 'C3', 'enterprise': 'C4'}

def profile_sector(value):
 """任意历史值 -> 二级赛道代码（A1..C5），无法等价映射时返回 None。"""
 v = str(value or '').strip()
 if v in PROFILE_SECTORS:
  return v
 key = v if v in LABELS else None
 return LEGACY_TO_PROFILE.get(key) if key else None

def profile_label(value):
 code = profile_sector(value)
 return PROFILE_SECTORS.get(code) if code else None

def profile_parent(value):
 code = profile_sector(value)
 return code[:1] if code else None

def profile_parent_label(value):
 parent = profile_parent(value)
 return PROFILE_PARENTS.get(parent) if parent else None

def profile_children(parent):
 return [code for code in PROFILE_SECTORS if code[0] == parent]

def legacy_keys_for(profile_code):
 """某个二级赛道对应的历史键；用于查询尚未回填的旧数据。"""
 code = profile_sector(profile_code)
 if not code:
  return []
 return [key for key, value in LEGACY_TO_PROFILE.items() if value == code]

def legacy_keys_for_parent(parent):
 return [key for key, value in LEGACY_TO_PROFILE.items() if value[0] == parent]
