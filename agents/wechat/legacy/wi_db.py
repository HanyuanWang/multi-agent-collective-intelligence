"""Separate PostgreSQL namespace. No legacy tables or records are modified."""
import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
# 依次尝试：本目录 .env → 同级 .env → 仓库根 .env（本仓库的标准位置）。
for _env_file in (ROOT / '.env', ROOT.parent / '.env', ROOT.parents[2] / '.env'):
    if _env_file.is_file():
        load_dotenv(_env_file)
        break
_legacy = ROOT.parents[2] / '.env'
if not os.getenv('WI_DATABASE_URL'):
    from dotenv import dotenv_values
    _dsn = dotenv_values(_legacy).get('DATABASE_URL', '') if _legacy.is_file() else ''
else:
    _dsn = os.environ['WI_DATABASE_URL']
SCHEMA = os.getenv('WI_SCHEMA', 'wechat_intelligence')
if not re.fullmatch(r'(wechat_intelligence|wi_test_[a-f0-9]{32})', SCHEMA):
    raise ValueError('Invalid isolated schema')


# Applied only to HTTP reads; worker jobs keep their own request/retry budgets.
HTTP_READ_BUDGET = ContextVar('wi_http_read_budget', default=False)


def uid(): return uuid.uuid4().hex


@contextmanager
def connection():
    if not _dsn.startswith(('postgres://', 'postgresql://')):
        raise RuntimeError('请在 .env 配置 WI_DATABASE_URL，必须使用 PostgreSQL')
    options=f'-c search_path={SCHEMA},pg_catalog'
    if HTTP_READ_BUDGET.get():
        options+=' -c lock_timeout=3000 -c statement_timeout=15000 -c transaction_timeout=45000 -c idle_in_transaction_session_timeout=15000'
    with psycopg.connect(_dsn, row_factory=dict_row, connect_timeout=5, options=options) as conn:
        yield conn


def rows(sql, args=()):
    with connection() as conn: return conn.execute(sql, args).fetchall()


def one(sql, args=()):
    with connection() as conn: return conn.execute(sql, args).fetchone()


