# Xiaohongshu Research Evidence Service — 实际交付状态 2026-11-10

独立模块，复用 xhs_venture PostgreSQL 和 raw_notes；原工作台与正文核验队列未替换。没有重新搜索小红书或收费调用。

## 已运行
- 本机 API http://127.0.0.1:18788/docs 。search 默认15条、最大20条，仅检索已有正文与OCR；缺少图片列表不等于零图片。
- POST /api/research/xhs/search ：{"query":"融资","limit":15}
- GET /api/research/xhs/notes/{note_id}
- GET /api/research/xhs/notes/{note_id}/images
- GET /api/research/xhs/evidence/{evidence_id}
- GET /api/research/xhs/images/{image_id}/evidence
- POST /api/research/xhs/refresh：仅幂等登记已有图片，不声称搜索或OCR已完成。
- MCP stdio 启动：D:\Program Files\python\python.exe -X utf8 -B D:\YanXu\investment-agent\xiaohongshu-intelligence\research_evidence\mcp_stdio.py
- 提供 xhs_research_search/get_note/get_evidence/get_image_evidence/refresh 五个工具，已真实测试 initialize、tools/list 和 tools/call。
- image_index 从0开始；原文与坐标完整保留。OCR置信度不是事实置信度。
- 重新登记/本地OCR：运行 service.py；候选抽取运行 joint.py。失败及过期租约可恢复；哈希缓存避免重复OCR。
- 1条真实笔记、8张图片、142个OCR文字块；规则筛选均为C类，未人工确认高价值A/B类。真实缓存复用1次，模型token0。细节见ACCEPTANCE及FIELD-VERIFICATION JSON。
- 两条图中融资陈述保存为候选，位置为第2张与第6张图片。联网得到的是媒体转述，不能据此宣称融资事实核实通过。

## 未完成，不属于通过验收
新图片列表发现与下载、表格行列/合并单元格、图表标注值、架构箭头、完整双通道语义抽取、图文冲突识别、企业归一化、原始公告核验、正式UPSERT与定时增量仍未打通。对应任务保持等待或PARTIAL，不能当作完成。
本次真实存量只有新闻/人物图文，未覆盖要求的8类验收样本。视觉模型尚未接通；原文字模型授权此前过期。当前API未挂入18777原服务，使用独立18788，不改变原页面。

## 依赖与选型核查
本机已有RapidOCR的ONNX模型；补齐opencv-python-headless 4.10.0.84、shapely 2.2.0、pyclipper 1.4.0到D盘.multimodal-deps。没有外部视觉模型付费，也未安装PaddleOCR/PP-Structure；后者需要单独部署与真实表格评测。
参考项目页面已实际访问：
https://github.com/xpzouying/xiaohongshu-mcp （Apache-2.0，页面声明）
https://github.com/Algovate/xhs-mcp （MIT，页面列有搜索/详情；图片URL下载描述属于发布功能，不能据此推定详情图片提取完整）
https://github.com/NanmiCoder/MediaCrawler （本轮未完成源码与商业条款审查，不引入）
https://github.com/PaddlePaddle/PaddleOCR （本轮仅方案调研，未宣称运行PP-Structure）
开源代码许可不代表平台数据保存或再分发授权；仅使用历史合法获取副本。
