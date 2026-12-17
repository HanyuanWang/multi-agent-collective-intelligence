# 研序研究证据质量层
新增质量层沿用原公众号平台和 PostgreSQL；没有替代根目录或 investment-os。所有新增证据位于 D:\YanXu\investment-agent\wechat-intelligence\acceptance\research-evidence-20261105。

## 页面与 API
- 原研究资料库：http://127.0.0.1:18780/#research
- 字段核验：http://127.0.0.1:18780/#research/quality
- GET /api/research/quality/overview：来源、文章、主题关联、路线条目、摘录、定量条目、正文与摘要分母，含实际SQL。
- GET /api/research/quality/claims：按 topic/document_id/status/cohort 分页检索。正文对应 article_id、不可变版本、段落、字符位置和SHA。
- GET /api/research/quality/claims/{research_id}：原文、量化字段、外部证据及字段修订。
- GET /api/research/quality/cases：四组试点逐条结果，失败/冲突与披露确认并列保存。

## 本地执行
在 D:\YanXu\investment-agent\wechat-intelligence 运行：

```powershell
python -X utf8 -B wi_research_quality.py build-chain
python -X utf8 -B wi_research_quality.py sync-backlog
python -X utf8 -B wi_research_quality.py overview
python -X utf8 -B wi_research_quality.py import --packet D:\合法核验资料\reviewed-packet.json
```

build-chain只追加或补齐原有正文的精确证据链，不访问外网、不把原文摘录升级为事实。sync-backlog保存P0–P3、原始文章/段落检查点、待原始证据条件和有限尝试次数。没有长期可用的授权检索provider时保持NEEDS_OPERATOR_SOURCE，不冒称后台自动联网核实。标题/摘要不生成正文知识。

新014/015迁移由现有启动程序执行；正常服务继续使用既有 ensure_running.py / YanXu-WeChat-Intelligence 定时监督，主机开机联网、当前用户登录及来源允许访问是运行条件。新增核验源不会清除微信、官网或文章正文通道的认证与限流暂停；每日预算原样保留。

## 结果解释
- PRIMARY_DISCLOSURE_CONFIRMED：已对照原始机构、企业或作者的公开披露，只确认确有该项披露及对应口径。
- INDEPENDENTLY_CORROBORATED：不同原始证据链的独立印证；同一研究的论文/公告/转载不构成独立复现。
- FORECAST_SOURCE_CONFIRMED：确认预测出处、时间、对象和情景，不能作为已经发生的市场事实。
- OPINION_ATTRIBUTED：确认观点归属，不能自动判断观点正确。
- CONFLICT：同一可比口径存在明确冲突；不同年份、地域或情景预测并列而不强行合并。
- UNVERIFIED / ACCESS_FAILED：没有足够支持或访问失败；没有查到不等于该主张错误。

HTTP200、工具能打开页面或短引句出现都不足以自动确认整篇文章。工具原始响应、来源绑定与SHA、字段比较、修正原因、数据库入库回执共同构成审阅证据。源页403后暂停该主机；不重试验证码，不更换工具绕过访问控制。全文结构完整、字段核验、独立实验复现和微信公众号原文整篇核验是四种不同口径。

原始 observations、文章版本和历史报告保留；质量降级与字段修订另存。现有列表中的标题/代码/导航等候选不能计入可靠量化结果。定量字段未知的年份、地域、币种和研究对象保留未披露，不凭文章发布日期或美元符号猜测。