def migrate():
    paths=sorted((ROOT/'migrations').glob('*.sql'))
    with connection() as conn:
        # Ordinary restarts must not rerun base DDL and queue exclusive table locks.
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='60s'")
        conn.execute("SET LOCAL transaction_timeout='120s'")
        initialized=conn.execute('SELECT to_regclass(%s) AS name',(SCHEMA+'.wi_schema_migrations',)).fetchone()['name']
        if initialized:
            applied={r['version'] for r in conn.execute('SELECT version FROM wi_schema_migrations').fetchall()}
            if all(path.name in applied for path in paths):
                return
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('wi-schema:'+SCHEMA,))
        # Recheck after the migration lock: another initializer may have completed.
        initialized=conn.execute('SELECT to_regclass(%s) AS name',(SCHEMA+'.wi_schema_migrations',)).fetchone()['name']
        if not initialized:
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS {SCHEMA}')
            conn.execute((ROOT / 'schema.sql').read_text('utf-8'))
            conn.execute('CREATE TABLE IF NOT EXISTS wi_schema_migrations(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
        for path in paths:
            if not conn.execute('SELECT 1 FROM wi_schema_migrations WHERE version=%s',(path.name,)).fetchone():
                conn.execute(path.read_text('utf-8'))
                conn.execute('INSERT INTO wi_schema_migrations(version) VALUES(%s)',(path.name,))


def log(message, level='info', job_id=None, details=None):
    one('INSERT INTO logs(message,level,job_id,details) VALUES(%s,%s,%s,%s) RETURNING id',
        (message, level, job_id, Jsonb(details or {})))


def enqueue(kind, payload, key=None, source_id=None):
    key = key or hashlib.sha256((kind + json.dumps(payload, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
    return one('''INSERT INTO jobs(id,kind,payload,dedupe_key,source_id) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING *''',
               (uid(), kind, Jsonb(payload), key, source_id))


def save_article(article, job_id=None,validation_correction=False):
    """Append immutable versions; failed rereads never replace existing good content."""
    content_hash = article.get('content_hash') or hashlib.sha256(article.get('markdown', '').encode()).hexdigest()
    url = article.get('url','')
    if url:
        from wi_acquisition import canonical_url
        url=canonical_url(url)
        article={**article,'url':url}
    key = hashlib.sha256((url or 'import:'+content_hash).encode()).hexdigest()
    with connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('body:'+content_hash+'|'+article.get('source_kind','wechat')+'|'+article.get('title',''),))
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (key,))
        # Partial/loading/challenge pages often share the same text and site title.
        # Only completed analyzable text can establish cross-URL content identity.
        if (article.get('markdown') and article.get('analysis_allowed') is True
            and article.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')):
            same=conn.execute('''SELECT * FROM articles WHERE content_hash=%s AND source_kind=%s
                AND title=%s AND duplicate_of IS NULL AND analysis_allowed
                AND integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
                ORDER BY collected_at LIMIT 1''',
                (content_hash,article.get('source_kind','wechat'),article.get('title',''))).fetchone()
            if same and same['url']!=url:
                if url:
                    conn.execute('INSERT INTO article_aliases(url,article_id) VALUES(%s,%s) ON CONFLICT(url) DO NOTHING',(url,same['id']))
                return same
        current = conn.execute('SELECT * FROM articles WHERE identity_key=%s FOR UPDATE', (key,)).fetchone()
        if current is None and not article.get('analysis_allowed') and not validation_correction and url:
            # A failed alias reread must not create a second article or replace
            # the canonical good body. Append the failed immutable attempt below.
            current=conn.execute('''SELECT a.* FROM article_aliases x JOIN articles a ON a.id=x.article_id
                WHERE x.url=%s AND a.duplicate_of IS NULL AND a.analysis_allowed
                AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
                FOR UPDATE OF a''',(url,)).fetchone()
        if current and current['content_hash'] == content_hash and current['integrity_status'] == article['integrity_status']:
            conn.execute('UPDATE articles SET last_checked_at=now() WHERE id=%s',(current['id'],))
            return current
        aid = current['id'] if current else uid()
        version = conn.execute('SELECT COALESCE(max(version),0)+1 AS v FROM article_versions WHERE article_id=%s',(aid,)).fetchone()['v']
        conn.execute('''INSERT INTO article_versions(id,article_id,version,document,content_hash)
            VALUES(%s,%s,%s,%s,%s)''', (uid(), aid, version, Jsonb(article), content_hash))
        if current and current['analysis_allowed'] and not article.get('analysis_allowed') and not validation_correction:
            conn.execute('UPDATE articles SET last_checked_at=now() WHERE id=%s', (aid,))
            return current
        result = conn.execute('''INSERT INTO articles(id,identity_key,url,title,source_kind,publisher,published_at,
            integrity_status,analysis_allowed,content_hash,document,version)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(identity_key) DO UPDATE SET title=EXCLUDED.title,publisher=EXCLUDED.publisher,
            published_at=EXCLUDED.published_at,integrity_status=EXCLUDED.integrity_status,
            analysis_allowed=EXCLUDED.analysis_allowed,content_hash=EXCLUDED.content_hash,
            document=EXCLUDED.document,version=EXCLUDED.version,last_checked_at=now() RETURNING *''',
            (aid,key,url,article.get('title') or url,article.get('source_kind','wechat'),article.get('publisher',''),
             article.get('published_at'),article['integrity_status'],article.get('analysis_allowed',False),
             content_hash,Jsonb(article),version)).fetchone()
    log('文章已保存',job_id=job_id,details={'article_id':aid,'status':article['integrity_status'],'version':version})
    return result


def save_extraction(article_row, result):
    """Facts reference an immutable article version; no destructive entity merge."""
    article = article_row['document']
    paragraphs = {str(p['id']):p['text'] for p in article.get('paragraphs',[])}
    count = 0
    with connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('extract:'+article_row['id'],))
        conn.execute('INSERT INTO extraction_runs(id,article_id,article_version,result) VALUES(%s,%s,%s,%s)',
                     (uid(),article_row['id'],article_row['version'],Jsonb(result)))
        conn.execute('UPDATE facts SET active=false WHERE article_id=%s AND article_version=%s',
                     (article_row['id'],article_row['version']))
        for company in result.get('companies',[]):
            name = company['name'].strip()
            if not name: continue
            conn.execute('''INSERT INTO companies(id,name,data) VALUES(%s,%s,%s)
                ON CONFLICT(name) DO NOTHING''', (uid(),name,Jsonb(company)))
        for fact in result.get('facts',[]):
            quote = fact.get('quote','')
            if not quote or quote not in paragraphs.get(str(fact.get('paragraph_id')), ''): continue
            fingerprint = hashlib.sha256(json.dumps({k:fact.get(k) for k in ('track','category','entity_name','field','value','quote')},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            group = hashlib.sha256(quote.encode()).hexdigest()
            fact = {**fact,'source_url':article['url'],'publisher':article.get('publisher',''),
                    'published_at':article.get('published_at'),'extraction_method':result.get('method'),
                    'article_version':article_row['version'],'evidence_group':group}
            inserted = conn.execute('''INSERT INTO facts(id,article_id,article_version,track,category,entity_name,
                field,value,quote,paragraph_id,fact_type,speaker,verification_status,fingerprint,evidence_group,document)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(article_id,article_version,fingerprint) DO UPDATE SET active=true RETURNING (xmax=0) AS inserted''',
                (uid(),article_row['id'],article_row['version'],fact['track'],fact['category'],fact.get('entity_name',''),
                 fact['field'],Jsonb(fact['value']),quote,str(fact['paragraph_id']),fact.get('fact_type','fact'),
                 fact.get('speaker'),fact.get('verification_status','source_reported'),fingerprint,group,Jsonb(fact))).fetchone()
            count += bool(inserted and inserted['inserted'])
            if fact.get('category')=='funding' and fact.get('field')=='funding_event':
                value=fact['value']
                ek=hashlib.sha256((fact.get('entity_name','')+'|'+group).encode()).hexdigest()
                conn.execute('''INSERT INTO funding_events(id,event_key,company_name,round,amount_original,currency,data,evidence_group)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(event_key) DO NOTHING''',
                    (uid(),ek,fact.get('entity_name',''),value.get('round'),value.get('amount_original'),value.get('currency'),Jsonb(value),group))
            if fact.get('field')=='team_member' and isinstance(fact['value'],dict):
                value=fact['value']
                if value.get('name'):
                    conn.execute('''INSERT INTO people(id,company_name,name,role,evidence_group) VALUES(%s,%s,%s,%s,%s)
                        ON CONFLICT(company_name,name,role,evidence_group) DO NOTHING''',
                        (uid(),fact.get('entity_name',''),value['name'],value.get('role') or '',group))
        from wi_corpus_quality import gate_extraction
        gate_extraction(article_row['id'],article_row['version'],conn)
    return count
