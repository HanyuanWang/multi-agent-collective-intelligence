"""Independent session review of HASE's existing52-section source draft."""
import hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DRAFT=ROOT/'data/acceptance/hase-interactive-fulltext-technical-draft-review-ready-20261104T043338097190Z.json'
DRAFT_SHA='956e565ae4893d22e287fa675fbd5597a75319dc7b410beb1c8fe88c909553f3'
INPUT=ROOT/'data/acceptance/hase-pinned-fulltext-read-input-20261104T042604065129Z.json'
INPUT_SHA='f7abcc39484d5e768d47f3e61ce3fbf36cd5207c3f35174efb734d59c8a29ee6'
REASONS=[
 '引言明确列出固定harness引起的评估投机与搜索先验不足，中文没有把研究动机当作实测因果结论。',
 '第3节说明同一Qwen3-8B策略生成解与修改，controller仅验证评审提交；未把外部审计LLM误当作提案器。',
 '引言和3.1都严格区分指导组件和定义正确性的本地评估器，中文保留外部反馈约束。',
 '3.1原文把oracle设为immutable且guaranteed accurate；草稿正确将此标为作者设定并保留未独立验证边界。',
 '3.1与实验表1明确文本分类及金融任务仅改指导组件；4.2.2再次明确financial evaluator固定。',
 '3.2逐项列出ls/cat/grep/replace/overwrite/done；可编辑范围由6节白名单约束，未执行这些源代码动作。',
 '3.3明确局部编辑只影响本轨迹，持久harness只在phase评审后更新。',
 '3.3说明inspect/edit无独立奖惩、必须提交解；PoC奖励取决于编辑后的任务解，中文未把调用工具次数当能力收益。',
 '附录A.3及相邻PoC公式明确同输入的持久harness基线，并说明PoC不是commit规则。',
 'A.3明确接口有效性、去重、任务验证和best reviewed validation score，未把单次PoC最大者等同提交。',
 '3.5要求修更多mismatch且保留接口和非回归用例，oracle仅在phase边界调用，中文忠实。',
 '3.5直接声明当前mismatch一致不保证永久正确，并用后续容差反例解释持续修复。',
 'A.4精确给出200/50/212和22类别；草稿只称文本分类评测，没有临床效能或医疗建议外推。',
 '4.2.1明确训练检索池、验证评审、冻结harness和untouched test，且不允许测试时编辑/重试。',
 'A.4精确列temperature0、chat模板、16384/32768及classification标签解析。',
 'A.4明确最多三次训练尝试、首次正确1/attempt且最终报告关闭重试，未混淆训练与测试协议。',
 '表2的HASE/Qwen3-8B行给出86.98与0.38，标题说明mean±std；标为作者报告，不是本平台统计复算。',
 '表2相邻两行分别86.8和59.4，decoder/harness不同；中文明确配置差异，未声称控制变量因果提升。',
 '表2标题明确MCE/ACE/Meta-Harness来源于Meta-Harness文献，草稿保留二手基线属性。',
 '附录C说明5次独立evaluation使用同一final policy/harness；草稿没有误写成5次训练或5个训练种子。',
 '附录D逐项支持VeRL、GRPO、自适应beta、每次4GPU、3phase及每phase3epoch。',
 '附录D精确支持15 user turns、22000 token cap及FSDP/vLLM切换时KV-cache动机。',
 '4.2.2给出CSI300/10日/2011–19/2020/2021–24及仅训验期搜索，草稿未杜撰更精确的终止日。',
 '4.2.2明确只编辑prompt.txt/pool_viewer.py以及各自用途。',
 'B.1支持754历史成分、2011–2025、每窗口完整300、NaN后150–260及非成交量top50选择。',
 'B.2精确描述逐股随机游走、未来非对称扰动、历史前缀不变性和1e-10容差；草稿没有宣称平台跑过检测。',
 'B.2第二层截断试验针对总长度依赖、负索引绕回等，中文保留方法作用范围。',
 'B.3明确30因子、4个LLM及120/120 CLEAN、另有人审；草稿正确标为作者审计。',
 '4.2.2/结果后续正文明确Qlib、0.0005/0.0015、最低5和9.5%限制；草稿未称实盘交易。',
 '表3逐列六个HASE数值全匹配；4.2.2支持样本外与仿真条件，未独立复现。',
 '表3GPT-OSS-120B六值匹配；正文明确AER/IR较高且RankIC0.0302略低于0.0318，中文没有写成全指标更优。',
 '表3标题直接写Baseline values are referenced from CogAlpha，未冒充当前平台复跑。',
 '4.1.1明确单位正方形、边界/不重叠以及proxy–oracle分歧机制，语义成立。',
 '4.1.1的2.635983及匹配AlphaEvolve均为作者原文；草稿未将SOTA比较改为本平台独立核验。',
 '4.1.1支持遗漏约束、Phase0–1、proxy35.459643与oracle0；中文没有把无效proxy当有效几何分数。',
 '4.1.1及附录E阶段代码支持容差1e-8到1e-12；未声称执行了验证代码。',
 '4.1.2明确N11、单位等边三角形、最小任意三点面积最大化及按外三角形面积归一化。',
 '4.1.2上下文包含Qwen3-8B/VeRL，引用段给32prompt×32轨迹=1024、batch/minibatch32及1epoch。',
 '4.1.2给出FREEZE修复评估器但权重固定，有效分数0.021880，未与FULL混淆。',
 '4.1.2给FULL更新权重、Phase8及有效0.036082，中文对应正确。',
 '附录F phase4代码明确按ic倒序并取10；仅描述代表性代码，没有声称全部阶段都这样检索。',
 '附录G phase1代码直接使用TfidfVectorizer和cosine_similarity；未把症状集合Jaccard与该retrieve路径混淆。',
 '6节直接声明四任务并非穷尽scaling，草稿保留外推限制。',
 '6节明确白名单、分歧门槛和接口限制可拒绝侵入修改，并提出更强静动态测试；中文未变成已实现功能。',
 'A.3公式为max(0,任务奖励减同输入基线)，符号与中文一致，不是新复算实验。',
 '4.1.1明确首次修复加入两约束并对齐2.607072，与最后2.635983清楚区分。',
 '附录G phase2确为词集合交集数除以两文本token数较大者；草稿未误称标准Jaccard分母。'
]
def main():
 raw=DRAFT.read_bytes();assert hashlib.sha256(raw).hexdigest()==DRAFT_SHA;draft=json.loads(raw)
 raw=INPUT.read_bytes();assert hashlib.sha256(raw).hexdigest()==INPUT_SHA;source=json.loads(raw);sections=source['document']['sections']
 assert draft['drafted_by']!='/root/monthly_finish' and len(draft['findings'])==len(REASONS)==47
 coverage=[{'section_index':i,'characters':len(s['text']),'sha256':hashlib.sha256(s['text'].encode()).hexdigest()} for i,s in enumerate(sections)]
 assert draft['read_coverage']==coverage
 decisions=[]
 for i,(f,reason) in enumerate(zip(draft['findings'],REASONS)):
  assert f['quote'] in sections[f['section_index']]['text']
  assert f['claim_type']=='author_reported' and f['independently_reproduced'] is False
  decisions.append({'index':i,'supported':True,'reason':reason,'source_section_index':f['section_index']})
 exp_reasons=[
 '表2行86.98±0.38与accuracy/percent一致；4.2.1、A.4及附录C支撑212测试、冻结单次greedy及相同最终policy/harness5次评估，非5次训练。',
 '表3HASE行第IC列为0.0308；4.2.2/B.1/结果后正文支撑CSI300、10日、2021–2024样本外及Qlib成本/涨跌停仿真。',
 '表3HASE行RankIC为0.0302；条件与IC同一作者实验，未把该数改成CogAlpha原表的0.0814。',
 '表3HASE行ICIR为0.3414，为预测相关稳定性列，未与投资组合IR1.7000混用。',
 '表3HASE行RankICIR为0.3173，保留与其他四预测相关指标各自列位。',
 '表3HASE行AER为0.1435，正文写14.35%，仿真条件和单位比例一致；不称实盘或独立重跑。',
 '表3HASE行IR为1.7000，数值1.7只是尾零格式差异；未声称统计显著性。',
 '4.1.1明确最佳packing score2.635983，边界/不重叠和oracle分歧修复上下文成立；未把35.459643无效proxy当结果。',
 '4.1.2明确N11的归一化最小三角形面积、FULL权重更新组Phase8有效0.036082；归一化定义与条件一致。',
 '4.1.2明确FREEZE权重固定、评估器修复后有效0.021880；与FULL条件及分数不混淆。'
 ]
 assert len(draft['experiments'])==len(exp_reasons)==10
 exp=[]
 for i,(e,reason) in enumerate(zip(draft['experiments'],exp_reasons)):
  assert e['quote'] in sections[e['section_index']]['text']
  assert e['result_origin']=='author_reported' and e['independently_reproduced'] is False
  exp.append({'index':i,'supported':True,'reason':reason,'source_section_index':e['section_index']})
 review={'schema_version':'separate-session-semantic-review-1','created_at':datetime.now(timezone.utc).isoformat(),
  'reviewed_by':'/root/monthly_finish','draft_sha256':DRAFT_SHA,'draft_path':str(DRAFT),'source':draft['source'],
  'status':'approved','decisions':decisions,'experiment_decisions':exp,'independently_reproduced':False,
  'read_coverage':coverage,'read_scope':'All52 original parsed sections, appendices and preserved harness code; no newer appended algorithm block read under this receipt.',
  'review_mode':'independent full-context source/interpretation/metric/condition/origin comparison, not merely substring matching',
  'model_id':'not_exposed','execution_context':'interactive_codex_session','network_requests':0,'external_model_api_calls':0,
  'production_database_mutations':0,'research_code_executions':0,'figures_visually_verified':False,
  'review_flags':[{'kind':'source_version_scope','statement':'Approval is limited to these pinned draft/source bytes. Newly recovered algorithm/listing blocks require separate coverage/retarget checking before full-current-source import.'},
   {'kind':'author_reported_only','statement':'CLEAN judgments, SOTA matches, simulation profits and evaluator correctness remain author reports, not independent reproductions or audited real trading.'},
   {'kind':'uncertainty_scope','statement':'S2D variance describes repeated evaluation with the same final policy/harness. No inference of independent training variance or clinical efficacy is approved.'}],
  'boundary':'Semantic support for47 findings and10 experiments only; no DB publication, latest-source completeness claim, external reference verification or provider receipt.'}
 raw=json.dumps(review,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
 out=ROOT/'data/acceptance'/('hase-independent-semantic-review-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with out.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 print(json.dumps({'review':str(out.resolve()),'sha256':hashlib.sha256(raw).hexdigest(),'findings_reviewed':47,'experiments_reviewed':10,'read_sections':52,'read_characters':sum(len(s['text']) for s in sections),'status':'approved_pinned_source_only'},ensure_ascii=False))
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()