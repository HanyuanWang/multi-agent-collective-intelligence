"""路由装配：把数据库连接、就绪探测注入到 venture 路由。

就绪探测只回答一个问题——「现在点采集能不能跑起来」，即：
  1. 天眼查 MCP 凭据在（~/.tyc/config.json，且能读到 refresh token）
  2. Node 运行时可用（采集脚本是 Node 写的）
数据库是否建好由 /status 自己再查一次 to_regclass，因为那是运行时状态而不是配置状态。
"""
from .. import db
from .api import build_router
from . import collection


def readiness():
    cred = collection.tyc_credential()
    node = collection.node_binary()
    authorized = bool(cred.get('authorized'))
    ready = bool(authorized and node)
    if ready:
        reason = ''
    elif not authorized:
        reason = '天眼查授权未完成：请先在本机完成一次 MCP 授权（见 docs/TYC-AUTHORIZATION.md）'
    else:
        reason = '未找到 Node 运行时：请安装 Node.js 20+ 或在 .env 里设置 VC_SCOUT_NODE'
    return {
        'ready': ready,
        'mode': 'company_investment_monitor',
        'status': 'READY' if ready else 'NOT_READY',
        'reason': reason,
        'tyc': cred,
        'node': {'available': bool(node), 'path': node},
    }


def enqueue(filters):
    raise RuntimeError('EVENT_FEED_UNAVAILABLE')


router = build_router(db.connection, readiness, enqueue)
