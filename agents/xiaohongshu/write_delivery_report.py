import json,datetime
from pathlib import Path
root=Path('xiaohongshu-intelligence');d=json.loads((root/'runtime/delivery-live/quality.json').read_text(encoding='utf-8'))
lines=['# 真实笔记原文样本（数据库快照）','','以下笔记在采集时已通过正常浏览器读取可见正文；原始链接可能需要本人登录。不是20条已核实投资事实。','']
for i,n in enumerate(d['samples'],1):
 title=(n['title'] or n['note_id']).replace('[','\\[').replace(']','\\]')
 lines.append(f"{i}. [{title}]({n['original_url']}) — `{n['note_id']}`")
(root/'docs/SAMPLES20.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
report='''# 后台纯文字采集扩展交付

本轮已把仅登记阻塞的worker替换为真实浏览器执行器，并在本人正常登录的专用Chrome中运行验收。既有工作台、数据库和历史证据保留；不复制原浏览器Cookie，不使用反检测、代理轮换、签名绕过或验证码自动处理。Qovia调用和充值均为0。

## 机制

- Open-Agent-Browser.ps1打开本项目专用持久Chrome profile，仅监听127.0.0.1:9228。browser_cdp.py通过本机CDP进行正常页面导航、可见DOM读取和滚动；不读取Cookie/私信/通知。浏览器profile本身保存本人会话，位于runtime且不纳入交付包或Git。
- 每日计划由PostgreSQL持久化，Windows任务XHS-Venture-Intelligence运行API与worker，当前用户登录后恢复。电脑休眠/关闭浏览器/数据库不可用时不能采集，后台不会伪称已检查来源。
- 搜索/账号任务把真实链接和作者主页入discovery_records/source_accounts；详情任务按note_id唯一键去重。正文读取、规则特征、证据、项目候选与模型待核状态入库。内容哈希排除采集时间和临时URL参数。
- 一次搜索按可见滚动批次有界运行，保存滚动位置及已发现ID，可恢复与继续回溯；到预算上限标partial。滚动回放最多30步，不等于全历史完成。正常读取间隔8秒；详情每天200条任务预算，失败最多3次退避；这些是节流边界，不是完整性标准。
- CAPTCHA/访问限制/登录失效锁定暂停，不自动反复请求；保留受限标签供本人操作。/coverage显示原因和“本人已处理验证，重新检查并恢复”按钮。新增Windows气泡提醒入口，同一未解决阻塞不重复通知；系统可能屏蔽气泡，数据库和网页提示仍保存。
- 首次后台中断排查发现：误将创作者中心未登录标签当首页，以及页面渲染期间临时登录浮层。已限定www主页域名并等待正常页面加载；正常加载后仍出现的真实访问限制不绕过。

## 范围与召回

六领域各15个不同技术表达，配5类事件表达，共450个新组合；连同原词共476个关键词。建立2025-01-01至当前日期的按月coverage_shards。浏览器页面没有已验证的任意月份筛选，因此只有完整公开日期才归月，不从笔记ID、图片年份或采集时间推定发布年份。未覆盖/部分覆盖与已发现笔记处理完成严格分开。

前几批使用通用“天使轮”“大模型”等词，含非AI融资和教程内容。已修改优先级为技术×事件组合、六领域轮换；这些宽召回记录保留待相关性复核，不靠删除或改标签抬高有效量。来源表中原21个待定位目标仍保留；新增稳定主页候选与身份已核验账号分别统计。数量不是质量验收。

## 归一与提取

正文证据逐字定位。明确项目表达提取为候选，重复项目名仅作为提及分组，不升级法人主体身份；确认登记号/官网需证据审核。融资中、完成声明、传闻与观点分开，机构会面不计投资。严格事件指纹归并需先解决企业身份并具备可定位字段，多个来源证据关联不等于独立交叉核验。

note_analysis保存赛道词典特征和pending_model_review。新增可选本地模型复核接口：只有XHS_ENABLE_LOCAL_MODEL=1且配置localhost模型时才调用；默认不开启，无外部模型费用路径。当前未配置模型，所以全部模型相关性复核待处理，不宣称完成LLM筛选或提取准确率验收。

## 交付入口

- 页面 http://127.0.0.1:18777/coverage ，API GET /api/quality、/api/browser，POST /api/browser/resume，OpenAPI /docs。
- runtime/delivery-live/tasks.csv：已执行与未执行任务及范围/时间/返回数/唯一数/结构化数/游标/失败原因。
- sources.csv：原始目标与实际主页候选，身份状态分开。
- monthly_coverage.csv、sectors.csv、quality.json：真实月份与赛道分布及缺口。
- notes.csv、notes_text.jsonl、samples20.json及docs/SAMPLES20.md：真实笔记元数据、正文与20条可定位原链接。原始DOM证据runtime/evidence/browser_text。
- worker.py.log、api.py.log为实际后台日志；数据库job_logs保存业务执行过程。export_delivery.py可重新导出当前快照。

## 测试与限制

6项隔离测试通过：验证/登录/访问限制暂停、非限制文本不误判、日期不猜年、融资中不归并、证据引句与事务去重。另以真实浏览器完成搜索→详情→规则特征→证据→PG→前端统计的运行验证。覆盖页数据从数据库计算，无硬编码样本。

尚未通过全量/相关性验收：193个真实主页候选尚未全部筛选为高价值账号；身份核验0；大量笔记日期不完整；模型相关性未复核；7日持续运行未实测；六领域并未等量取得正文；目前只执行少量组合，不等于476个都已执行。所有这些均保留为具体缺口。

'''
report+='## 本次数据库快照\n\n'
report+='| 指标 | 实际值 |\n|---|---:|\n'
for label,value in [('真实正文笔记',d['counts']['raw_notes']),('原始搜索可见行（含重复视口）',d['raw_observations']),('跨任务去重笔记ID',d['unique_discovered']),('实际主页候选',d['stable_profile_sources']),('身份已核验账号',d['identity_verified_sources']),('有效企业/项目候选',d['companies']),('融资声明',d['funding']['total']),('已验证融资',d['funding']['verified']),('已执行关键词',d['attempts']['executed_keywords']),('未知完整发布日期',d['unknown_publication_date'])]:report+=f'| {label} | {value} |\n'
report+='\n按年月与赛道分布：\n\n```json\n'+json.dumps({'years':d['years'],'months':d['months'],'sectors':d['sectors'],'unexecuted_tasks':d['unexecuted_tasks']},ensure_ascii=False,indent=2)+'\n```\n\n后台继续运行，实时数量以覆盖页为准。\n'
(root/'docs/BACKGROUND-COLLECTION-DELIVERY.md').write_text(report,encoding='utf-8')
p=root/'README.md';old=p.read_text(encoding='utf-8-sig');p.write_text('> 最新状态：已接通专用登录浏览器后台纯文字采集，真实验收与限制见 docs/BACKGROUND-COLLECTION-DELIVERY.md；覆盖看板 http://127.0.0.1:18777/coverage 。以下早期记录保留作为历史。\n\n'+old,encoding='utf-8')
print('Delivery report and 20 original-link samples generated from database snapshot')
