# 登录分享网关：固定域名与服务器部署契约

此文件说明本轮新增配置和隔离测试范围。未取得服务器、域名或执行远程上线前，不能把部署配置或测试通过称为已获得固定线上地址。现有Windows科研服务、数据库、临时分享进程及其网址没有重启或替换。

## 部署参数

| 参数 | 当前本机默认 | 独立Linux服务器示例 |
|---|---|---|
| RT_SHARE_RUNTIME | D:/ResearchTechnologyIntelligenceAgent-runtime | /srv/research-runtime |
| RT_SHARE_PUBLIC_ORIGIN | 未设置，继续读取原临时隧道状态文件 | https://research.example.com |
| RT_SHARE_UPSTREAM | http://127.0.0.1:18790 | http://api:18790 |
| RT_SHARE_BIND_HOST | 127.0.0.1 | 0.0.0.0，仅隔离容器网络 |
| RT_SHARE_FORWARDED_ALLOW_IPS | 127.0.0.1 | 172.29.90.2/32，Caddy精确地址 |

示例域名不代表已注册或已经上线。固定origin须为明确HTTPS DNS主机，可显式带合法端口；不接受路径、尾部斜杠、查询、fragment、凭据、通配符或IP字面量。标准443端口和主机大小写会规范化。显式origin优先于旧public-url.json，旧临时文件不能更改服务器接受的域名。

上游只接受本项目约定的api、localhost、127.0.0.1三个主机，端口必须18790；请求参数、Cookie、Authorization和转发请求头不能选择目的地。原API要求的Host仍由网关固定为127.0.0.1:18790。上游不使用系统代理，不跟随跳转，继续限制正文大小和读取时间。

## 反向代理与登录边界

只有Caddy公开80/443；网关18791、管理API18790及PostgreSQL端口不发布到公网。Caddy应使用部署文件约定的固定私有IP，网关只信该精确地址的转发scheme/client信息；不接受星号、全网或整个容器网段作为可信代理。/32、/128写法会归一化为单一地址。

当绑定0.0.0.0时，固定HTTPS origin和显式可信反代IP两者都必须设置，否则启动失败。公网HTTP、非登记Host、不同Origin、null Origin仍被拒绝；同源表单采用same-origin响应策略，Cookie仍为Secure/HttpOnly/SameSite=strict。只读API允许清单及所有管理写入拦截保持不变。

默认是单进程网关，会话仅保存哈希且8小时到期；退出立即失效。密码哈希可随部署迁移，网关重启后需重新登录。多个网关副本或多进程不能共享当前内存会话，需另行实现公共会话存储后才能扩容。

## 登录信息与原账号保留

服务器初始化命令仍为python scripts/provision_share_viewer.py --runtime /srv/research-runtime。它会读取RT_SHARE_PUBLIC_ORIGIN，也可显式传--public-origin。新建说明文件会使用固定服务器地址和服务器独立运行说明；标准输出只含路径，不含密码。

已有auth.json始终保留，不更换原密码或重写旧说明文件。若把本机旧VIEWER-CREDENTIALS.txt一起迁移，它仍可能包含历史临时网址/电脑在线说明；实际服务器网址以固定origin部署配置为准。不得为了修改这段说明而删除旧账号。Linux实现为私有目录0700、新建文件0600，远程上线时仍须核对UID和挂载文件属主。

## 本轮验证与未验收项

原23项登录安全回归和新增13项固定域名、精确反代、容器上游、初始化保留测试，共36项通过，无跳过。使用合成ASGI请求、实际已安装Uvicorn代理中间件和HTTP连接替身，不访问生产数据库或公网，也没有启动或重启运行服务。

回执：../data/acceptance/gateway-fixed-origin-tests-20261105T082109015682Z.json

日志：../data/acceptance/gateway-fixed-origin-tests-20261105T082109015682Z.log

真实Linux容器启动、Caddy证书签发、域名DNS、生产账号文件权限、真实数据迁移，以及断开本机后服务器仍可登录和持续采集，必须在取得实际服务器后分别验收。
