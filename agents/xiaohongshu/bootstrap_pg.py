"""创建小红书 Agent 的独立数据库与角色，并把连接串写入本目录 .env。

管理连接串来源（按优先级）：
1. 环境变量 XHS_PG_ADMIN_URL
2. 环境变量 DATABASE_URL
3. 仓库根目录 .env 里的 DATABASE_URL
4. PGHOST / PGPORT / PGUSER / PGPASSWORD（默认 127.0.0.1:5432，用户 postgres）

只会新建 `xiaohongshu_venture` 这个库和同名角色，不碰任何既有库。
"""
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent

for extra in (ROOT.parent / '.local-deps',):
    if extra.is_dir():
        sys.path.insert(0, str(extra))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import conninfo_to_dict  # noqa: E402

try:
    from dotenv import dotenv_values
except ImportError:  # 没装 python-dotenv 时退回手写解析
    dotenv_values = None


def read_dotenv(path):
    values = {}
    if not path.is_file():
        return values
    if dotenv_values is not None:
        return {k: v for k, v in dotenv_values(path).items() if v is not None}
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, val = line.partition('=')
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


out = ROOT / '.env'
if out.exists():
    raise SystemExit('Existing .env preserved — 删除本目录 .env 后重跑才会重建。')

admin = os.getenv('XHS_PG_ADMIN_URL') or os.getenv('DATABASE_URL')
if not admin:
    admin = read_dotenv(REPO / '.env').get('DATABASE_URL')

if admin:
    cfg = conninfo_to_dict(admin)
else:
    cfg = {
        'host': os.getenv('PGHOST', '127.0.0.1'),
        'port': os.getenv('PGPORT', '5432'),
        'user': os.getenv('PGUSER', 'postgres'),
        'password': os.getenv('PGPASSWORD', ''),
    }
    print('[提示] 未找到 DATABASE_URL，改用 PGHOST/PGUSER/PGPASSWORD 连接管理库。')

cfg['dbname'] = 'postgres'
password = secrets.token_urlsafe(32)
dbname = 'xiaohongshu_venture'

try:
    with psycopg.connect(**cfg, autocommit=True, connect_timeout=8) as conn:
        exists = conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', (dbname,)).fetchone()
        has_role = conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (dbname,)).fetchone()
        if exists or has_role:
            raise SystemExit('数据库或角色已存在；未做任何修改。若 .env 丢失请手动恢复连接串。')
        conn.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(sql.Identifier(dbname), sql.Literal(password)))
        conn.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(dbname), sql.Identifier(dbname)))
except psycopg.OperationalError as exc:
    raise SystemExit('\n[错误] 无法连接 PostgreSQL：%s\n请确认服务已启动，并在根目录 .env 配置 DATABASE_URL。' % exc)

from urllib.parse import quote  # noqa: E402

host = cfg.get('host', '127.0.0.1')
port = cfg.get('port', '5432')
url = 'postgresql://%s:%s@%s:%s/%s' % (dbname, quote(password), host, port, dbname)
out.write_text('XHS_DATABASE_URL=%s\n' % url, encoding='utf-8')
print('[ok] 已创建独立库 %s 与角色，连接串写入 agents/xiaohongshu/.env（不显示密码）。' % dbname)
