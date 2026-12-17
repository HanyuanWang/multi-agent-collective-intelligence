# 固定域名与独立服务器部署包

此目录是现有科研平台的服务器部署源，**尚未在远程服务器运行验收**。当前没有已授权服务器、域名或购买预算，因此没有创建付费资源、迁移生产数据库、停止本机采集或宣称固定网址已经上线。现有本机服务与临时分享入口继续保留。

部署范围包括 PostgreSQL 18.6、原科研网页/API、六类持久队列 worker、登录只读网关、Caddy HTTPS；不是静态镜像或空数据库演示。服务器上的 Docker 必须设为开机自动启动，服务使用 `restart: unless-stopped`，登录后的网页不再依赖用户电脑。网关只允许科研读取，API/PG不开放公网端口。

## 配置与结构

目标主机需Docker Engine/Compose v2、Python3.11+与venv支持。Docker实际安装与开机自启动应在选定服务器上按官方系统文档完成；本轮没有执行主机安装。宿主迁移工具仅需python-dotenv，不必把全部采集依赖装到宿主（业务依赖装在容器）：

```bash
python3 -m venv /srv/research-deploy-tools
/srv/research-deploy-tools/bin/python -m pip install 'python-dotenv>=1,<2'
. /srv/research-deploy-tools/bin/activate
```

从项目根执行，Linux服务器运行以下命令：

```bash
python deploy/server/configure.py --hostname research.your-domain.com --email owner@your-domain.com
```

它只创建新的 `deploy/server/.env`，生成独立64位十六进制数据库密码且不打印；既有配置拒绝覆盖。真实 GitHub/分析服务凭据只能从本科研项目按需安全迁移，不能借用其他应用的授权。未配置分析服务仍保持真实等待，不阻止元数据和原文持续入库。

默认宿主目录分别是 `/srv/research-runtime` 与 `/srv/research-postgres`，不要与现有其他应用共用PG目录。先为runtime准备UID10001拥有的目录（新服务器专用目录；不要对其他服务目录执行）：

```bash
sudo install -d -o 10001 -g 10001 -m 700 /srv/research-runtime
sudo install -d -o 10001 -g 10001 -m 700 /srv/research-runtime/data /srv/research-runtime/source-archives
sudo install -d -o 10001 -g 10001 -m 700 /srv/research-runtime/work/tmp /srv/research-runtime/work/spill
sudo install -d -o 10001 -g 10001 -m 700 /srv/research-runtime/private/share-login
python deploy/server/preflight.py
```

`preflight.py`只读检查Linux、Docker Compose、私有env权限、反代固定IP、路径映射和磁盘余量。它不会展开打印真实环境变量。初始数据规模参考2026-11-05：public生产表/TOAST/索引目录约24.14GB，运行资料约6.24GB，原始档案约4.55GB；不是最终备份大小，也不含所有WAL/合成schema。首轮导入还要保留dump、传输档案和恢复工作空间；默认要求至少80GiB可用空间。服务器购置规格和费用必须另行确认，160GB SSD只是起步容量参考。

网络隔离：PG仅database网络；API在database与api_bridge；网关在api_bridge与viewer；仅Caddy发布80/443并连接outbound。viewer默认172.29.90.0/28，Caddy172.29.90.2、网关172.29.90.3；只信任Caddy精确IP的转发头。若目标Docker网络冲突，必须一起改subnet与两个IP并复验；不能信任`*`。六worker通过outbound访问真实上游并沿用迁移队列的分页、限流、失败重试与检查点。

镜像构建只包含白名单源码、网页、配置和迁移，不上传 `.env`、用户数据、原始全文、运行凭据、源码备份或其他应用。专用 `Dockerfile.dockerignore` 在传输构建上下文前排除它们。源PG已核实18.6，默认目标`postgres:18.6-bookworm`；PostgreSQL 18卷挂载 `/var/lib/postgresql`。首次服务器验收要记录实际镜像digest，此处未伪造未拉取的digest。

源库实际设置是TimeZone=`Asia/Shanghai`、DateStyle=`ISO, MDY`、encoding=`UTF8`、collation/ctype=`C`。env、数据库`-c`参数、初始化locale和应用TZ明确保留这些值；preflight拒绝静默换成UTC或其他locale，restore在写入前核对源manifest与目标实际设置。否则`CURRENT_DATE`与`date_trunc('day',now())`会改变已有日预算边界。源库不会为迁移而被修改；PostgreSQL初始化参数也不会替换既有cluster的locale，不匹配就停止。

