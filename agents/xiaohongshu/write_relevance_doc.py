# Relevant-text extraction deployment notes; counters are frozen from the saved database report.
import json
from pathlib import Path
root=Path(__file__).resolve().parent
d=json.loads((root/'runtime/relevance-run-report.json').read_text(encoding='utf-8'))
text='''# AI创投相关性与模型复核升级

已接通本机已有加密账号授权的gpt-6.1-sol连接，无需新增Key，不打印或复制令牌。仅将已采集公开笔记的ID、标题及正文发送给模型，不发送私信、通知、登录凭据、保密材料或图片。Qovia停用且未充值。

## 真正区分相关性

model_worker.py独立处理PostgreSQL待复核正文，保留每次实际调用、模型名、ID集合、完成/失败/中断状态和证据校验结果。model-policy.json每日最多20次、每批6篇，上限涵盖失败/中断请求；模型额度使用不同于Qovia费用。达到上限后暂停模型复核，待复核内容不伪装已完成。

分类：具体AI创业事件、投资研究观点、行业背景、教程、泛融资、无关、待判断。只有事件/投资观点、价值分不低于65、未明确超出2025起范围的记录计入高价值线索。价值评分不是事实真实性置信度；发布时间未知仍显示未知，不作为已确认范围内数据。

首页及文字库默认高价值视图；可切换待复核/全部原文/教程泛融资背景。原始笔记不删除、不复制凑量。标题只辅助相关性，不能作为融资事实证据。每个引用必须逐字匹配正文；金额、币种、投资方、轮次、创始人、产品各字段逐字出现在对应引句，否则该字段置空。融资中、计划、意向、完成声明、传闻和否定分别保存。

## 来源筛选

source_selection.py按实际已复核正文统计来源。至少1篇通过阈值仅为promising_candidate；至少2篇且高价值占比不低于一半才为priority_candidate。低信号及证据不足来源保留记录，降低定向监控优先级；未复核账号不因昵称/主页存在就升格。公开主页抓取昵称/简介，简介自称官方也不自动核验身份。网页监控表显示研究价值与具体筛选依据。

## 发布时间

publication.py仅采用公开DOM属性、文章日期元标签、公开JSON-LD datePublished以及正常悬停可见日期提示。不从note_id、内容年份或采集时间反推发布时间。publication_evidence保存原值、位置、链接及精度。

明确区分timestamp/day/modified_only/year_unknown。已审计并纠正8条旧规则把编辑日期当首次发布时间的记录；纠正前保存版本及原始日期，原文不覆盖。高价值笔记缺日期时进入publication复查任务；仍不可取得则明确标未知。

## 企业和事件

逐字公司名证据入候选档案，并关联结构化声明；同名项目仅提及分组，不代替法人身份。team/product/technology/commercialization/viewpoint/funding分别提取。structured_claims保存模型调用、字段和原文证据。所有融资及人物关系均unverified；投资机构见面、点赞不自动生成投资关系。

同笔记的重叠证据可关联同一融资事件；跨来源合并仍要求已解决主体及充分事件字段，宁保留待归并项，不按同名或未知金额强行合并。

## 实际运行与边界

浏览器采集、模型复核与API为独立受监督进程；模型复核不因浏览器验证码停止处理已保存正文。浏览器遇验证/访问限制仍锁定暂停并提示，不自动破解。来源和日期复查均走正常可见网页。

11项隔离测试通过，包含凭空金额/投资方清空、融资中不误判完成、标题不能供给正文证据、错误笔记ID拒绝、日期不猜年等。实际已有多批账号模型调用成功、结构化声明入库及前端高价值筛选实测。

尚未独立核实社交媒体融资真实性；账号筛选不等于身份已核验；仍有模型待复核、日期未知、未归并与历史覆盖缺口。后台继续运行，实时数据见 http://127.0.0.1:18777/coverage 。

## 本轮数据库验收快照

```json
'''+json.dumps(d,ensure_ascii=False,indent=2)+'\n```\n'
(root/'docs/RELEVANCE-MODEL-UPDATE.md').write_text(text,encoding='utf-8')
print('Saved relevance/model/date evidence report')
