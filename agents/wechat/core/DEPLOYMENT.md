# 研序双公众号Agent部署与迁移

本交付采用现有公众号平台、共享原始数据库和两个业务工作台。源码包不包含数据库内容、OAuth令牌、浏览器会话或私有.env；本机D盘数据库及历史证据保持原位。源码包不是可直接带走全部数据的数据库备份。

## 目录必须保持同级

```
investment-agent/
  wechat-intelligence/          # 原采集模块、共享连接配置、原始表迁移
  wechat-collector-core/        # 共享队列、业务投影、增量迁移、说明与验收
  wechat-research-agent/        # 完整研究工作台，默认18781
  wechat-investment-agent/      # 完整创投工作台，默认18782
```

Windows是当前实际验证环境；Alpha派令牌采用Windows DPAPI保管，当前实现不声称支持Linux直接复用该令牌。Python解释器路径通过启动脚本的-Python指定。两个agent-config.json的port必须不同。服务仅绑定127.0.0.1。

## 在现有D盘环境运行

使用当前Python及依赖，不必重复安装或重新迁移：

```powershell
& 'D:\YanXu\investment-agent\wechat-collector-core\wechat_service_control.ps1' -Action start
& 'D:\Program Files\python\python.exe' -B 'D:\YanXu\investment-agent\wechat-collector-core\wechat_deployment_check.py'
```

研究入口：http://127.0.0.1:18781/ 。创投入口：http://127.0.0.1:18782/ 。运行检查器只查配置、依赖、数据库结构和服务健康，不触发采集或授权刷新。

## 新Windows环境或不同Python

1. 解压源码，保持上述同级结构；选择Python虚拟环境。
2. 安装 `wechat-collector-core/requirements.txt`。包内 `requirements-observed.txt` 记录本机实测直接依赖版本，用于对照，不包含系统组件或全部传递依赖。
3. 由数据库管理员在本机安全配置 `WI_DATABASE_URL`，或在wechat-intelligence/.env中配置；参考.env.example，不把凭证贴到聊天、命令日志或源码中。只有这一份共享连接配置，两套Agent不单独创建原文库。
4. 若迁移数据，先另行取得合法数据库备份与证据目录。先在隔离目标数据库中创建pg_trgm扩展，再恢复备份；不得用旧备份直接覆盖仍有新增数据的生产库。原始备份只含原schema，新业务schema需单独备份恢复或通过迁移重建投影。
5. 对尚未拆分的原始数据库，先做源码配置、原schema、任务状态备份。`wechat_split_migration.py`要求备份目录存在manifest.json，phase为BACKUP_VERIFIED，database_sha256与database.dump实际摘要一致。执行前人工核对目标连接。它只添加业务schema与白名单，不改原文。
6. 如需首次从现有正文建立业务投影，再运行 `migrate_wechat_split_data.py`；该操作不是采集，会写业务层。已部署环境不必反复全库重跑。原记录摘要对照会校验原文未改动。
7. 使用自己的讯兔Rabyte Alpha派授权：执行 `python -B wechat-intelligence/runtime/alphapai-lite/oauth_connection.py login`，按照其官方OAuth浏览器流程确认授权。不要复制他人的credentials.dpapi。网页已登录不等于后台已授权，费用与权限由实际账号决定。
8. 用控制脚本 `-Action start -Python '实际python.exe路径'`启动，再运行部署检查器。首次付费采集应限制max_calls并查看实际状态，源码导入成功不是授权成功的证明。

当前未安装登录或开机自启动计划；已启动的服务是独立进程，不依赖Codex继续对话。重启Windows后需要执行启动脚本。脚本不会启动其他科研平台、修改共享数据库服务或开启公网访问。

## 操作路径

- 首页展示各自业务数据；文章库支持数据库关键词搜索、完整性筛选和分页。
- 公众号与来源库仅管理本Agent白名单开关。共享层停用或未匹配的账号不能从这里强行启用。
- 定向采集进入现有collection.html，选来源、关键词、日期与调用预算；当日更新与历史补采均进入持久化队列。
- 每页最多20条目录先保存检查点，正文复用优先。两个Agent对相同账号、日期、分页及缓存周期只复用一份请求响应和原文。
- BUDGET_PAUSED可续跑；授权、配额、限流暂停须先解决实际条件，不能仅改状态当作恢复。
- API的cache_only=true只复用缓存，缺页即CACHE_ONLY_PAUSED，不产生新的Alpha派请求。
- 原完整研究、质量核验、交付与运行页面在管理与历史保留；它们使用历史共享范围，不能当成当前Agent新增成果。

## 接口和证据

HTTP、MCP参数及状态说明见OPERATIONS.md。两个mcp_server.py为stdio只读检索入口，需要对应HTTP工作台在线。研究工具含历史核验链查询；创投工具返回原文披露候选、融资时间线与字段证据。

业务抽取不等于独立核验。Alpha派附带正文未做原文完整性确认时仍保持原状态。当前微信公开HTTP受真人验证限制；普通回退会暂停，不能绕过验证。元宝只有在正常可用且允许时才可接入，本轮实际采集路径未调用元宝。

## 回滚

优先回滚对应代码文件：确认无运行任务后使用core/backups中修改前版本，按Agent重启。保留新业务表和所有原文，不用DROP或旧dump覆盖新数据。若需要回到原工作台，使用原wechat-intelligence部署方式与原端口；先检查端口与授权运行意图。两套新服务的控制脚本仅管理各自run.py，不能批量终止Python或科研服务。

数据库级恢复先留存当前全量备份（包含wechat_intelligence与wechat_agent_business及证据目录），在隔离库演练并核对外键、版本和任务检查点后再确定切换。初始备份恢复验证报告为acceptance/backup-restore-report.json；不能用它证明后来新增业务数据已包含在初始备份中。

## 验收范围

acceptance目录保留真实迁移、20篇分页、增量更新、MCP调用、历史证据、融资归并、浏览器、缓存崩溃窗口和运行中进程故障接管报告。报告中的历史计数对应各自测试时点，以deployment-check.json为最近的部署统计。最终逐项验收仍需核对当前文件和报告，不能只凭源码包生成成功宣称整体完成。
