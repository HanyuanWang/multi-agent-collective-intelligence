"""Assemble the completed real collection receipts into a dated handoff."""
import sys,json,csv,hashlib
from pathlib import Path
from datetime import datetime,timezone,timedelta
ROOT=Path(__file__).resolve().parent
BJ=timezone(timedelta(hours=8))

def main():
    folder=Path(sys.argv[1]).resolve()
    def read(name):return json.loads((folder/name).read_text('utf-8-sig'))
    def link(name,label=None):return '['+(label or name)+'](<'+(folder/name).as_posix()+'>)'
    def code(name,line):return '['+name+'](<'+(ROOT/name).as_posix()+':'+str(line)+'>)'
    data=read('article-growth-20261103-212451323320.json');before=data['before'];after=data['after'];b=before['metrics'];a=after['metrics']
    op_path=max(folder.glob('operational-status-*.json'),key=lambda p:p.stat().st_mtime);op=read(op_path.name)
    live_path=max(folder.glob('live-worker-reload-proof-*.json'),key=lambda p:p.stat().st_mtime);live=read(live_path.name)
    if any(r['missing_baseline_ids'] or r['changed_baseline_ids'] or r['hash_key_collision_limits_full_comparison'] for r in op['baseline_preservation'].values()):
        raise RuntimeError('Baseline preservation requires review before reporting unchanged rows')
    scope=read('remaining-history-scope-20261103-212655.json')
    tests=read('regression-article-first-verified.json')
    if not tests['success']:raise RuntimeError('Final regression has unresolved failures')
    bundle=folder/'complete-text-20261103-212636253423.zip';manifest=read('complete-text-20261103-212636253423/manifest.json')
    if manifest['actual_text_files_exported']!=a['full_text_available']-b['full_text_available']:raise RuntimeError('Text bundle does not match fixed snapshot delta')
    months=list(csv.DictReader((folder/'article-growth-20261103-212451323320-months.csv').open(encoding='utf-8-sig')))
    now=datetime.now(BJ);report=folder/('真实采集修复与历史交付-'+now.strftime('%Y%m%d-%H%M%S')+'.md')
    lines=['# 研序：真实采集修复与历史数据交付','',
        '公开文章发现、独立正文采集及持久队列已实际修复运行；微信读书历史与公众号原站正文访问仍受官方验证限制。两年历史未完成。',
        '',f'数据交付固定快照：{after["observed_at"]}。后台运行检查：{op["observed_at"]}；报告：{now.isoformat()}。',
        '', '平台：[研序公众号投研情报](http://127.0.0.1:18780/)。保留根目录原版及 investment-os 完整工作台、历史任务和验收记录。',
        '', '## 实际数据变化','', '| 同一统计规则 | 修复前 | 交付快照 |','| --- | ---: | ---: |']
    for key,label in [('discovered_articles','去重单篇文章线索'),('full_text_available','可读完整文字'),('original_wechat_links_saved','有效公众号原始链接'),('live_wechat_accounts_with_text','实际读取原站文字的公众号标识'),('known_date_in_window','2025年至今已知真实日期文章'),('in_window_full_text_available','2025年至今已知日期完整文字')]:
        lines.append(f'| {label} | {b[key]:,} | {a[key]:,} |')
    lines += [f'| 完整文字 / 全部已知单篇线索 | {b["full_text_available"]/b["discovered_articles"]:.1%} ({b["full_text_available"]}/{b["discovered_articles"]}) | {a["full_text_available"]/a["discovered_articles"]:.1%} ({a["full_text_available"]}/{a["discovered_articles"]}) |',
        '| L1 已验证公众号原站整篇 | 0 | 0 |','| L2 有明确公众号出处的完整公开转载 | 0 | 0 |',
        '', '新增145份实际完整文字，共787,605字符；旧517份完整文字丢失0。库内原有525条可读记录中的8条团队、介绍、组合页面改作资料，故同规则基线为517；没有删正文。新增文章线索增长快于正文，已知线索完整率下降，不能包装为召回率改善。',
        '', '当前完整文字来源：官网521、其他公开报道或独立内容127、微信原站4、合法本地归档10。官网和媒体没有冒充公众号原文；其中2025年至今已知日期正文381，日期未知或冲突的线索1,161另列、窗口外136另列，不能全部算入两年历史成果。',
        '', '文章L3包括独立报道、部分正文或摘要，不由L3推断全文；每篇另存text_complete、source_kind、acquisition_method、source_url、permission_state。1,546条目录/文档入口/未分类资料及7份独立完整研究文档另列，不计单篇或正文成果。',
        '', '正文包依据已保存本地存储声明导出，未建立发布者再分发许可。每份绑定不可变article_version/document_hash及落盘文本SHA256，权限未明或缺版本证明时仅留元数据。',
        '',link(bundle.name,'下载145篇实际正文（TXT、JSONL、来源与权限索引）')+'；'+link('article-growth-20261103-212451323320.json','逐条数据与失败观察')+'；'+link('article-final-denominator-and-complete-text-proof-20261103-2124.json','去重与新增正文证明')+'。',
        '', '## 八项故障定位与实际修复','', '| 问题 | 真实原因、证据和处理 |','| --- | --- |',
        '| 179主体只有39映射 | 39是旧WeRead稳定标识，不等于39个当前完成独立身份核验的账号；140缺唯一标识。新文章线索允许account_id空、归属PENDING。 |',
        '| 4475月份未转成文章 | 旧月份账本属于旧冻结窗口；140账号缺标识，39的共享历史目录流受验证暂停。月份任务数不是有效检索次数、发表总量或文章数。账号和游标原样保留，新公开检索独立执行。 |',
        '| 历史发现254少 | 254是旧范围内混合来源目录，另6条增量。旧搜索仅RSS并强制mp链接，未稳定保存完整搜索命中/无关结果。本轮207个有回执的实际查询落库（206操作员工具、1独立RSS），2次原结果重解析不再算搜索。 |',
        '| 132仅4可读 | 132是相关混合记录：119官网、9本地归档、4微信，逐条均已有完整文字。4/132是微信原站来源分子与混合来源分母，不是128篇正文失败；原始公众号可读仍4。 |',
        '| 整篇核验0 | 4份微信文字已读，图片/附件未完整核验，故L1为0。没有为增加数字放宽为整篇成功。 |',
        '| 微信读书暂停 | 历史/web/mp/articles实测HTTP200/application/json/-2041/verification_required，非公众号公开URL。公开mp本轮独立一次普通请求HTTP200/text/html却转验证码路径，无正文；两条AUTH_REQUIRED分别保留。未再次请求WeRead。 |',
        '| 身份成为强制前置 | 授权账号历史目录需要合法账号ID；旧preferred_provider=weread分支及调度跳过使公共检索未并行。现discover只选择适配器/入独立搜索，移除相应调度跳过；保存文章不要求账号唯一映射。 |',
        '| 搜索/正文/入库问题 | 新结果先保留标题、摘要、原链接及原搜索证据，再独立抓正文；未知页先作资料。验证码重定向不替换原文章URL，失败读取不覆盖好正文。无现有DB写入故障证据，新写入失败有独立分类/回执；HTTP200空壳、解析失败、403、robots拒绝、429、网络错误分别保存。 |',
        '',link('采集链路132条逐项诊断.md','132条及八项逐条诊断')+'；'+link('article-chain-diagnosis.json','实际行与日志明细')+'；'+link('public-mp-single-probe-sanitized.json','公开mp唯一复验脱敏收据')+'。原验证码HTML不纳入正文交付。',
        '', '关键实现：'+code('wi_article_search.py',138)+'保存真实响应与幂等线索；'+code('wi_worker.py',69)+'保存/分级/提取，'+code('wi_worker.py',197)+'独立公开搜索；'+code('wi_channels.py',328)+'继承来源暂停、独立预算；'+code('wi_recovery.py',68)+'准入；'+code('wi_body_recovery.py',103)+'恢复明确关联的PDF主体；'+code('wi_article_quality.py',88)+'分级与真实分母。',
        '', '真实正文恢复实例：[LSVP File Systems for Agents](https://lsvp.com/stories/filesystemsforagents/)，同URL版本2的未读PDF查看器恢复为版本3完整文字，HTML/PDF均实际200，22/22页、15,574字符，保留官网来源及旧版本，不以重复文章计增长。'+link('lsvp-primary-pdf-real-recovery.json','完整实际任务证据')+'。',
        '', '## 真实检索及剩余回填','',
        '已对39个有旧稳定标识账号及140个未映射主体分别执行一个月份分段公开检索；不是已恢复39个授权历史目录。另23个主题/企业月份查询覆盖19类AI方向及4个企业名，4个反向原始链接查询；搜索命中只按真实发表证据归月，不按查询月份填写日期。',
        '',f'2025-01-01至本次观察包含{scope["source_members"]}主体×{scope["natural_month_intersections"]}自然月交集，共{scope["source_months"]}来源月份；其中{scope["source_months_with_actual_search"]}有本轮实际部分检索、{scope["source_months_not_searched"]}未检索，可验证全量完成0。全部4117来源月份仍缺全量完成证明。旧4475月份记录保留，不改成新窗口的完成数量。',
        '',link('remaining-history-scope-20261103-212655.csv','4117来源月份的实际覆盖与剩余清单')+'。额外8条根工具补充查询保留原回执，不将混合批次结果重复归属于多条查询；另8条P3核验查询独立统计。',
        '', '## 2025与2026逐月真实结果','', '| 月份 | 已发现单篇 | 完整文字 | 原始公众号链接 |','| --- | ---: | ---: | ---: |']
    for r in months:lines.append('| '+r['month']+' | '+r['after_discovered']+' | '+r['after_text_complete']+' | '+r['after_original_wechat_links']+' |')
    lines += ['', '11月截至11月3日本次快照；仅统计真实已知发表日期。转载用其实际转载发表日期另标，不证明公众号原始发表月。新找到的21条公众号链接日期/归属多待核，因此没有强行填入月份。'+link('article-growth-20261103-212451323320-months.csv','含修复前后对照CSV')+'。',
        '', '## 企业与融资抽取、联网核验','',
        '实际重跑5篇新正文：修复日期被当投资方、Pre-A++/+++丢失、多轮总额被当单轮、亿元级被精确化、融资序次被当轮次、产品修饰词被当公司。新active事实已保存，11行旧/中间事实保留；原企业和融资行未覆盖。估值、收入、累计及多轮融资与单轮金额独立。',
        '', '定向run `4dc5272593b419c9cfe32e2331fabbbe`：5主体、10融资、90字段，7份实际来源证据已导入，34旁证、56证据不足、0新增VERIFIED。可信层新增纠错/补齐均0；不能称5家企业或10笔融资全部核实。当前仅身份核实9家，AI业务全口径核实及完整融资事件仍0。',
        '', '| 案例 | 真实纠错和外部核验 |','| --- | --- |',
        '| 自变量 | 保留Pre-A++/+++；2025年5月12日不再当投资方；渶策公告旁证近10亿元A+，媒体支持美团领投/跟投。公告日不冒充交割日，币种无明确披露保持未知。 |',
        '| 千寻智能 | 近20亿按两轮合计；官网5.28亿元人民币Pre-A/P7领投是另一事件，不能偷换验证。 |',
        '| 月之暗面 | 媒体所述5亿美元C轮和43亿美元估值分别保留，缺同轮首方完成日期。 |',
        '| 智谱 | 2024-09-05报道不算2025新融资；数十亿元融资与200亿元估值分开。 |',
        '| Cursor | 产品与开发公司分开；官方/投资方材料区分融资23亿美元、估值293亿美元和收入10亿美元。原文仅裸$时不凭常识补币种。 |',
        '',link('p3-case-verification-results-final.json','逐条旧值、新active事实、引句、来源和修正原因')+'；'+link('p3-targeted-verification-report.md','核验结论与剩余证据缺口')+'；'+link('p3-targeted-trust-results.json','实际字段决策与可信投影')+'。',
        '', '## 后台、检查点和限制','',
        f'当前健康：数据库{op["health"]["database"]}，schema {op["health"]["schema"]}，worker_alive={op["health"]["worker_alive"]}。队列、状态、租约、尝试上限、未处理文章、账号/月/分页游标保存在PostgreSQL；15个定向核验任务实际partial且max_attempts=1。单个来源暂停不阻止其他公开来源。',
        '',f'最后重载后，已有{len(live["actual_complete_body_jobs_after_reload"])}篇新的实际HTTP200完整正文保存成功，并写入{len(live["new_runtime_pacing_states"])}个真实来源域名的节流状态；核对命令自身未发采集请求。'+link(live_path.name,'新版worker真实执行收据')+'。默认每域至少2秒，并遵守robots crawl-delay/request-rate，跨进程锁及原子状态持久保存；超过短等上限按域保存LOCAL_PACING截止，不伪造上游429。任务自身和域名的截止均满足后才恢复。',
        '', 'Windows任务YanXu-WeChat-Intelligence按每5分钟及用户登录监督，最近检查LastTaskResult=0。当前服务独立于聊天，但依赖电脑开机、联网、当前用户登录，不是24小时云托管。普通英文Bing RSS有真实HTTP200 XML相关命中；中文索引不可靠，操作员web工具不是可离线部署的搜索服务。',
        '', '本日本地官网额度1000→1200、公开正文300→600，已用计数保留；不代表修改上游API额度，未购买服务。AUTH_REQUIRED不随午夜解除；本地QUOTA_EXHAUSTED按北京时间次日预算恢复；真实429只在可用Retry-After到期后有限重试，没有有效时间不自动轮询。',
        '', '| 通道 | 实际状态/限制 | 下次请求条件 |','| --- | --- | --- |']
    for ch in op['channels']:
        condition=ch.get('next_allowed_condition') or '遵守来源robots、有效授权、日预算和已有域名暂停；UNKNOWN未证明可用'
        if ch['channel_id']=='public_wechat':condition='全局状态不代表mp可读；mp.weixin.qq.com域名AUTH_REQUIRED，实际验证/合法授权及一次正常复验成功后恢复'
        lines.append(f'| {ch["channel_id"]} | {ch["state"]}；本日准入已用{ch.get("used") or 0}/'+str(ch.get('daily_limit'))+' | '+condition.replace('|','/')+' |')
    lines += ['', '其他真实失败：robots检查git.littlebell.top返回HTTP429、text/html、无Retry-After，保留RATE_LIMITED且无自动轮询；部分站HTTP403、robots禁止或验证码HTML200独立暂停；HTTP200仍无正文及解析失败只记失败/部分。JSON中的actual_request_sent=null表示无法确认，不伪造成false或200。jobs.network_attempts是预算准入尝试，不等于所有重定向/robots层HTTP包数量。',
        '',link(op_path.name,'各通道、具体失败日志及运行状态')+'；'+link(Path(op['checkpoint_path']).name,'所有未完成任务和搜索分片检查点')+'；'+link('scheduled-supervisor-final.json','定时监督真实结果')+'。检查点包括payload哈希、账号、月份、游标、未处理链接、尝试数、允许重试条件，导出未修改任务。',
        '', '未恢复条件：微信读书历史需要本人完成对应官方安全验证并实际正常复验；公开mp有独立官方验证。授权公众号API/已授权订阅当前缺服务地址、有效授权/凭据及合同额度，不能作为可用备用通道。合法归档可以继续导入。可靠中文历史搜索仍缺独立可部署的授权检索数据源；剩余3938月份不能宣称已自主持续搜索。',
        '', '## 验证、保护和启动','',
        f'最终全套回归{tests["tests"]}项，通过；测试使用mock网络/独立测试schema，不以模拟结果证明来源恢复。首次两项错误为旧单测mock保存后未隔离新增质量查询，已修正测试边界；随后一项旧限流测试只推进域名截止，未推进任务截止，已更新同时满足两个真实条件。原失败报告均保留。'+link('regression-article-first-verified.json','最终回归结果')+'。21:18真实桌面/手机UI无JS错误、无写请求、当时卡片与同次API相同；截图数据1702/645不冒充21:24数据1704/662。',
        '', '保护备份：backups/channel-repair-20261103T120743Z（PG+源码配置）。旧980文章版本、111企业、12融资、1340事实、179范围主体逐行哈希比较无缺失无改动；新版本、事实和验证追加保存，旧报告未覆盖。'+link(op_path.name,'保护比较证据')+'。',
        '', '在项目根目录启动/恢复：`python -X utf8 wechat-intelligence/ensure_running.py`。已有服务无需再启动；`GET /api/health`查看实际worker。新`POST /api/article-search`只创建明确来源、时间和provider分片，返回actual_search_executed=false，实际检索后才计成果。web_tool_bridge未执行分片保持NEEDS_OPERATOR_SEARCH，不标完成。',
        '', '部署过程仅在任务排空且核对专属PID后重载，恢复部署临时暂停的原任务；既有91份独立PDF及2条坏链接的人工暂停未解除。后续运行可能继续产生增量，本报告和145份正文包固定对应21:24:36快照。',
        '',f'正文包SHA256：`{hashlib.sha256(bundle.read_bytes()).hexdigest()}`。']
    report.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'report':str(report),'data_snapshot':after['observed_at'],'complete_text_delta':a['full_text_available']-b['full_text_available'],'final_tests':tests['tests']},ensure_ascii=False))

if __name__=='__main__':main()
