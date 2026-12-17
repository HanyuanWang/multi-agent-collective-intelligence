import os
import uuid
import re
import threading
from pathlib import Path
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT=Path(__file__).resolve().parents[2]

def identifier():return uuid.uuid4().hex

# 连接复用：每次 rows()/one() 都新建 psycopg 连接的成本实测约 33ms（TCP + scram 认证）。
# 一次请求里循环 N 次查询就会付 N 次建连成本（研究模块的 candidates 接口 333 次 -> 17 秒）。
# 这里按线程缓存连接（FastAPI 同步路由跑在线程池里，线程身份稳定），事务边界仍在 connection() 上下文内，
# 退出即 commit、异常即 rollback，语义与原来 with psycopg.connect(...) 保持一致。
_local=threading.local()
_SCHEMA_RE=re.compile(r'test_[a-f0-9]{32}')

def _drop_cached():
    cached=getattr(_local,'conn',None)
    _local.conn=None
    if cached:
        try:cached.close()
        except Exception:pass

@contextmanager
def connection():
    dsn=os.environ.get('DATABASE_URL','')
    if not dsn.startswith(('postgresql://','postgres://')):raise RuntimeError('DATABASE_URL must point to PostgreSQL')
    schema=os.getenv('TEST_SCHEMA','')
    if schema and not _SCHEMA_RE.fullmatch(schema):raise RuntimeError('Invalid isolated test schema')
    options={'options':'-c search_path='+schema}if schema else{}
    key=(dsn,schema)

    conn=None
    cached=getattr(_local,'conn',None)
    if cached is not None:
        candidate,ckey,_=cached
        if ckey==key and not candidate.closed and not candidate.broken:
            conn=candidate
        else:
            _drop_cached()
    if conn is None:
        conn=psycopg.connect(dsn,row_factory=dict_row,connect_timeout=5,**options)
        _local.conn=(conn,key,True)
    try:
        yield conn
        conn.commit()
    except BaseException:
        try:conn.rollback()
        except Exception:_drop_cached()
        raise


def rows(sql,args=()):
    try:
        with connection()as db:return db.execute(sql,args).fetchall()
    except psycopg.OperationalError:
        # 缓存连接被服务端/系统回收时自愈：丢弃后重连一次
        _drop_cached()
        with connection()as db:return db.execute(sql,args).fetchall()

def one(sql,args=()):
    try:
        with connection()as db:return db.execute(sql,args).fetchone()
    except psycopg.OperationalError:
        _drop_cached()
        with connection()as db:return db.execute(sql,args).fetchone()

def migrate():
    """按文件名顺序应用 backend/migrations/*.sql，已应用过的跳过。

    迁移文件必须幂等（CREATE TABLE IF NOT EXISTS / ALTER ... IF NOT EXISTS），
    因为新用户是空库全量建表，老用户是增量补齐。
    """
    with connection()as db:
        db.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, applied_at timestamptz DEFAULT now())')
        for path in sorted((ROOT/'backend/migrations').glob('*.sql')):
            if not db.execute('SELECT version FROM schema_migrations WHERE version=%s',(path.name,)).fetchone():
                db.execute(path.read_text('utf-8'))
                db.execute('INSERT INTO schema_migrations(version) VALUES(%s)',(path.name,))
