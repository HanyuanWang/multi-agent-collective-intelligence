"""Retarget this session's CogAlpha reading to the full109-section preserved source.

New immutable draft only. Original drafts/source versions remain unchanged.
"""
import copy,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OLD=ROOT/'data/acceptance/cogalpha-session-technical-draft-20261104T043112936694Z-2510a6ab.json'
OLD_SHA='03767a5f665183da04fe43d7b57c0fa8553f5861a699462a91bc9f575818bd53'
INPUT=ROOT/'data/acceptance/cogalpha-upgraded-source-session-input-20261104T045913855875Z-78b247d5.json'
INPUT_SHA='1eb76344acd1064fb9e9044896150fa823a18dfca8a25c5dae7d6e697db7ddd1'
def main():
 raw=OLD.read_bytes();assert hashlib.sha256(raw).hexdigest()==OLD_SHA;draft=json.loads(raw)
 raw=INPUT.read_bytes();assert hashlib.sha256(raw).hexdigest()==INPUT_SHA;source=json.loads(raw);document=source['document'];sections=document['sections'];assert len(sections)==109
 draft['supersedes_draft']={'path':str(OLD),'sha256':OLD_SHA,'original_retained':True}
 draft['source_context']={**draft['source'],'source_snapshot':str(INPUT),'source_snapshot_sha256':INPUT_SHA,'paper_source_url':document['source_url']}
 draft['source']={k:source[k] for k in ('artifact_id','version_id','raw_sha256')}
 draft['created_at']=datetime.now(timezone.utc).isoformat();draft['status']='draft_pending_independent_review'
 fixes={10:('七层架构的几何与融合层侧重K线形态表示和多因子信号融合。',12),
 13:('Code Quality Agent先以静态和轻量解释器检查语法、未定义变量、库调用及潜在运行失败。',43),
 14:('Judge检查操作次序、数据流、rolling/TA-Lib使用，以及金融逻辑和经济含义。',45),
 24:('当δ≤0.001时，作者停止该岛或该轮的进化。',81),
 47:('factor_lownorm_slopecos_30d_low示例列出训练raw指标与测试Ridge指标；这是不同处理/拟合阶段的作者报告。',91),
 48:('factor_pressure_drawdown_fisher_10d示例列出训练raw指标与测试LightGBM指标；这是不同处理/拟合阶段的作者报告。',92),
 49:('factor_herd_drawdown_synergy_gate_ema10示例列出训练raw指标与测试LightGBM指标；这是不同处理/拟合阶段的作者报告。',93),
 58:('附录C.1说明更多提示模板可在公开CogAlpha_Prompt仓库取得。',96)}
 for i,(statement,expected) in fixes.items():
  f=draft['findings'][i];assert f['section_index']==expected;f['statement']=statement
 # Keep each baseline-design claim's complete enumeration and combination rule.
 assert draft['findings'][32]['section_index']==25
 draft['findings'][32]['quote']=sections[25]['text']
 # Rolling-window length is an analyst documentation gap, not an author claim.
 draft['findings'][23]['statement']=draft['findings'][23]['statement'].replace('论文段落未给出rolling窗口长度。','')
 def add(statement,index,quote=None):
  draft['findings'].append({'kind':'method','statement':statement,'section_index':index,
    'quote':quote or sections[index]['text'],'locator':copy.deepcopy(sections[index]['locator']),
    'claim_type':'author_reported','independently_reproduced':False,
    'source_url':document['source_url'],'source_version':'v4','raw_sha256':source['raw_sha256']})
 add('Code Repair Agent处理导入、表达式、类型不匹配和不稳定数值操作，使代码在语法和运行层面可用。',44)
 add('Logic Improvement Agent调整公式结构、窗口和变换，去掉冗余操作，并保留原始因子假设。',46)
 add('Listing1的示例代码计算(high-close)/(volume+1e-9)，返回该因子列；未执行该代码。',97)
 add('Listing2把分子改为high-low，除以volume+1e-9，展示第一种流动性代理变体。',98)
 add('Listing3把abs(close-open)除以volume*close+1e-9，再做tanh有界变换，展示多轮演化后的代码。',99)
 add('Listing4将low/EMA30(low)与收益—量变化的EWMA协方差/方差经soft-sign所得斜率、以及EMA12/EMA48构成的cos_phase相乘；代码使用halflife20和eps=1e-9。',100)
 add('Listing5组合10日价格压力中位数、经clip(-0.999,0.999)后arctanh的20日收益量变化相关，以及252日高点回撤的EMA8和tanh。',101)
 add('Listing6把既有herd因子乘积的tanh、回撤energy因子、sign×tanh门控及K线body ratio的MAD20稳定性权重组合，并按ticker用EMA10平滑。',102)
 add('附录代码模板要求<<function N>>包裹factor_xyz(df)，包含一条清晰思路、短公式和解释注释，复制输入后返回因子列。相同模板在多个代理/检查/进化提示位置重复，不是六项不同科研成果。',103)
 for f in draft['findings']:
  i=f['section_index'];text=sections[i]['text'];start=text.find(f['quote']);assert start>=0
  f['locator']={**copy.deepcopy(sections[i]['locator']),'document_section_index':i,'char_start':start,'char_end':start+len(f['quote'])}
 for e in draft['experiments']:
  condition=copy.deepcopy(e['condition']);idx=e['section_index'];method=e['method']
  if idx==23 and method!='CogAlpha':
   condition['protocol_finding_indices']=[i for i in e['condition']['protocol_finding_indices'] if draft['findings'][i]['section_index'] not in (20,79)]
   condition['baseline_hyperparameters']='not independently established for this baseline; paper-level comparison setting only'
  elif idx==53 and method!='Agent_EAGH (CogAlpha)':condition['protocol_finding_indices']=[i for i in e['condition']['protocol_finding_indices'] if draft['findings'][i]['section_index']!=79]
  elif idx==86:condition['protocol_finding_indices']=[42]
  elif idx==89 and method!='CogAlpha':
   condition['protocol_finding_indices']=[e['condition']['protocol_finding_indices'][0]]
   condition['baseline_hyperparameters']='not established for this individual baseline in the source table'
  e['condition']=condition;e['conditions']=json.dumps(condition,ensure_ascii=False,sort_keys=True)
  assert e['quote'] in sections[e['section_index']]['text']
 draft['read_coverage']=[{'section_index':i,'characters':len(s['text']),'sha256':hashlib.sha256(s['text'].encode('utf-8')).hexdigest()} for i,s in enumerate(sections)]
 draft['read_inventory']=[{'section_index':i,'heading':s['heading'],'locator':s['locator']} for i,s in enumerate(sections)]
 draft['read_batches'].append([97,108]);draft['repeated_template_sections']=[103,104,105,106,107,108]
 draft['review_flags']=[{'kind':'analyst_inference','claim_type':'analyst_inference','statement':'当std20+eps为有限正数时，sign(x)*tanh(x/(std20+eps))非负。因此Listing6门控更接近幅度门控，不能仅凭注释断言其本身保留涨跌方向；这是静态数学推断，未执行代码或复现实验。',
   'section_index':102,'quote':'trend_gate = np.sign(price_change) * np.tanh(price_change / (std20 + eps))','locator':sections[102]['locator']},
  {'kind':'analyst_inference','claim_type':'analyst_inference','statement':'high-close测量收盘相对当日高点的差，单独该式不能确定close-open的正负；作者将其称为price rise的经济解释需与数据/完整实现进一步核对，不能据此断言预测因果机制已成立。',
   'section_index':97,'quote':'df_copy[’price_up’] = df_copy[’high’] - df_copy[’close’]','locator':sections[97]['locator']},
  {'kind':'implementation_scope_not_established','claim_type':'analyst_inference','statement':'部分示例rolling/ewm未在片段内显式按ticker分组；若调用方已分股票则可以成立，多股票输入契约和零成交量边界仍须结合实际仓库和日志核对。本草稿不宣布发现实际泄漏或已复现代码缺陷。',
   'section_index':100,'quote':'log_vol = np.log(df_copy[’volume’] / df_copy[’volume’].shift(1))','locator':sections[100]['locator']}]
 for flag in draft['review_flags']:assert flag['quote'] in sections[flag['section_index']]['text']
 for note in draft['review_notes']:
  if note['kind']=='unverified_material':note['statement']='已读全部109段，包括12个追加DOM代码/模板块和四张数值表；未视觉核验图1/2/3或图像化提示模板，未访问外链仓库、逐一外部验证引用文献或执行研究代码。源Listing是可读DOM文本，不再称其为未读代码图片。'
 draft['validation'].update(complete_document_sections_read=109,characters_read=sum(c['characters'] for c in draft['read_coverage']),
  acquisition_declared_characters=document['coverage'].get('characters'),new_code_listing_blocks_read=12,
  numeric_cells_retained=len(draft['experiments']),numeric_cells_independently_semantically_reviewed=False,
  deep_analysis_complete=False)
 draft['gaps']=['No independent experimental reproduction or visual figure verification',
  '298 numerical cells require separate numeric/condition review; draft retention is not approval',
  'Complete external prompt repository and cited-reference verification were not performed',
  'Background inference provider connection is not established by this interactive session draft']
 draft['boundary']='Source-pinned interactive109-section technical interpretation draft; every imported finding/experiment still requires separate semantic review. Static analyst flags are not author-reported experimental results.'
 raw=json.dumps(draft,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
 out=ROOT/'data/acceptance'/('cogalpha-upgraded-session-technical-draft-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with out.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 print(json.dumps({'draft':str(out.resolve()),'sha256':hashlib.sha256(raw).hexdigest(),'source':draft['source'],'read_sections':len(sections),'characters':draft['validation']['characters_read'],'findings':len(draft['findings']),'experiments':len(draft['experiments']),'analyst_flags':len(draft['review_flags'])},ensure_ascii=False),flush=True)
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()