## 准备迁移（本机保持运行）

先创建源码白名单传输包，避免SCP整个目录夹带真实.env、备份和10GB资料：

```powershell
python deploy/server/build_source_bundle.py --output "D:/ResearchTechnologyIntelligenceAgent-runtime/migration-exports/UNIQUE-SOURCE-RELEASE.tar.gz"
```

通过已核对指纹的SFTP/SCP上传该源码包，在服务器的新发布目录解包、核对`SOURCE-MANIFEST.json`各文件SHA，再创建私有env。之后可构建镜像并只启动空的独立数据库，**不要启动API或workers**：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml build
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml up -d database
```

本机只读预览导出计划，不会导出大库：

```powershell
python deploy/server/export_snapshot.py --pg-dump "D:/AIInvestmentResearchOS-runtime/postgresql/pgsql/bin/pg_dump.exe" --target-id research.your-domain.com --output "D:/ResearchTechnologyIntelligenceAgent-runtime/migration-exports/NEW-UNIQUE-DIRECTORY"
```

确认目标服务器可用后，命令追加`--apply`才实际创建public-only自定义格式dump和逐文件SHA256资产包。导出不读取/修改investment-os数据库，不导出明确的synthetic测试schema；它们仍保留在原库。pg_dump和逐public表计数使用同一个导出的MVCC快照，数据库原文/版本/关系/队列ID及原Windows路径字符串不重写。HTTP限流和缓存迁移，Windows宿主管理日志与临时文件明确排除且仍留本机；真实任务日志在public表和acceptance回执中一起迁移。现有登录hash可迁移，明文密码说明不会打包。

资产包覆盖runtime的`data`与`source-archives`，每个源文件在归档读取时计算SHA、核对大小/mtime；途中变化会保留失败回执，不能当最终切换。无覆盖恢复逐成员核对路径、字节数、SHA；拒绝绝对路径、目录逃逸、软链接、tar设备文件与不一致的已有目标文件。原源文件及失败导入文件均保留。

## 最终切换窗口

1. 保存本机现状、计划任务定义、源码与数据库/原文证据清单。准备可回退的新服务器地址。
2. 精确暂停本科研服务宿主/Windows计划任务的自动重启，再停止其六worker及本机管理写入口。不能仅kill六worker：`service.py`会重新拉起。不要停止共享PostgreSQL或其他应用。保留全部队列、requested_action、检查点和旧报告。
3. 在新唯一导出目录运行上面的导出命令，追加`--final --apply`。工具若仍见任何`research-technology:*`客户端连接会拒绝，且不会替你杀进程或修改任务。最终源冻结后的dump/原文最后增量才是切换候选；早先运行中的seed不能冒充最终一致备份。
4. 通过已核对SSH主机指纹的SFTP/SCP传输`manifest.json`、`research-public.dump`与`research-assets.tar`到服务器私有目录。不要把dump/凭据放在webroot或对象存储公开桶。
5. 目标只运行database，先只读核验再执行恢复：

```bash
python deploy/server/restore_snapshot.py --manifest /srv/research-transfer/manifest.json
sudo /srv/research-deploy-tools/bin/python deploy/server/restore_snapshot.py --manifest /srv/research-transfer/manifest.json --apply
```

恢复工具核验传输SHA，拒绝非空public schema，按实际TOC处理`pg_trgm`扩展依赖（仅当dump未携带扩展定义时预创建）。新PG数据库本来已有public namespace；实测源schema-only custom TOC确实带有`SCHEMA - public`。工具只把这一条CREATE定义从受控`--use-list`注释掉，COMMENT、扩展、表、索引、数据和其他TOC条目全部保留；将列表复制到本项目数据库容器的唯一`/tmp/research-package-restore-<hex>.toc`后使用。保持`--exit-on-error`，不忽略其他错误、不DROP schema或使用`--clean`。之后核对所有public表与源MVCC快照的计数。失败目标保持现场；重试应使用新的专用空PG目录，不覆盖或自动清理失败目录。

6. 先启动只读API和认证网关，保持六worker未启动：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml up -d api
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml --profile maintenance run --rm viewer-init
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml up -d gateway
```

