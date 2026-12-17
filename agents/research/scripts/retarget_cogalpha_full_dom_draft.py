"""Create an immutable full-DOM149-section CogAlpha draft after all source reading."""
import copy,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DRAFT=ROOT/'data/acceptance/cogalpha-upgraded-session-technical-draft-20261104T050434590440Z-73b9d054.json'
DRAFT_SHA='afeb34b35374126e4920b2e0484a2c32491e2875a0b323d40796866c796ed181'
INPUT=ROOT/'data/acceptance/cogalpha-full-dom-session-input-20261104T053015331710Z-253c678c.json'
INPUT_SHA='5a278872e197f4f53c367c337e167dff15931daa7391da99646393b822dcc7f6'
def main():
 raw=DRAFT.read_bytes();assert hashlib.sha256(raw).hexdigest()==DRAFT_SHA;draft=json.loads(raw)
 raw=INPUT.read_bytes();assert hashlib.sha256(raw).hexdigest()==INPUT_SHA;source=json.loads(raw);doc=source['document'];sections=doc['sections'];assert len(sections)==149
 draft['source']={k:source[k] for k in ('artifact_id','version_id','raw_sha256')}
 draft['source_context'].update(source_snapshot=str(INPUT),source_snapshot_sha256=INPUT_SHA)
 draft['supersedes_draft']={'path':str(DRAFT),'sha256':DRAFT_SHA,'original_retained':True}
 draft['created_at']=datetime.now(timezone.utc).isoformat()
 def quote(index,start,end=None):
  text=sections[index]['text'];a=text.index(start);b=text.index(end,a) if end else len(text);return text[a:b].strip()
 def add(kind,statement,index,evidence):
  text=sections[index]['text'];start=text.index(evidence)
  draft['findings'].append({'kind':kind,'statement':statement,'section_index':index,'quote':evidence,
   'locator':{**copy.deepcopy(sections[index]['locator']),'document_section_index':index,'char_start':start,'char_end':start+len(evidence)},
   'claim_type':'author_reported','independently_reproduced':False,'source_url':doc['source_url'],'source_version':'v4','raw_sha256':source['raw_sha256']})
  return len(draft['findings'])-1
 contract=quote(130,'The input ‘DataFrame‘ has a MultiIndex','Each function must:')
 contract_index=add('method','Base Agent提示词明确DataFrame虽用(date,ticker) MultiIndex，但调用前已经按ticker分组，每个输入为单只股票时间序列；输出须为同索引、与函数同名的pd.Series。这是声明的输入输出契约，未独立验证调用日志。',130,contract)
 chronological=quote(142,'The input DataFrame has a MultiIndex','— ### Evaluation Guidelines:')
 add('method','Judge提示词再次明确单股票输入，并要求日期从早到晚排列，以检查rolling、shift等操作是否只依赖截至当前行的数据；这是检查要求而非平台已运行验证。',142,chronological)
 env=quote(130,'• "np"','Coding Guidelines:')
 env_index=add('experiment_design','作者生成提示词列出的预导入库版本为NumPy2.2.6、pandas2.2.3、SciPy1.15.3与TA-Lib0.5.1，另有内建math；这记录提示词环境，不代表本平台安装或重现实验。',130,env)
 add('method','Base Agent把成功及失败因子的Observation→Cause→Fix摘要作为{effective_CoT}/{ineffective_CoT}动态占位输入，并要求新因子区别既有因子、避免未来信息与冗余；这些是生成指导，不是模型推理质量已被证明。',130,quote(130,'### Analysis of Effective Factors','— ### Requirements:'))
 add('method','BarShape提示词以10日远期收益为目标，要求把K线几何、实体对称和影线关系转为连续可解释指标，避免只给离散形态标签。',132,quote(132,'Please generate','— ### Analysis of Effective Factors'))
 add('method','Composite提示词要求融合互补信号、去噪和正交化，避免简单线性平均或相加；这是候选设计方向而非某种组合已优于基线的实验证明。',134,quote(134,'Please generate','— ### Analysis of Effective Factors'))
 add('method','MarketCycle提示词要求从日频OHLCV探索周期、节律和相位变化，以10日远期收益为目标，并避免仅使用常见均线交叉或标准趋势指标。',136,quote(136,'Please generate','— ### Analysis of Effective Factors'))
 complexity=quote(138,'### Hard Complexity Constraints','### Code Format Specification')
 add('method','Code Quality提示词限定单一主题、最多5个逻辑步骤，超过3步须在docstring说明必要性，禁止冗余变换和主题混合。这些约束不等于所有实际生成代码都已符合要求。',138,complexity)
 add('method','Code Repair提示词只允许使用schema中列出的列，把失败函数和运行错误作为输入，并要求修复可执行性与数值稳定，同时保留简洁、可解释的单主题结构。',140,quote(140,'Below is the schema','— ### Requirements:'))
 add('method','Logic Improvement提示词以Judge拒绝理由{dynamic_feedback}为修改依据，要求修复经济含义与逻辑，且仍限制单主题和最多5步骤，而非任意增加装饰性堆叠。',144,quote(144,'The following Python function','### Requirements:'))
 add('method','交叉提示词给出两个父因子，要求组合其核心信号、避免简单相加并产生可解释的新交互；“潜在更强预测力”是生成目标，不是此次会话复现的效果。',146,quote(146,'Your task is','— ### Requirements:'))
 add('method','变异提示词要求保留原因子的核心直觉、产生概念上有继承关系但明确不同的变体，可尝试非线性变换、窗口、归一化、交互和平滑；这些操作是候选指导，未在此执行。',148,quote(148,'Your task is','— ### Requirements:'))
 for f in draft['findings']:
  text=sections[f['section_index']]['text'];assert f['quote'] in text
 flag=draft['review_flags'][2]
 flag.update(kind='runtime_contract_not_independently_verified',statement='作者提示词已明确按ticker预先分组、每个输入为单只股票，并要求日期升序；不能仅凭片段内缺groupby断言跨股票混用。本会话没有运行调用日志，故仅未独立核验实际运行是否遵守已声明契约。',section_index=130,quote=contract,locator=copy.deepcopy(sections[130]['locator']),supporting_finding_indices=[contract_index,contract_index+1])
 for f in draft['review_flags']:assert f['quote'] in sections[f['section_index']]['text']
 draft['read_coverage']=[{'section_index':i,'characters':len(s['text']),'sha256':hashlib.sha256(s['text'].encode('utf-8')).hexdigest()} for i,s in enumerate(sections)]
 draft['read_inventory']=[{'section_index':i,'heading':s['heading'],'locator':s['locator']} for i,s in enumerate(sections)]
 draft['read_batches'].extend([[109,128],[129,148]])
 draft['conditions']['prompt_input_contract_finding_index']=contract_index;draft['conditions']['prompt_environment_finding_index']=env_index
 for note in draft['review_notes']:
  if note['kind']=='unverified_material':note['statement']='已读全部149个canonical块，包括所有40个新增恢复容器、10份完整提示正文、12个代码/模板块及四张数值表；未视觉核验图像、访问外链仓库、逐一外部验证引用文献或执行研究代码。附录提示词是已读DOM文本，不再误称不可读图片。'
 draft['validation'].update(complete_document_sections_read=149,characters_read=sum(r['characters'] for r in draft['read_coverage']),
  acquisition_declared_characters=doc['coverage'].get('characters'),recovered_dom_blocks_read=40,complete_prompt_bodies_read=10,
  numeric_cells_independently_semantically_reviewed=False,deep_analysis_complete=False)
 draft['gaps']=['No independent experiment/code execution or visual image verification',
  'This final draft still requires independent per-finding and numerical/condition review before additive import',
  'The public external prompt repository and cited-reference corpus were not independently fetched/verified',
  'Paper-declared runtime contract and dependency versions were not independently reproduced',
  'No connection of a background inference provider is implied by this session draft']
 draft['boundary']='149-section full canonical text read in this session, including all recovered prompts; draft only. Author-reported findings and experiments are distinct from separately labeled analyst inference, and neither is independent reproduction.'
 raw=json.dumps(draft,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8');p=ROOT/'data/acceptance'/('cogalpha-full-dom-session-technical-draft-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 print(json.dumps({'draft':str(p.resolve()),'sha256':hashlib.sha256(raw).hexdigest(),'source':draft['source'],'findings':len(draft['findings']),'experiments':len(draft['experiments']),'read_sections':149,'read_characters':draft['validation']['characters_read']},ensure_ascii=False))
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()