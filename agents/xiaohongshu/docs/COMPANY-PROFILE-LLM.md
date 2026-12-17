# 原文证据企业档案模块（接入中）

本目录保存开发与验收材料。档案接口已接入现有 `/entities` 页面，
历史回填正在按批次执行。新增企业的本地匹配入队已接入API生命周期，
持续自动模型调用尚未启用，不能将本地入队等同于自动抽取完成。

## Provider

`LLMProvider` 提供 `generate_structured`、`extract_company_profile`、
`classify_company_sector`、`analyze_note_text`、`analyze_image_ocr`、
`validate_business_evidence`。各方法接收 `prompt, payload, validator`。
validator为必填后端验证函数，失败不得发布结果。

默认 `LLM_PROVIDER=existing_account` 复用既有服务端账号。
更换兼容API时，设置任意其他provider名称、完整API根地址（例如包含 `/v1`）、
API key、模型名称。协议支持 `chat_completions` 或 `responses`。
密钥仅从环境变量读取。不会将密钥、请求头或供应商原始错误写入调用记录。
非本机地址要求HTTPS。JSON提示词配合后端验证，无需供应商原生JSON Schema支持。

`last_call` 保存模型、尝试次数、耗时及供应商返回usage。
现有账号接口通过可选metadata返回响应usage；供应商未返回时记为null。
早期调用没有捕获usage，不能事后虚构。统计只汇总已记录的真实usage，
并另报缺失调用数。实际费用未获账单证据时亦为null，不能解释为零。

## 执行

在配置已有小红书数据库环境且将原小红书目录、项目根目录加入PYTHONPATH后：

```powershell
python -B company_profile_worker.py init
python -B company_profile_worker.py step 20
python -B company_profile_worker.py drain
python -B company_profile_worker.py pause
python -B company_profile_worker.py resume
```

init为全部现有企业建立任务，相同公司及输入哈希不重复入队。
step获取专用数据库锁后按公司处理；pause仅阻止下一次调用，不终止正在执行的请求。
drain连续运行20家公司一批的step，直到队列耗尽、暂停、预算边界或授权/HTTP错误。
PROFILE_BATCH_TOKEN_BUDGET控制每批保守用量预留：UTF-8输入字节加输出预留，再乘最大尝试数。
这不是准确Token计量，也不是全局费用上限。旧账号接口尚不执行输出Token硬限制，
因此预算是调用准入规划边界，不能作为最终账单或实际Token上限证明。
进程异常退出后，下一次成功持锁的worker恢复未完成任务。
已合并或被原系统拒绝的主体保留为excluded；无正文/OCR的主体为missing_evidence。

## 数据与回滚边界

新结果写入company_profile_current、company_profile_versions；队列和调用日志分别为
company_profile_jobs、company_profile_calls。旧企业分类及原文表保持原状。
已完成隔离恢复演练，541条企业、22714篇笔记、54019条图片证据恢复成功。
原始企业、笔记正文和图片证据的备份与生产哈希对比无缺失、无修改。
停用新流程使用pause，保留版本和证据；不得通过删除原表进行回滚。

## 待完成

全量历史回填正在执行；增量处理接入、全局持久化预算、旧账号输出硬限制及完整验收仍未完成。
JSON Schema、业务证据校验及现有目录前端已接入，仍需全量数据质量审计。

## 输出与审计

`company_profile.schema.json` 定义模型响应；后端还会验证每段引文是否在指定unit中、
企业ID是否一致、图片定位、官方/创始人身份是否有可信输入标记，及分类是否有业务证据。
形状校验与原文匹配不等于语义归属正确，需按真实结果继续抽查。

`company_profile_metrics.py` 输出 `acceptance-progress.json`；
`audit_profile_evidence.py` 输出 `evidence-audit.json`。
覆盖率以未合并、未被原系统拒绝的有效企业为分母；历史记录总数另外保留。
没有全文/OCR的企业留在missing_evidence，模型不能处理的字段保持空值。
缺失年份的月日或相对时间不会被补成虚构发布日期。

API：`GET /api/entities/profiles` 支持q、sector、offset；
`GET /api/entities/profiles/coverage` 返回覆盖率与可见字段；
`GET /api/entities/profiles/{company_id}` 返回字段证据、创始人和版本对照。
