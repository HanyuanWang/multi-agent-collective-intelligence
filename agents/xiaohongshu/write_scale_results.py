import json,datetime
from pathlib import Path
root=Path('xiaohongshu-intelligence');out=root/'runtime/scale-delivery';d=json.loads((out/'report.json').read_text(encoding='utf-8'))
text='''# 大规模历史采集：本轮实际交付与边界

本轮没有进行前端美化。已完成采集调度、预算、模型批处理、来源适配器隔离、任务审计与公开字段核验的代码扩展，并运行了真实批量采集。期间官方安全验证出现后立即暂停；本人验证后经过原会话复查、冷却再恢复。未换会话、换代理、破解验证码或调用付费Qovia。当前状态以下方数据库快照为准。

## 原因与修复

1. 原200详情任务/日和20模型调用/日为本地硬编码，模型已实际停在daily_budget_pause。改为可配置1500详情尝试/日、60次有上限模型调用/日；失败/中断也计预算。不是无限调用或数据规模达标承诺。
2. 旧优先级使一批详情持续排在新检索之前。改为检索、正文、账号、日期、主页轮转；批次审计额外配对搜索和正文读取，共享同一个浏览器锁，无并发轰击。
3. 原6篇深抽且低流量时一篇一调用。新增最多24篇语义筛选，再对高价值笔记6篇深抽，最低批量与最大等待时间防止空转/饥饿。
4. 查明暂时标签连接断开与原首页无响应，正常新开同一个已登录浏览器公开首页恢复，不读取或复制Cookie。随后发生的真实官方captcha则立即停止，不能把运输恢复逻辑用于解除访问控制。
5. 首次账号计划原先只有14天范围，已修复为首次从2025-01-01回溯，成功后增量14天重叠。月度账目单列未知/部分，浏览器并无已验证的任意月份全量检索能力。
6. 任务新增插入数量与结构化次数分开，语义内容哈希不含采集时间；查询计划、真实尝试、返回行、唯一ID、正文入库和模型高价值线索分开统计。

## 检索与来源

生成1056个已做技术别名归组的技术×事件语义检索组，并建立2025至今的月度矩阵。观察到的检索结果集合另用指纹和Jaccard重叠审计；计划组数不等于实际执行数或独立召回数。

已对真实主页进行初步技术/事件上下文筛选，当前数量由下方数据库账号质量统计给出。候选不是已核实身份账号，也不是全部高价值账号；随着模型复核可降级。账号唯一ID、原主页、赛道、最近发现、价值筛选和身份状态分别保存。未披露类别保留unknown，不凭昵称认定机构或创业者。

## 实际快照结果

后台持续运行，不同工具快照可能相差正在收尾的少量任务，以下统一取数据库报告：

'''
for label,key in [('不同查询实际尝试','distinct_searches_executed'),('实际检查唯一账号','accounts_actually_checked'),('原始发现记录','raw_discovery_rows'),('去重发现笔记ID','unique_discovered_note_ids'),('新增正文','new_text_notes'),('新增正文中的模型高价值线索','model_high_value_new_text_notes'),('企业身份已核实','company_identity_verified'),('融资事件已核实','funding_verified')]:text+=f'- {label}：{d[key]}\n'
text+='\n新增数据库行（不等于已核实事实）：\n\n```json\n'+json.dumps(d['physical_row_deltas'],ensure_ascii=False,indent=2)+'\n```\n'
text+='\n数据库总量及账号质量：\n\n```json\n'+json.dumps({'publication_quality':d['publication_quality'],'account_quality':d['account_quality'],'search_outcomes':d['search_outcomes']},ensure_ascii=False,indent=2)+'\n```\n'
text+='''
## 核验与纠错

复查发现141条JSON-LD datePublished随页面打开而变化，不能作为发布时间。已保存纠错前快照及每条旧值，撤回无佐证日期，只保留独立明确日期，其余归属未知。月度统计已重算；不再把这些页面渲染时间计入2026年11月。增加日期、恢复验证、金额归一化、笔记ID、空白标签识别和冷却回归测试，全部33项隔离测试通过。

普通时间词/新闻句子不再由“完成融资”前的字符串自动建企业；已确认的“团队已”“公司已在两个月内”误识别标记排除，原文与历史行保留。公司/项目、投资机构、媒体和大厂类型区分，非创业实体不充入初创企业。

公开核验保存官网/可信媒体原文哈希、URL和字段引句。已实际取得OpusClip官网原文；部分公开检索没有足够结果，保留pending，而不是凭相同名称匹配企业。金额、币种、轮次、投资方和日期逐字段保存匹配/未确认状态；片段匹配不能证明同一融资事件。当前已核实企业和完整融资为0，说明这部分尚未达到目标。

Qovia适配器为disabled_by_user，不是全部任务依赖。浏览器与公开资料核验互相独立；提供商不可用只影响对应任务，不会生成替代数据。

## 文件与边界

- [本轮完整报告](../runtime/scale-delivery/report.md)：逐月/赛道、失败原因、待补采和20条原文样本。
- runtime/scale-delivery/executed_tasks.csv、remaining_tasks.csv：已执行与未执行账目，含游标和失败。
- sources.csv、sample20.csv、field_verifications.csv：真实主页、样本及公开核验证据。
- runtime/query-overlap.json：真实召回集合重叠；runtime/evidence及PostgreSQL保留原始证据。
- 现有页面与API结构保留，新增/api/scale/latest、/api/verification/fields供查询。

查询实际尝试节点、各结果状态由下方数据库指标判定；不能将验证码失败或部分返回称为搜索成功或完整历史覆盖。5000条真实相关笔记、1000条有效线索、300家身份核查企业均未达成，属于后续阶段目标，不能用原始链接/账号数量替代。历史仍为搜索索引部分覆盖，大量发布时间未知，覆盖率分母未知。

验证处理期间，已保存正文的模型复核可独立继续；不会为了达到100测试目标绕过验证码。代码测试使用隔离样本，不写入正式库。最新功能说明见SCALE-ROLLOUT.md。
'''
text+='\n当前浏览器状态：'+json.dumps(d['browser'],ensure_ascii=False)+'\n'
text+='\n100不同查询实际尝试节点：'+('已达到' if d['distinct_searches_executed']>=100 else '尚未达到')+'；不是100次成功或全部历史覆盖。\n'
(root/'docs/SCALE-BATCH-RESULT.md').write_text(text,encoding='utf-8')
print('Saved frozen scale batch results and explicit captcha boundary')
