"""YanXu VC Studio — 本地 API 服务 + 前端托管。

接口（全部只挂天眼查创投线需要的部分）：
  GET  /api/health                       服务与数据库自检
  GET  /api/health/collector             天眼查授权 + Node 运行时自检
  GET  /api/venture/status               采集就绪状态（含天眼查授权）
  GET  /api/venture/portfolio            全库企业清单（按融资日期倒序）
  GET  /api/venture/agencies             白名单机构与覆盖情况
  GET  /api/venture/vc-weekly            指定采集轮次的快照
  GET  /api/venture/collection/status    最近一次采集任务与凭据状态
  POST /api/venture/collection/run       按起止日期发起采集
  GET  /api/venture/collection/jobs/{id} 轮询采集进度
  GET  /api/venture/companies/{id}/timeline   单家企业的融资时间线

前端（frontend/out/，静态导出的产物）挂在同一个端口上：发布包里前后端只有一个
进程、一个端口。开发时该目录不存在，前端由 `next dev` 在 18770 提供，并通过
rewrites 反向代理到本服务的 /api。

只监听 127.0.0.1；除此之外还用 Host 头校验挡掉 DNS rebinding。
"""
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]

from os_api import db  # noqa: E402  —— backend/ 已由 scripts/serve.py 放进 sys.path
from os_api.venture.integration import router as venture_router  # noqa: E402

app = FastAPI(
    title='YanXu VC Studio',
    description='本地优先的创投机构投资监控工作台',
    version='1.1.0',
    docs_url=None,
    redoc_url=None,
)

app.include_router(venture_router)

_LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1', '[::1]'}


@app.middleware('http')
async def local_only(request: Request, call_next):
    """只接受本机 Host。

    服务本身只 bind 127.0.0.1，但恶意页面仍可通过 DNS rebinding 让浏览器
    把请求送到本机端口；Host 头会是攻击者域名，这里直接挡掉。
    也顺带挡住任何跨源写入（Origin 存在且不是本机地址时拒绝非 GET 请求）。
    """
    host = (request.headers.get('host') or '').split(':')[0].lower()
    if host and host not in _LOCAL_HOSTS:
        return JSONResponse({'detail': 'Local access required'}, status_code=403)
    origin = request.headers.get('origin')
    if origin and request.method not in ('GET', 'HEAD', 'OPTIONS'):
        try:
            from urllib.parse import urlparse

            if (urlparse(origin).hostname or '').lower() not in _LOCAL_HOSTS:
                return JSONResponse({'detail': 'Origin rejected'}, status_code=403)
        except Exception:  # noqa: BLE001
            return JSONResponse({'detail': 'Origin rejected'}, status_code=403)
    return await call_next(request)


@app.get('/api/health')
def health():
    """自检：数据库连通性 + 两张核心表的行数。

    前端顶部状态徽标读这个接口；表还没建时返回 database=false 而不是 500，
    方便安装脚本与用户区分「服务没起来」和「库还没初始化」。
    """
    try:
        with db.connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            companies = conn.execute('SELECT count(*) AS n FROM companies').fetchone()['n']
            events = conn.execute('SELECT count(*) AS n FROM venture_financing_events').fetchone()['n']
        return {'ok': True, 'database': True, 'companies': companies, 'events': events}
    except Exception as exc:  # noqa: BLE001 —— 自检接口只上报，不抛栈
        return {
            'ok': False,
            'database': False,
            'error': type(exc).__name__ + ': ' + str(exc)[:200],
            'hint': '请确认 .env 里的 DATABASE_URL 可用，并已执行 scripts/bootstrap_postgres.py',
        }


@app.get('/api/health/collector')
def collector_health():
    """采集链路自检：天眼查授权 + Node 运行时。"""
    from os_api.venture import collection

    cred = collection.tyc_credential()
    node = collection.node_binary()
    return {
        'tyc': cred,
        'node': {'available': bool(node), 'path': node},
        'ready': bool(cred.get('authorized') and node),
        'config_path': str(collection.TYC_CONFIG),
        'env_node_path': os.getenv('VC_SCOUT_NODE'),
    }


# ---------------------------------------------------------------- 前端托管 ----
# 必须最后 mount：Starlette 按注册顺序匹配，/api 的显式路由先命中，
# 其余路径才落到静态文件。html=True 让 `/` 和 `/companies/` 自动取 index.html。
_DIST = Path(os.getenv('FRONTEND_DIST', ROOT / 'frontend' / 'out'))
if _DIST.is_dir():
    app.mount('/', StaticFiles(directory=str(_DIST), html=True), name='frontend')
