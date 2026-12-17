# 小红书持久流水线

实现位于原有独立模块，不替换根工作台或 investment-os。生产 PostgreSQL、源码、正文和新增审计文件均在 D 盘。现有表及旧抽取结果保留，迁移015/016/017只新增结构和补齐状态。

## 数据流与事实边界

- SEARCH：沿用本人登录的官方页面只读 DOM。`discovery_records`保存每个任务与笔记的关联；`search_discoveries`视图补充查询、时间、平台和任务ID。排名是本次可见DOM中的序号，不代表平台全局排名；旧数据没有排名时保留空值。
- PERSIST：同一事务写原始元数据主记录、发现关联和FETCH任务。异常回滚时没有“完成”状态。以官方路径笔记ID为主键，没有ID的合法公开短链接使用去查询参数后的URL哈希；不会用标题去重，也不会未经解析宣称短链接已对应某个正式ID。
- FETCH：现有浏览器独立读取正文；支持元数据升级正文，旧/新内容及修正原因保存于`raw_note_versions`和`pipeline_changes`。原有完整正文的内容变化只保存版本，不直接覆盖主版本。`FULL_TEXT`表示已获取可见文字正文，不代表图片或视频字幕完整。发布时间仅接受原有可定位日期证据，不从笔记ID、正文年份或采集日期猜填。
- EXTRACT：对已保存模型结果检查主体、类别、连续逐字引句和字段证据，写`candidate_entities`、`structured_claims`、`candidate_events`及证据位置。教程/泛融资/无关分类不生成新候选事件。仅元数据不执行正文事实抽取。没有注册信息的项目不建立已核实法人身份。
- VERIFY：`pipeline_verify.py`实际请求免费Bing RSS并按主体过滤，接着读取公开原文。每次查询、来源URL、正文哈希、证据与字段结果都持久化；搜索摘要不作为事实。返回无关结果、没有结果、HTTP错误都不能证明企业或事件不存在。已知证据来源可独立读取，不依赖Qovia。
- UPSERT：即使UNVERIFIED也保存候选关联；只用精确归一化名称或有证据的已核实别名关联既有企业，歧义不自动合并。`companies.status=candidate`不是法人身份核验通过。不同名品牌和法人名称不得凭同一篇提及就合并。

正式融资继续经过`lead_admission`已有字段核验门槛。相同原始披露锚点复用同一正式事件ID并保留所有来源。候选声明未有足够日期、轮次、金额证据时保持独立，不能强行当作同一融资轮次。`candidate_events`数量是声明数，不是已核实唯一融资事件数。产品或技术引句与融资引句相同，也不能借用融资核验升级产品字段。

## 队列和持续运行

`pipeline_tasks`按note_id、阶段、版本持久化，`pipeline_attempts`记录实际开始/结束/错误。运行任务有10分钟租约，进程退出后可恢复；等待模型的任务进入`waiting_model`，不反复空转。旧浏览器实际尝试以legacy_attempt_id幂等导入原始时间，历史暂存恢复没有可用耗时时显示未知。

`pipeline-policy.json`可配置FETCH/EXTRACT/VERIFY阈值、批量和模型用量。超过阈值时停止新增账号/关键词发现和每日新增搜索计划，继续已有正文、抽取、核验、候选入库。既有1584项计划保留，不作为已执行成果。

独立后台：`pipeline_worker.py`，localhost:18779仅作单实例锁；`XHS-Venture-Durable-Pipeline`每5分钟通过隐藏窗口脚本保活。使用当前Windows用户的已授权本机模型连接。需该用户处于可运行计划任务的登录状态；不复制Cookie或模型凭据。每次启动生成独立时间戳日志，不覆盖旧日志。原浏览器、模型worker和API继续由原supervisor管理。

原模型worker的旧日限额保持93；新增流水线深抽单独有界为每天最多40次（每次最多4条正文），足够消化本轮发现的121条存量模型积压并为失败留余量，统计`model_calls.provider=durable_pipeline_extract`，失败也计入。此限额仅为本机软件配置，不是Qovia免费额度或服务商配额。保留原有模型锁，不打断在途请求。没有授权时只记录阻塞，不编造模型输出；Qovia始终禁用、不充值。

CAPTCHA仅暂停浏览器访问。尚未访问的笔记仍是METADATA_ONLY；只有实际访问失败才标ACCESS_RESTRICTED/FETCH_FAILED。验证码不会阻断合法存量处理。公开来源403/429或验证限制按URL暂停一天，不轮换代理、账号或设备，不自动解验证码。本人完成官方验证后使用原有恢复入口检查与冷却。

## 安装及命令

在D盘模块目录运行Python（依赖沿用项目.local-deps），数据库连接沿用本机私有.env，不放入命令行或日志。

```powershell
python -B -c "import pg_store; pg_store.migrate()"
python -B durable_pipeline.py --stage PERSIST
python -B durable_pipeline.py --stage SEARCH --limit 1
python -B durable_pipeline.py --stage FETCH --limit 1
python -B durable_pipeline.py --stage EXTRACT --limit 25
python -B durable_pipeline.py --stage VERIFY --limit 2
python -B durable_pipeline.py --stage UPSERT --limit 25
python -B pipeline_worker.py --once
python -B pipeline_worker.py --once --no-network --no-model
python -B pipeline_acceptance.py
python -B pipeline_report.py
python -B -m unittest discover -p 'test_*.py' -q
```

SEARCH/FETCH尊重持久暂停和积压阈值，返回false/背压不是执行成功。EXTRACT需要新推理时由后台model_once完成，命令本身不会拿标题编事实。PERSIST恢复现有发现，不能称为新检索。

## API

沿用127.0.0.1:18777及原有页面，FastAPI自动文档`/docs`。

| GET接口 | 内容 |
|---|---|
| `/api/pipeline` | 各阶段任务输入/唯一笔记/成功/失败/积压/实际耗时、真实请求数、状态、最近失败和入库 |
| `/api/pipeline/notes?q=&status=&limit=100` | 原始暂存检索；status可用五种FETCH状态；最多500条/次 |
| `/api/pipeline/candidates?limit=100` | 候选企业事件及原始引句、核验状态、原文链接；最多500条 |
| `/api/pipeline/fields?note_id=实际ID` | 每个金额、轮次、投资方等字面值的字符位置，及status分类的推断标记 |
| `/api/verification/candidates` | 原有人工融资字段核验记录 |
| `/api/browser` | 本人验证需求与持久暂停状态 |
| `/coverage` | 原有风格的数据质量页，新增真实流水线漏斗与候选、暂存检索 |

这些API按查询限额返回，不意味着全库只有500条。原主页默认展示全部暂存分类，正式核验仍有单独筛选。

## 验收限制

`pipeline_acceptance.py`只选择20条真实数据库笔记，不向生产库插入合成笔记。验证码期间只能复用合法取得的17条文字正文，另3条验证元数据保留及正确暂停，**不能宣称20条实时FETCH全链路通过**。测试结果逐条入表并生成独立目录。`test_pipeline_pg.py`在PostgreSQL TEMP表使用真实笔记副本，验证元数据升级、版本、去重及抽取入队，不在正式表插入测试记录。

报告保存每轮新增与累计、阶段状态、真实请求、已有企业原始来源审计、正式披露证据、逐月正文数量和20条真实链接。正文缺失、年份未知、企业身份不明、不同轮次或精度无法对齐均明示，不虚构全量覆盖或核验通过。
