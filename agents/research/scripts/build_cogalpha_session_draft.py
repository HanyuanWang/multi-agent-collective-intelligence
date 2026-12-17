"""Persist this session's full-document CogAlpha interpretation for independent review.

Local immutable files only: no model API, network request, DB write, or research
code execution. Every claim/number points to the pinned original document.
"""
import copy,hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
INPUT=ROOT/'data/acceptance/cogalpha-session-source-snapshot-20261104T042328583594Z-fadf14aa.json'
INPUT_SHA='41d71dcd671b298eade9f381878b648a51063cec17f494a1fb3ada228ac7ea0a'
def main():
 raw=INPUT.read_bytes();assert hashlib.sha256(raw).hexdigest()==INPUT_SHA
 snapshot=json.loads(raw);document=snapshot['document'];sections=document['sections'];findings=[]
 assert len(sections)==97
 section_characters=sum(len(s['text']) for s in sections)
 def finding(kind,statement,index,quote=None):
  text=sections[index]['text'];quote=quote or text;start=text.find(quote)
  if start<0:raise ValueError('Quote absent in section '+str(index)+': '+quote)
  locator=copy.deepcopy(sections[index]['locator']);locator.update(document_section_index=index,char_start=start,char_end=start+len(quote))
  findings.append({'kind':kind,'statement':statement,'section_index':index,'quote':quote,'locator':locator,
    'source_url':document['source_url'],'source_version':'v4','raw_sha256':document['raw_sha256'],
    'claim_type':'author_reported','independently_reproduced':False})
  return len(findings)-1
 problem=finding('research_problem','作者研究如何从高维、低信噪比金融OHLCV数据中，更广泛地发现可解释、具预测能力且具有结构多样性的alpha因子。',0,'Discovering effective predictive signals, or “alphas,” from financial data with high dimensionality and extremely low signal-to-noise ratio remains a difficult open problem.')
 finding('research_problem','作者指出现有神经模型、符号公式及部分LLM方法的搜索范围较窄，期望把结构化金融假设、代码生成与进化反馈结合；这一诊断是论文立场，未经本平台对全部既有研究重新验证。',1,'The key research gap lies in how to evolve LLMs from mere pattern replicators into genuine cognitive thinkers .')
 code=finding('method','CogAlpha把alpha表示为附解释注释与公式的实现代码，将LLM推理、进化搜索、七层任务代理及质量检查组织成循环。',4)
 hierarchy=finding('method','输入原始因子仅有开、高、低、收和成交量；21个任务代理分为七层，每个代理沿自己的探索方向生成因子。',5)
 descriptions=['市场结构与周期层：长趋势、阶段与波动状态变化。','尾部风险与脆弱性层：尾部暴露、崩盘征兆与压力积累。','量价动力层：流动性、方向失衡、量价协同与成交量结构。','价格波动行为层：趋势、反转、区间波动、滞后响应与不对称性。','多尺度复杂性层：回撤恢复形态、分形粗糙性和长记忆。','稳定性与状态门控层：按市场状态控制信号启用，评价时间稳定性。','几何与融合层：K线形态、非线性变换、因子组合及群体行为。']
 for i,description in enumerate(descriptions,6):finding('method','七层架构中的'+description,i)
 finding('method','同一探索方向采用light、moderate、creative、divergent、concrete五种指导改写，分别覆盖最小改写、自然变化、解释拓展、相关新角度及可计算化提示。',13)
 quality=finding('method','质量检查分为代码质量/修复、语义Judge/逻辑改进、实际执行和数值稳定性检查，最后检查时序泄漏；失败代码修复后重检，无法修复者丢弃。',14)
 finding('method','静态与轻量解释器检查覆盖语法、变量、库调用等问题；代码修复处理导入、表达式、类型和不稳定数值操作。',43)
 finding('method','Judge以操作次序、数据流、rolling/TA-Lib使用和经济含义检查因子，逻辑改进代理调整窗口、变换和冗余操作。',45)
 finding('method','作者报告在受限sandbox执行代码，检查NaN传播、上下溢、非法对数和不稳定归一化；这里未执行论文代码或验证sandbox实现。',47)
 leakage=finding('method','作者报告专门的时序泄漏单元测试，检查shift(-1)、rolling错位等未来信息风险；该代码级声明不等于本平台证实全实验不存在选择偏差。',48)
 fitness=finding('method','因子适应度同时采用IC、RankIC、ICIR、RankICIR和MI；同代五项均超过65百分位为qualified、80百分位为elite，并设绝对下限，保留上一代两个elite。',15)
 finding('method','CSI300中qualified的IC/RankIC下限为0.005，ICIR/RankICIR为0.05、MI为0.02；elite为0.01、0.1、0.02。S&P500的MI下限另用0.012，阈值不能跨市场直接混为相同。',50)
 adaptive=finding('method','每代随机选两个有效因子及两个表现最差的无效因子，先分析成败原因，再把分析及适应度反馈写回生成提示。',16)
 evolution=finding('method','Thinking Evolution使用自然语言提示控制代码变异、双亲交叉以及先交叉再变异三种操作，结果回到质量检查，循环直至代数完成。',17)
 model=finding('experiment_design','默认任务、进化及质量检查代理使用gpt-oss-120b；任务/进化温度在0.7至1.2所列六值随机选，质量检查温度0.8、最大token长度4096，默认因子组合预测器为LightGBM。',20)
 pools=finding('experiment_design','默认初始池至少80、父代池最多32、子代至少96；24代分三个8代子循环，每两代注入新因子并保留两个elite；NaN超过30%或未过质量检查者丢弃。',21)
 training=finding('experiment_design','预测器采用rolling step=126；LGBM学习率0.0001、32叶、深度12、L1/L2各1、1000树、feature/bagging各0.8；Ridge alpha=10。论文段落未给出rolling窗口长度。',79)
 stopping=finding('method','除预设迭代步数外，还用相邻两个plateau_win窗口的elite平均表现改变量；当δ≤0.001时停止该岛或该轮。',81)
 datasets={}
 for name,needle,description in [
 ('CSI300','Our experiments are mainly conducted on the CSI300','CSI300中国大盘A股，10日为主且补充30日预测；训练2011-01-01至2019-12-31、验证2020全年、测试2021-01-01至2024-12-01。'),
 ('CSI500','CSI500 (China Securities Index 500)','CSI500中国中小盘流动性股票，10日预测；训练2011至2019、验证2020、测试2021-01-01至2024-12-01。'),
 ('S&P500','Three other datasets from two different stock markets','S&P500美国股票；训练2007至2014、验证2015、测试2016-01-01至2020-12-01。'),
 ('HSI','The HSI (Hang Seng Index)','HSI香港股票，文中报告89只；训练2011至2019、验证2020、测试2021-01-01至2025-12-01，数量不视为当前指数成分独立核验。'),
 ('HSCI','The HSCI (Hang Seng China Enterprises Index)','文中HSCI数据报告509只香港股票；训练2011至2019、验证2020、测试2021-01-01至2025-12-01。保留作者标记，中文指数名称未外部核对。')]:
  paragraph=next(p for p in sections[51]['text'].split('\n\n') if p.startswith(needle))
  datasets[name]=finding('experiment_design',description,51,paragraph)
 data_source=finding('experiment_design','CSI300、CSI500、S&P500由Qlib数据取得，HSI/HSCI由Yahoo Finance取得；全部回测在Qlib执行。数据来源是作者报告，未在此重下数据。',51,sections[51]['text'].split('\n\n')[-1])
 backtest=finding('experiment_design','作者采用top-50/drop-5组合策略，按预测排名持50只、每日最多换5只，开盘成交，开仓费0.05%、平仓费0.15%、每笔最低5元人民币；该费用描述不代表已核验所有市场的真实成交规则。',52)
 baseline=finding('experiment_design','表1比较21个基线：7机器学习、4深度模型、Alpha158/360、AutoAlpha/AlphaAgent及6个LLM；对生成因子的模型，用20个所生成alpha构造多因子组合。',25,'For methods and LLMs that generate alpha factors, we evaluate performance using multi-factor combinations constructed from the 20 generated alphas.')
 metric_ic=finding('method','IC按每天横截面的因子值与后续收益Pearson相关再时间平均；ICIR是IC均值除以其时间标准差，属于信号稳定性指标。',56)
 metric_rank=finding('method','RankIC先对因子值和后续收益排序后做横截面相关；RankICIR衡量RankIC的时间稳定性，不能与投资组合IR混用。',62)
 metric_mi=finding('method','MI衡量因子与后续收益的非线性依赖，用于搜索适应度；主表1的六个结果列没有MI。',65)
 metric_cost=finding('method','AER的输入是组合日收益减基准日收益再减交易成本的净日超额收益。',69)
 metric_aer=finding('method','AER使用日净超额收益均值乘每年交易期数的算术年化；0.1639可读为16.39%算术年化超额收益，不能当作复合年化收益率。',73)
 metric_ir=finding('method','投资组合IR把净日超额收益的均值/标准差再乘年交易期数平方根；与ICIR/RankICIR的分子及用途不同。',78)
 table_findings={}
 table_findings[23]=finding('result','表1在CSI300、10日预测设置下，作者报告CogAlpha的IC=0.0591、RankIC=0.0814、ICIR=0.3410、RankICIR=0.4350、AER=0.1639、IR=1.8999；完整表格亦保留21个比较基线。',23)
 finding('result','作者承认RandomForest的RankICIR例外较高；表1为0.4385，高于CogAlpha的0.4350，因此不能写成六项全部最佳。',25,'The only exception is the Random Forest model, which may be attributed to the fact that the signals generated by Random Forest exhibit highly stable RankIC values with very low standard deviation, leading to a higher RankICIR.')
 table_findings[53]=finding('result','表3依次比较Agent、E、EA、EAG、EAGH；完整CogAlpha的六项最高于所列这些配置，但只加E时IC从0.0300降到0.0219，不能声称每一步每个指标均单调上升。',53)
 table_findings[86]=finding('result','表4只在AgentMarketCycle代理、CSI300/10日任务中改变P/G/H；P32_G24_H2列IC=0.0394、RankIC=0.0625、ICIR=0.3128、RankICIR=0.4364。这个局部敏感性实验不证明全球最优超参。',86)
 finding('result','作者认为不存在跨时期/市场统一最优超参，建议保持配置多样性；默认P32_G24_H8并非表4中最强的一行。',87,'We therefore argue that there is no universally optimal hyperparameter setting across different time periods and market conditions.')
 table_findings[89]=finding('result','表5报告六个数据集—预测期分组：CSI300的10/30日以及其余四个市场数据的10日；CSI300包含Ridge与LightGBM两种CogAlpha组合，其余四组仅展示Ridge。',89)
 finding('result','作者报告65/80的qualified/elite阈值组合优于另两组；这一结论来自正文及图3的文字描述，本草稿未视觉读取曲线或补造图中数值。',94,'As shown in Figure 3 , the threshold pair (65, 80) yields better overall performance.')
 finding('result','流动性因子的演化例子中，初始IC/RankIC为0.0090/0.0061，第一变异0.0073/0.0021被丢弃，后续归一化并tanh的版本为0.0141/0.0087；这是选取示例而非搜索总体分布。',88)
 for index,name in [(91,'factor_lownorm_slopecos_30d_low'),(92,'factor_pressure_drawdown_fisher_10d'),(93,'factor_herd_drawdown_synergy_gate_ema10')]:
  finding('result',name+'示例分别列出训练raw与测试Ridge/LightGBM指标；两种表示及拟合阶段不同，不能直接视为同一原始因子训练—测试相关性完全一致。',index)
 compute=finding('experiment_design','作者报告CSI300单因子生成通常5–9秒，一代约1小时；这是每代时间，不是整个24代搜索总耗时，也不是本平台实测。',82,sections[82]['text'].split('\n\n')[0])
 hardware=finding('experiment_design','作者主实验使用单张H100与本地gpt-oss-120b，并称不产生API成本；这属于论文执行条件，不能当作当前平台推理provider已接通。',82,sections[82]['text'].split('\n\n')[-1])
 innovation=finding('innovation','作者提出把代码级alpha表示、LLM自然语言进化、七层异构探索及多代理质量过滤组合起来，用财经反馈驱动生成；这记录作者的方法贡献，不裁定对所有先前工作的首创性。',4)
 finding('innovation','作者把有效/无效因子的成败总结并入下一代提示，辅以变异、交叉和精英保留，试图减少单纯公式模板重复并提高结构多样性。',16)
 limitation=finding('limitation','作者承认Qlib回测不能完全等同真实交易，LLM随机性使逐次生成同一因子困难，而且大数据会增加处理时间。',34)
 randomness=finding('limitation','论文结果明确来自单轮因子挖掘；随机性会使每次结果不同，不能当作多随机种子均值、置信区间或显著性检验结果。',83)
 live=finding('limitation','真实交易验证被列为未来工作，论文当前回测成果不能被写成已在实盘长期验证。',33,'In future work, we plan to implement our method in live trading environments to further validate its practical performance.')
 finding('limitation','作者要求使用者自行取得金融数据并独立评估生成因子、代码和模型的风险；公开论文不等于平台已经复现数据处理、因子挖掘或回测。',35,'Users of the CogAlpha framework and its related code are responsible for sourcing their own financial data and independently evaluating the risks associated with the generated factors and models in their specific contexts.')
 prompts=finding('method','附录C的可提取文本仅指向公开CogAlpha_Prompt仓库获取更多提示模板；本次未请求该仓库，未将图像化prompt视为已逐字阅读。',96)
 experiments=[]
 for index,anchor in table_findings.items():
  rows=sections[index]['locator']['rows'];data=rows[2:] if index in (23,53) else rows[1:]
  metrics=['IC','RankIC','ICIR','RankICIR','AER','IR'] if index in (23,53) else ['IC','RankIC','ICIR','RankICIR']
  for row_number,row in enumerate(data,2 if index in (23,53) else 1):
   if index==23:method=row[1] if row[0]!='CogAlpha' else 'CogAlpha';dataset=row[2];condition={'horizon':row[3],'model':row[1],'protocol_finding_indices':[datasets['CSI300'],backtest,baseline,model,training]}
   elif index==53:method=row[0];dataset=row[1];condition={'horizon':row[2],'protocol_finding_indices':[datasets['CSI300'],backtest,model,training]}
   elif index==86:method='CogAlpha/AgentMarketCycle';dataset='CSI300';condition={'horizon':'10 days','configuration':row[0],'scope':'single task-specific agent, not entire21-agent system','protocol_finding_indices':[pools,training]}
   else:dataset=row[0];method=row[2];condition={'horizon':row[1],'training_method':row[3],'protocol_finding_indices':[datasets[dataset],training]}
   values=row[-len(metrics):];quote=' | '.join(row);text=sections[index]['text'];assert quote in text
   for metric,value in zip(metrics,values):
    experiments.append({'finding_index':anchor,'section_index':index,'quote':quote,
      'locator':{**copy.deepcopy(sections[index]['locator']),'document_section_index':index,'row_index':row_number,
        'column_index':len(row)-len(metrics)+metrics.index(metric),'char_start':text.index(quote),'char_end':text.index(quote)+len(quote)},
      'metric':metric,'value':value,'value_type':'decimal_as_reported','dataset':dataset,'method':method,
      'condition':condition,'result_origin':'author_reported','claim_type':'author_reported','independently_reproduced':False})
 relations=[{'relation_type':'uses_dataset','target':name,'finding_index':index} for name,index in datasets.items()]
 relations += [{'relation_type':'uses_model','target':'gpt-oss-120b','finding_index':model},
   {'relation_type':'uses_model','target':'LightGBM/LGBMRegressor','finding_index':training},
   {'relation_type':'uses_model','target':'Ridge','finding_index':training},
   {'relation_type':'benchmark','target':'CSI300/10-day21-baseline comparison','finding_index':table_findings[23]},
   {'relation_type':'technical_route','target':'LLM-guided evolutionary code search','finding_index':evolution}]
 notes=[
 {'kind':'interpretation_limit','statement':'作者的code级未来信息检查不能自行排除因子筛选、fitness调参或事后选取产生的数据窥探；本文未建立每一步筛选使用的时期、重叠10/30日标签的purge/embargo或完整rerun日志。这里是审稿待核对问题，不断言已发生泄漏。','supporting_finding_indices':[leakage,training,randomness]},
 {'kind':'reproducibility_gap','statement':'本文通读的文本未建立完整随机种子分布、置信区间或显著性检验；论文明确单轮挖掘。因此表中较高数值不是统计显著性或稳健盈利保证。','supporting_finding_indices':[randomness,table_findings[23]]},
 {'kind':'coverage_limit','statement':'表5并非5数据集×2预测期×2训练器的完整笛卡尔实验网格；不能把已展示六分组外推成所有配置都已测试。','supporting_finding_indices':[table_findings[89]]},
 {'kind':'unverified_material','statement':'完整97个已解析段落、四张数值表及公式文本已读；未视觉核验图1/2/3、嵌入代码图片和附录C提示图，未对引用文献逐一做外部存在性/正确性验证，未执行代码。','supporting_finding_indices':[prompts,limitation]},
 {'kind':'terminology_needs_review','statement':'B.1把HSCI展开为Hang Seng China Enterprises Index，同时描述95%市值覆盖与509只；只保留作者数据标签HSCI，不在本次无联网阅读中裁定其指数中文名、动态成分或授权状态。','supporting_finding_indices':[datasets['HSCI']]},
 {'kind':'evidence_boundary','statement':'对模型、数据、成本和性能的陈述均为作者报告；此草稿独立阅读全文不等于独立复现实验，也不证明官方代码归属、作者所属机构或所有AI成果覆盖。','supporting_finding_indices':[hardware,backtest,table_findings[23]]}]
 coverage=[{'section_index':i,'characters':len(s['text']),'sha256':hashlib.sha256(s['text'].encode('utf-8')).hexdigest(),
  'heading':s['heading'],'locator':copy.deepcopy(s.get('locator',{})),'read_as':'complete_existing_document_text'} for i,s in enumerate(sections)]
 doc={'schema_version':'interactive-fulltext-interpretation-draft-1','created_at':datetime.now(timezone.utc).isoformat(),
  'drafted_by':'/root/monthly_finish','analysis_status':'draft_pending_independent_review',
  'source':{'artifact_id':snapshot['artifact_id'],'version_id':snapshot['artifact_version_id'],
    'raw_sha256':document['raw_sha256'],'paper_key':'arxiv:2511.18850','source_version':'v4','source_url':document['source_url'],
    'source_snapshot':str(INPUT),'source_snapshot_sha256':INPUT_SHA},
  'material_passport':{'origin_skill':'academic-research-suite','origin_mode':'source-pinned fulltext technical interpretation',
    'verification_status':'DRAFT_PENDING_INDEPENDENT_REVIEW','material_type':'published_arxiv_preprint_full_html_text',
    'human_read_confirmation':False},
  'analysis_provider':{'kind':'interactive_codex_session','model_id':'not_exposed','external_model_api_calls':0},
  'read_coverage':coverage,'read_batches':[[0,34],[35,78],[79,96]],'findings':findings,'experiments':experiments,
  'datasets':[{'name':name,'finding_index':i,'source_finding_index':data_source} for name,i in datasets.items()],
  'models':[{'name':'gpt-oss-120b','finding_index':model},{'name':'LightGBM','finding_index':training},{'name':'Ridge','finding_index':training}],
  'conditions':{'training_finding_index':training,'backtest_finding_index':backtest,'stopping_finding_index':stopping,
    'compute_finding_index':compute,'hardware_finding_index':hardware},
  'relations':relations,'review_notes':notes,
  'validation':{'complete_document_sections_read':97,'characters_read':section_characters,'acquisition_declared_characters':document['coverage'].get('characters'),'numeric_tables_read':4,'numeric_cells_retained':len(experiments),
    'quotes_exactly_present':True,'source_locators_retained':True,'deep_analysis_complete':False,
    'production_database_mutations':0,'network_requests':0,'external_model_api_calls':0,'research_code_executions':0,
    'figures_visually_verified':False,'tables_visually_verified':False,'backend_semantic_provider_connected':False,
    'official_code_or_affiliation_asserted':False,'independently_reproduced':False},
  'boundary':'Session draft based on the entire97-section acquired document, not a provider execution receipt or final L3 acceptance. Independent semantic review and a separate additive import are required.'}
 out=ROOT/'data/acceptance'/('cogalpha-session-technical-draft-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
 with out.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 print(json.dumps({'draft':str(out.resolve()),'sha256':hashlib.sha256(raw).hexdigest(),'findings':len(findings),'experiments':len(experiments),'read_sections':97,'characters':section_characters,'database_mutations':0,'external_api_calls':0},ensure_ascii=False))
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 main()