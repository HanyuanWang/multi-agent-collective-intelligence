"""Build and validate the additive search indexes online, then publish migration.

Never drops/replaces an existing index. An invalid or unexpected index is a
visible failure requiring investigation, not an IF NOT EXISTS success.
"""
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import store

VERSION = '021_search_substrings.sql'


def canonical(value):
    pieces = re.split(r"('(?:''|[^'])*')", value)
    # SQL keywords/identifiers may vary in formatting; quoted data such as
    # metadata->>'TITLE' must never compare equal to metadata->>'title'.
    result = ''.join(piece if index % 2 else re.sub(r'\s+', '', piece.replace('public.', '').replace('::text', '')).lower()
                     for index, piece in enumerate(pieces)).replace('ifnotexists', '').replace('concurrently', '')
    # pg_get_indexdef adds operator-expression parentheses that do not exist
    # in the parsed DDL tree. Normalize only this exact JSON title expression.
    while "(metadata->>'title')" in result:
        result = result.replace("(metadata->>'title')", "metadata->>'title'")
    return result


def deploy():
    final = ROOT / 'migrations' / VERSION
    pending = final.with_suffix(final.suffix + '.pending')
    source = pending if pending.exists() else final
    contents = source.read_text('utf-8-sig')
    statements = [part.strip() for part in re.sub(r'--[^\n]*', '', contents).split(';') if part.strip()]
    results = []
    with store.connection() as conn:
        conn.autocommit = True
        conn.execute("SET lock_timeout='30s'")
        conn.execute("SET statement_timeout='20min'")
        available = conn.execute("SELECT trusted FROM pg_available_extension_versions WHERE name='pg_trgm' AND version=(SELECT default_version FROM pg_available_extensions WHERE name='pg_trgm')").fetchone()
        if not available or not available['trusted']:
            raise RuntimeError('Required pg_trgm is unavailable or not trusted')
        conn.execute(statements[0])
        extension = conn.execute("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_trgm'").fetchone()
        if extension['nspname'] != 'public':
            raise RuntimeError('Existing pg_trgm extension schema differs; preserved')
        schema = conn.execute('SELECT current_schema() AS name').fetchone()['name']
        for ddl in statements[1:]:
            name = re.search(r'CREATE INDEX IF NOT EXISTS ([a-z_]+)', ddl)[1]
            started = time.monotonic()
            exists = conn.execute('''SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition
              FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname=%s AND c.relname=%s''', (schema, name)).fetchone()
            if not exists:
                conn.execute(ddl.replace('CREATE INDEX IF NOT EXISTS', 'CREATE INDEX CONCURRENTLY'))
            actual = conn.execute('''SELECT i.indisvalid,i.indisready,pg_get_indexdef(i.indexrelid) AS definition
              FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname=%s AND c.relname=%s''', (schema, name)).fetchone()
            if (not actual or not actual['indisvalid'] or not actual['indisready']
                    or canonical(actual['definition'].replace(schema + '.', '')) != canonical(ddl)):
                raise RuntimeError('Existing index is invalid or differs from approved DDL: ' + name)
            entry = {'index': name, 'valid': True, 'seconds': round(time.monotonic() - started, 3)}
            results.append(entry)
            print(json.dumps(entry), flush=True)
        # Refresh expression selectivity after the rapidly growing bulk load.
        for table in ('research_candidates', 'candidate_versions', 'research_entities'):
            conn.execute('ANALYZE ' + table)
        conn.execute('INSERT INTO schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING', (VERSION,))
    if pending.exists():
        if final.exists():
            raise RuntimeError('Both migration source paths exist; neither overwritten')
        pending.rename(final)
    report = {'schema': schema, 'migration': VERSION, 'indexes': results, 'existing_data_preserved': True}
    target = ROOT / 'data/acceptance' / ('search-indexes-' + store.identifier() + '.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(json.dumps({'verified': True, 'report_path': str(target)}), flush=True)
    return report


if __name__ == '__main__':
    deploy()
