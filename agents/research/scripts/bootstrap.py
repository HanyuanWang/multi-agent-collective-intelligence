"""Provision a separate database/role on the existing PostgreSQL server.

Reads only the existing connection configuration; never opens investment tables.
The new service subsequently starts with its own .env and does not need investment-os.
"""
import secrets
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
# 兼容可选的本机依赖目录，不存在就跳过。
for extra in (ROOT.parent / '.local-deps', ROOT.parents[2] / '.local-deps', ROOT):
    if extra.is_dir():
        sys.path.insert(0, str(extra))
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from dotenv import dotenv_values


def admin_dsn():
    """管理连接串：环境变量优先，其次仓库根 .env，最后兼容旧的 investment-os 布局。"""
    import os
    for key in ('RT_PG_ADMIN_URL', 'DATABASE_URL'):
        if os.getenv(key):
            return os.getenv(key)
    candidates = (ROOT.parents[2] / '.env', ROOT.parent / 'investment-os/.env')
    for env_file in candidates:
        if env_file.is_file():
            values = dotenv_values(env_file)
            dsn = values.get('DATABASE_URL') or values.get('RT_DATABASE_URL')
            if dsn:
                return dsn
    return None


def main():
    destination = ROOT / '.env'
    if destination.exists():
        print('Independent .env exists; preserved. Run run.py to apply migrations.')
        return
    upstream = admin_dsn()
    if not upstream:
        raise RuntimeError('No local PostgreSQL bootstrap connection. Configure DATABASE_URL in the repo .env, or set RT_DATABASE_URL directly.')
    config = conninfo_to_dict(upstream)
    config['dbname'] = 'postgres'
    password = secrets.token_urlsafe(32)
    role = database = 'research_technology'
    with psycopg.connect(**config, autocommit=True, connect_timeout=5) as conn:
        # Refuse adoption/reset of an existing role or database without its config.
        if conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone():
            raise RuntimeError('Independent role already exists; recover its .env. Password not changed.')
        if conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', (database,)).fetchone():
            raise RuntimeError('Independent database already exists; no change made.')
        conn.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(sql.Identifier(role), sql.Literal(password)))
        conn.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(database), sql.Identifier(role)))
    host = config.get('host', '127.0.0.1')
    port = config.get('port', '5432')
    dsn = f'postgresql://{role}:{quote(password)}@{host}:{port}/{database}'
    with destination.open('x', encoding='utf-8') as target:
        target.write(f'RT_DATABASE_URL={dsn}\nRT_PORT=18790\nRT_WORKER=1\n')
    print('Created isolated research_technology database and login; credentials saved locally, not displayed.')


if __name__ == '__main__':
    main()