迁移过旧登录hash时保留原密码；provision不会覆盖原凭据，旧说明文件也作为历史保留。固定网址以新`RESEARCH_HOST`为准。Windows路径通过`RT_STORED_PATH_MAP`只读映射到容器持久目录；原库字符串和证据SHA保持原样。运行路径审计并实际读取GIM三篇全文、版本与实验引用，不能只验证网页能打开：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml exec -T api python scripts/audit_server_storage_paths.py --hash-large-files
```

该脚本是有界抽样，归档较大时按实际原始文件完整重算SHA；抽样通过不能冒充所有文件都已独立核验。导入资产包则对每个成员核验SHA。未知根映射必须显式报告，禁止用改写历史JSON掩盖丢文件。

7. 将已有域名A/AAAA记录指向服务器，核对80/443及Caddy证书自动续期所需连通性，再启动固定网址：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml --profile public up -d caddy
```

在外网浏览器验收未登录401、有效登录、搜索/全文/证据/版本、禁止管理写入、退出失效、移动布局。确认实际DNS与证书后才把正式链接交付给别人。云端管理API如需维护可通过SSH执行或额外私有隧道，不能开放18790/5432代替权限系统。

8. 本机采集仍停用，启动云端六worker：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml --profile workers up -d historical normalization fulltext github linking incremental
```

原生worker恢复过期租约并从原检查点继续；不重建历史队列或清零失败/预算。检查六role心跳、真实任务推进、原始URL/版本/入库时间、GitHub限额等待和至少一次周期采集成功。**心跳正常不等于来源采集成功。**最后在本机停止服务的状态下，由外部网络再次读服务器并等待一次后台任务推进，才满足“电脑关机仍可查看/更新”的部署验收。

如果云端切换失败，先停云端workers，保留云端新增记录，再恢复原本机宿主和原任务定义；不可同时运行两套独立provider限流队列，也不可拿旧本地库覆盖云端新增成果。原本机数据库、原文和临时分享记录均不删除。

## 运维与备份

检查容器/健康及最近日志：

```bash
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml --profile workers --profile public ps
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml logs --since 30m --tail 200 incremental github fulltext gateway
```

Docker日志限制每容器5份×10MB；原生任务日志/证据仍在PostgreSQL与持久资料。此包没有伪称已配置云端告警、异地备份或SLA。服务器/云账号就绪后需设置加密备份目标与空间告警，实际验证恢复。Linux上独立备份public（不在Windows PowerShell中用文本重定向处理二进制dump）：

```bash
umask 077
mkdir -p /srv/research-backups
backup_tag=$(date -u +%Y%m%dT%H%M%SZ)
docker compose --env-file deploy/server/.env -f deploy/server/compose.yaml exec -T database pg_dump -U research_technology -d research_technology -Fc --no-owner --no-acl -n public > "/srv/research-backups/research-$backup_tag.dump"
sha256sum "/srv/research-backups/research-$backup_tag.dump" > "/srv/research-backups/research-$backup_tag.sha256"
```

dump成功退出后才登记备份成功；正式调度脚本要检查退出码并报警，不把部分dump当成功。全文/原始快照资产及私有登录hash也需要加密备份；仅数据库备份不等于资料完整可恢复。没有默认删除/保留期清理，任何清理须明确授权。

## 本轮验证边界与参考

本轮只有Python、归档往返/路径安全、配置与compose结构检查；当前Windows环境未安装Docker/WSL，不能宣称镜像已build、Caddy已签发证书、Linux恢复/断点续跑或外网正式服务已通过。具体受验证的源与用例见data/acceptance/server-deployment-package-*回执。公网网关兼容另见 `docs/GATEWAY-SERVER-CONTRACT-20261105T082330213863Z.md`。

依据：[Docker构建上下文与专用ignore文件](https://docs.docker.com/build/concepts/context/)、[Caddy自动HTTPS/DNS与端口条件](https://caddyserver.com/docs/automatic-https)、[PostgreSQL官方镜像及18目录布局](https://github.com/docker-library/docs/blob/master/postgres/README.md)。
