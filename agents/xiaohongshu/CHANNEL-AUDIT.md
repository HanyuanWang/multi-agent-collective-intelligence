# 数据通道核验记录（2026-11-03）

本次真实HTTP观察及下载文件哈希见 runtime/channel-audit/manifest.json。保存了公开文档和两份MIT许可证；网页文档样例未当作真实笔记导入。

| 通道 | 能力及实际观察 | 费用 | 权限和使用条件 |
|---|---|---|---|
| tongxin929/xhs-mcp | 源码工具支持浏览器登录、搜索、详情、图片下载；用户笔记命令说明为当前用户列表，不能直接证明任意目标账号全量历史 | MIT软件许可；未列API服务收费，需本机运行成本 | 非官方工具；需本人正常登录；软件许可不授予笔记/图片内容权利。本次未登录或复用其他会话 |
| SocialDataX MCP | 公共仓库仅连接文档/桥接层，核心服务私有；详情、用户列表、搜索和视频转写有文档；GET MCP返回405，不是业务验证 | 普通详情10积分=0.10元；列表/搜索通常10积分/页；视频10积分/分钟；以实际points.cost为准 | 业务调用需SOCIALDATAX_API_KEY和额度；官网可登录领取体验额度，具体额度未确认；公开仓库MIT不覆盖私有服务或底层内容。保存/OCR/下游使用授权尚待确认 |
| Qovia | GET详情已实现适配；无密钥真实HTTP401。正文、作者、发布时间、图片、视频字段有文档；接口Beta | 详情0.005美元/成功次；官网称新用户50次试用，是否覆盖该scope须账户确认 | QOVIA_KEY需raw:xiaohongshu；服务明确非官方，不拥有底层内容；公开条款仅摘要，正式条款依合同，保存和OCR权限不能由付费推定 |
| 竹简 | POST详情、分页账号列表、用户搜索有文档；接口地址需要客服分配，未进行业务调用 | 未公开具体单价，需询价 | 需销售开通、专属endpoint和token，需确认内容本地保存及OCR使用权限 |

来源：
- https://github.com/tongxin929/xhs-mcp
- https://github.com/devinchen2014/xiaohongshu-xhs-rednote-mcp
- https://socialdatax.com/api-docs/xhs/
- https://socialdatax.com/
- https://www.qovia.ai/zh/docs/api-reference/raw.xiaohongshu.note/
- https://www.qovia.ai/zh/pricing/
- https://www.qovia.ai/zh/terms/
- https://marketplace.bamboodatalab.com/zh/api/xiaohongshu/note-detail-v1

## 优先试用条件

Qovia接口最明确，优先使用新账户试用额度做一条详情验证，无需先充值。需要用户自行注册并创建具备raw:xiaohongshu的Key，通过本地环境变量QOVIA_KEY提供，不要写进聊天或代码。注册前应核对账户实际协议是否允许该项目的内部研究、正文/图片本地保存和OCR；确认后设置XHS_STORAGE_AUTHORIZED=yes。如果免费额度不覆盖此接口，再确认付费预算；本工程没有自动充值或无限重试。

运行：python -B xiaohongshu-intelligence/pipeline.py <真实24位note_id>。每次仅取一条，详情标价0.005美元，图片请求无供应商API扣费保证，实际请求仍可能产生网络成本。密钥不写日志。原始响应不可变存证；已有笔记发生变化拒绝覆盖。图片逐项记录失败；OCR为可选rapidocr_onnxruntime本地依赖，目前未安装，未验证实际图像识别。本轮没有真实业务密钥，没有真实笔记入库。

## 工程与验收变化

新增pipeline.py、audit_channels.py及证据测试；修复SQLite连接在Windows上未关闭的问题。测试使用隔离临时库，不向真实库插入样本。测试通过：融资中/意见/否定/完成声明分类及图片位置、引句不匹配整笔拒绝入库、相同笔记重复导入。规则提取仅产生待人工复核声明，尚不具备完整主体识别、投资人身份核验、事件合并能力。

原README中“没有详情适配器、没有规则抽取”已被本次代码推进替代；真实端到端MVP仍未通过。后台配置检查并非来源检查；本轮未配置系统自启动。云汉官网HTTP200但返回HTML未发现两个账号ID，仍不能据此升级已核实身份。
