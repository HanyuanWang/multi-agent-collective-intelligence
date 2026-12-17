"""启动本地 API 服务（127.0.0.1:API_PORT，默认 18773）。

用法：
    python scripts/serve.py

启动前会自动应用 backend/migrations 下尚未执行的迁移，
所以第一次跑通就能直接建出完整的表结构，不需要手工 psql。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend')]
os.chdir(ROOT)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env')

if not os.getenv('DATABASE_URL'):
    raise SystemExit(
        '\n[错误] 未找到 DATABASE_URL。\n'
        '  1) 执行 python scripts/bootstrap_postgres.py 自动创建本地数据库；或\n'
        '  2) 复制 .env.example 为 .env 并填入你自己的 PostgreSQL 连接串。\n'
    )

# 应用迁移：失败不阻断启动，前端会显示「数据库未就绪」并把原因带出来，
# 比直接让进程退出更容易排查（例如密码错、端口没通）。
try:
    from os_api import db
    db.migrate()
    print('[ok] 数据库迁移已应用')
except Exception as exc:  # noqa: BLE001
    print('[warn] 迁移未应用：', type(exc).__name__, str(exc)[:200])
    print('       服务仍会启动，但接口会返回 503，直到数据库可用。')

import uvicorn  # noqa: E402

if __name__ == '__main__':
    host = os.getenv('API_HOST', '127.0.0.1')
    port = int(os.getenv('API_PORT', '18773'))
    print(f'[ok] API 监听 http://{host}:{port}')
    uvicorn.run('app:app', host=host, port=port, log_level='info', access_log=False)
