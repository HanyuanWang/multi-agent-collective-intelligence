"""定向采集任务：白名单创投机构 -> 公开投资事件 -> AI 初创企业 -> 入库。

设计要点
- 采集在独立 node 进程里跑（tools/vc_scout/collect.js），本模块只负责编排、落库与状态。
- 进度逐行来自子进程 stdout（@@{json}），写入 venture_collection_jobs.progress，前端轮询即可。
- 配额耗尽（天眼查 402 quota_exhausted）不伪造成功：任务记为 partial，已抓取的机构与企业按目录缓存，下次同窗口续跑。
- 入库幂等：企业/融资/证据主键均按天眼查标识派生，重复执行不会产生重复行。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
SCOUT_DIR = ROOT / 'tools' / 'vc_scout'
RUNS_DIR = ROOT / 'data' / 'vc_scout_runs'
TYC_CONFIG = Path(os.path.expanduser('~')) / '.tyc' / 'config.json'

_NODE_CANDIDATES = [
    os.getenv('VC_SCOUT_NODE'),
    shutil.which('node'),
    r'C:\Program Files\nodejs\node.exe',
]


def node_binary():
    for path in _NODE_CANDIDATES:
        if path and Path(path).exists():
            return str(path)
    return None


def _md5(value):
    return hashlib.md5(str(value).encode('utf-8')).hexdigest()


def _sha256(value):
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()


def tyc_credential():
    """只读检查本机天眼查授权，不刷新、不修改凭据。"""
    if not TYC_CONFIG.exists():
        return {'configured': False, 'authorized': False, 'path': str(TYC_CONFIG),
                'message': '未找到天眼查授权文件，请先在本机完成授权'}
    try:
        cfg = json.loads(TYC_CONFIG.read_text('utf-8'))
    except Exception:
        return {'configured': True, 'authorized': False, 'path': str(TYC_CONFIG),
                'message': '授权文件无法解析，请重新授权'}
    oauth = cfg.get('oauth') or {}
    exp = oauth.get('accessTokenExpiresAt') or 0
    has_refresh = bool(oauth.get('refreshToken'))
    authorized = bool(cfg.get('headers', {}).get('Authorization')) and (has_refresh or exp > time.time() * 1000)
    return {
        'configured': True,
        'authorized': authorized,
        'path': str(TYC_CONFIG),
        'has_refresh_token': has_refresh,
        'access_expires_at': datetime.fromtimestamp(exp / 1000).isoformat() if exp else None,
        'access_valid': exp > time.time() * 1000,
        'updated_at': datetime.fromtimestamp((oauth.get('updatedAt') or 0) / 1000).isoformat() if oauth.get('updatedAt') else None,
        'message': '天眼查授权可用（每次采集前自动续期）' if authorized else '天眼查授权缺失或已失效，请重新授权',
    }


def ai_status():
    """本产品不调用任何 AI 模型。

    机构投资事件抓取、AI 相关性判定、工商档案补全全部由本地规则与结构化解析完成，
    不向任何第三方模型发送数据。保留该字段只为让前端状态面板有稳定的数据结构。
    """
    return {
        'connected': False,
        'ready': False,
        'model': None,
        'message': '本产品不调用 AI 模型：采集、判定与入库全部在本地完成',
    }


def agency_list(conn):
    rows = conn.execute(
        '''SELECT a.idx,a.name,a.grp,a.aliases,a.resolved_name,a.last_status,a.last_checked_at,a.note,a.enabled,
                  COALESCE((SELECT sum((c->>'records_fetched')::int) FROM venture_vc_weekly_runs r,
                            jsonb_array_elements(r.agency_coverage) c
                            WHERE c->>'idx' = a.idx::text),0) AS records_total,
                  (SELECT c->>'in_window' FROM venture_vc_weekly_runs r,
                            jsonb_array_elements(r.agency_coverage) c
                            WHERE c->>'idx' = a.idx::text ORDER BY r.executed_at DESC LIMIT 1) AS last_in_window
           FROM venture_vc_agencies a ORDER BY a.idx'''
    ).fetchall()
    return [{
        'idx': r['idx'], 'name': r['name'], 'group': r['grp'],
        'aliases': r['aliases'] or [], 'resolved_name': r['resolved_name'],
        'last_status': r['last_status'], 'note': r['note'], 'enabled': r['enabled'],
        'records_total': r['records_total'],
        'last_in_window': int(r['last_in_window']) if r['last_in_window'] not in (None, '') else None,
        'last_checked_at': r['last_checked_at'].isoformat() if r['last_checked_at'] else None,
    } for r in rows]


def latest_job(conn):
    row = conn.execute(
        'SELECT * FROM venture_collection_jobs ORDER BY started_at DESC LIMIT 1'
    ).fetchone()
    return _job_view(row) if row else None


def get_job(conn, job_id):
    row = conn.execute('SELECT * FROM venture_collection_jobs WHERE id=%s', (job_id,)).fetchone()
    return _job_view(row) if row else None


def _job_view(row):
    return {
        'id': row['id'], 'kind': row['kind'], 'status': row['status'], 'phase': row['phase'],
        'window_start': str(row['window_start']) if row['window_start'] else None,
        'window_end': str(row['window_end']) if row['window_end'] else None,
        'started_at': row['started_at'].isoformat() if row['started_at'] else None,
        'finished_at': row['finished_at'].isoformat() if row['finished_at'] else None,
        'progress': row['progress'] or {},
        'log_tail': row['log_tail'],
        'stats': row['stats'] or {},
        'error': row['error'],
        'run_id': row['run_id'],
        'trigger_kind': row['trigger_kind'],
    }


def status(conn):
    return {
        'tyc': tyc_credential(),
        'ai': ai_status(),  # 仅研究工作流参考；采集/判定/入库全程不调用模型，采集面板已不再展示
        'node': {'available': bool(node_binary()), 'path': node_binary()},
        'job': latest_job(conn),
        'agencies_total': conn.execute('SELECT count(*) AS n FROM venture_vc_agencies WHERE enabled').fetchone()['n'],
    }


def start(conn, days=None, trigger='manual', kind='monthly', start_day=None, end_day=None):
    """创建并启动一次采集。

    窗口二选一：
    - 显式 start_day / end_day（前端日期选择器；推荐，口径完全可控）
    - days（最近 N 天，含今天；兼容旧调用与定时任务）
    同一窗口已有运行中的任务时直接返回该任务；同窗口曾因配额中断（partial）则复用缓存目录续跑。
    """
    cred = tyc_credential()
    if not cred['authorized']:
        raise PermissionError('TYC_NOT_AUTHORIZED')
    if not node_binary():
        raise RuntimeError('NODE_MISSING')
    running = conn.execute(
        "SELECT * FROM venture_collection_jobs WHERE status IN ('queued','running') ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    if running:
        return _job_view(running)

    today = date.today()
    if start_day is not None or end_day is not None:
        end = end_day or today
        if start_day is None:
            raise ValueError('请同时选择开始日期和结束日期')
        start_day = start_day
        if start_day > end:
            raise ValueError('开始日期不能晚于结束日期')
        if end > today:
            raise ValueError('结束日期不能晚于今天')
        span = (end - start_day).days + 1
        if span > 366:
            raise ValueError('采集区间不能超过 366 天，请拆成多次采集')
    else:
        span = max(1, int(days or 30))
        end = today
        start_day = end - timedelta(days=span - 1)

    # 续跑只认「同一窗口被配额打断」：窗口与缓存目录都由 start/end 唯一确定，跨天重跑同一区间可以接着补。
    prev = conn.execute(
        '''SELECT window_start,window_end FROM venture_collection_jobs
           WHERE status='partial' AND window_start=%s AND window_end=%s
           ORDER BY started_at DESC LIMIT 1''', (start_day, end)
    ).fetchone()
    if prev:
        start_day = prev['window_start']
    job_id = 'vcjob-' + datetime.now().strftime('%Y%m%d-%H%M%S')
    # 同一窗口多次触发复用同一目录，便于配额分次抓取后自然续跑
    out_dir = RUNS_DIR / (str(start_day) + '_' + str(end))
    out_dir.mkdir(parents=True, exist_ok=True)

    conn.execute(
        '''INSERT INTO venture_collection_jobs (id,kind,window_start,window_end,status,trigger_kind,phase,out_dir,progress)
           VALUES (%s,%s,%s,%s,'queued',%s,'queued',%s,%s)''',
        (job_id, kind, start_day, end, trigger, str(out_dir), Jsonb({'done': 0, 'total': 0})),
    )
    thread = threading.Thread(target=_worker, args=(job_id, str(start_day), str(end), str(out_dir)), daemon=True)
    thread.start()
    return get_job(conn, job_id)


def _worker(job_id, start_day, end_day, out_dir):
    from .. import db
    node = node_binary()
    log_lines = []
    started_wall = datetime.now()

    def write(status_value=None, phase=None, progress=None, stats=None, error=None, finished=False):
        with db.connection() as conn:
            conn.execute(
                '''UPDATE venture_collection_jobs SET status=COALESCE(%s,status),phase=COALESCE(%s,phase),
                     progress=COALESCE(%s,progress),stats=COALESCE(%s,stats),error=%s,
                     log_tail=%s,finished_at=CASE WHEN %s THEN now() ELSE finished_at END
                   WHERE id=%s''',
                (status_value, phase, Jsonb(progress) if progress is not None else None,
                 Jsonb(stats) if stats is not None else None, error,
                 '\n'.join(log_lines[-40:]), finished, job_id),
            )

    write(status_value='running', phase='fetch')
    cmd = [node, 'collect.js', '--start', start_day, '--end', end_day, '--out', out_dir, '--kind', 'monthly']
    env = dict(os.environ)
    env.pop('HTTP_PROXY', None)
    env.pop('HTTPS_PROXY', None)
    env.pop('http_proxy', None)
    env.pop('https_proxy', None)
    env.setdefault('PYTHONIOENCODING', 'utf-8')

    progress = {'done': 0, 'total': 0}
    last_write = 0.0
    try:
        proc = subprocess.Popen(cmd, cwd=str(SCOUT_DIR), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                errors='replace', bufsize=1, env=env)
    except Exception as exc:
        write(status_value='failed', error='启动采集进程失败：' + type(exc).__name__, finished=True)
        return

    for line in proc.stdout:
        line = line.rstrip('\n')
        if line.startswith('@@'):
            try:
                event = json.loads(line[2:])
            except Exception:
                continue
            phase = event.get('phase') or 'fetch'
            if 'done' in event:
                progress = {'done': event.get('done'), 'total': event.get('total'), 'phase': phase}
            text = event.get('msg') or event.get('ev')
            if text:
                log_lines.append('[%s] %s' % (phase, text))
            now = time.time()
            if now - last_write > 0.7:
                last_write = now
                write(phase=phase, progress=progress)
        elif line.strip():
            log_lines.append(line.strip())

    exit_code = proc.wait()
    with db.connection() as conn:
        result = _read_result(out_dir)

    if exit_code in (0, 3) and result:
        try:
            run_id, stats = _ingest(result, job_id)
            with db.connection() as conn:
                conn.execute('UPDATE venture_collection_jobs SET run_id=%s WHERE id=%s', (run_id, job_id))
            if exit_code == 3:
                # 配额中断：已抓到的机构与已判定的企业仍然入库，避免"点了没数据"。
                # 下次续跑按幂等键补齐，不会产生重复记录。
                matched = stats.get('agencies_matched') or 0
                ai_count = stats.get('ai_companies') or 0
                if matched or ai_count:
                    quota_msg = ('天眼查配额不足（402 quota_exhausted）：本轮已抓 %s 家机构、%s 家 AI 初创企业，'
                                 '已入库；配额恢复后再点一次会按断点接着采，补齐剩余机构与企业档案' % (matched, ai_count))
                else:
                    quota_msg = ('天眼查配额不足（402 quota_exhausted）：本轮未取得数据（第 1 家机构即被限流），'
                                 '无新增入库；配额恢复后再点一次即可重新开始')
                write(status_value='partial', phase='quota', progress=progress, stats=stats, finished=True,
                      error=quota_msg)
            else:
                write(status_value='succeeded', phase='done', progress=progress, stats=stats, finished=True)
        except Exception as exc:
            write(status_value='failed', phase='ingest', stats=result.get('stats'),
                  error='入库失败：%s: %s' % (type(exc).__name__, exc), finished=True)
    elif exit_code == 3:
        write(status_value='partial', phase='quota', progress=progress,
              error='天眼查配额不足（402 quota_exhausted），本轮无可入库结果；配额恢复后再点一次会从断点续跑',
              finished=True)
    else:
        write(status_value='failed', phase='error', progress=progress,
              error='采集进程退出码 %s' % exit_code, finished=True)


def _read_result(out_dir):
    path = Path(out_dir) / 'result.json'
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text('utf-8'))
    except Exception:
        return None


CURRENCY = re.compile(r'美元|人民币|港元|欧元')


def _currency_of(amount):
    if not amount:
        return None
    if '美元' in amount:
        return 'USD'
    if '港元' in amount:
        return 'HKD'
    if '欧元' in amount:
        return 'EUR'
    if '人民币' in amount:
        return 'CNY'
    return None


def _ingest(result, job_id):
    """把一次采集结果写入企业与融资库，返回 (run_id, stats)。"""
    from .. import db
    window = result.get('window') or {}
    start_day, end_day = window.get('start'), window.get('end')
    stats = result.get('stats') or {}
    candidates = result.get('candidates') or []
    kind = result.get('kind') or 'monthly'
    run_id = 'vcm-' + datetime.now().strftime('%Y%m%d-%H%M%S')
    now_iso = datetime.now().isoformat()

    # 每家机构本轮事件的文本快照，作为来源正文
    agency_text = {}
    for c in candidates:
        for ev in c.get('events') or []:
            key = ev.get('agency_resolved') or ev.get('agency')
            agency_text.setdefault(key, []).append(
                '%s｜%s｜%s｜%s｜%s｜%s' % (ev.get('date'), ev.get('company_name') or ev.get('brand'),
                                          ev.get('round'), ev.get('amount'), ev.get('tags'), ev.get('description'))
            )

    event_ids, coverage, failures = [], [], []
    counts = {'companies': 0, 'fundings': 0, 'events': 0, 'participants': 0, 'people': 0, 'sources': 0, 'evidence': 0}
    seen_sources = {}

    with db.connection() as conn:
        for agency in result.get('agencies') or []:
            row = {
                'idx': agency.get('idx'), 'name': agency.get('name'), 'resolved': agency.get('resolved'),
                'records_fetched': agency.get('records_fetched') or 0,
                'in_window': agency.get('in_window') or 0,
                'date_min': agency.get('date_min'), 'date_max': agency.get('date_max'),
                'total_listed': agency.get('total_listed'), 'status': agency.get('status'),
            }
            coverage.append(row)
            if agency.get('status') != 'OK' and agency.get('resolved') is None:
                failures.append({'name': agency.get('name'), 'reason': agency.get('error') or '天眼查机构库未命中'})
            conn.execute(
                '''UPDATE venture_vc_agencies SET resolved_name=COALESCE(%s,resolved_name),
                     last_status=%s,last_checked_at=now(),updated_at=now() WHERE idx=%s''',
                (agency.get('resolved'), agency.get('status'), agency.get('idx')),
            )

        for c in candidates:
            code = c.get('credit_code')
            graph = c.get('graph_id')
            fallback = graph or c.get('legal_name') or c.get('name')
            identity = code or fallback
            company_id = _md5('tianyancha:' + str(identity))
            # 首轮若因配额中断没拿到信用代码，会以 graph_id 建档；
            # 续跑拿到信用代码后必须复用那条档，否则同一企业会变成两条记录。
            if graph:
                prev = conn.execute(
                    "SELECT id FROM companies WHERE details->>'company_graph_id'=%s AND id<>%s LIMIT 1",
                    (str(graph), company_id)).fetchone()
                if prev:
                    company_id = prev['id']
                    identity = fallback
            details = {
                'source': 'tianyancha_mcp',
                'source_tool': 'get_invest_agency_public_investments',
                'company_graph_id': c.get('graph_id'),
                'primary_sector': c.get('sector'),
                'primary_sector_name': c.get('sector_name'),
                'parent_sector': c.get('parent_sector'),
                'parent_sector_name': c.get('parent_name'),
                'sector_status': c.get('sector_status'),
                'sector_basis': c.get('sector_basis'),
                'sector_scores': c.get('sector_scores'),
                'classification_version': c.get('taxonomy_version'),
                'ai_relevance_status': c.get('ai_relevance'),
                'technology_tags': c.get('tags') or [],
                'core_product': c.get('product'),
                'core_technology': c.get('description'),
                'application_scenario': None,
                'competitive_advantage': None,
                'competitive_evidence': c.get('description'),
                'founder_names': [],
                'founder_background': None,
                'management_team': [{'name': p['name'], 'role': p['role']} for p in (c.get('people') or [])],
                'official_website': None,
                'business_email': None,
                'public_company_phone': None,
                'official_contact_page': None,
                'province': c.get('city'),
                'city': c.get('city'),
                'district': c.get('district'),
                'headquarters_city': c.get('city'),
                'registered_address': c.get('address'),
                'legal_representative': c.get('legal_rep'),
                'registered_capital': c.get('reg_capital'),
                'paid_in_capital': c.get('paid_capital'),
                'business_status': c.get('status'),
                'company_type': c.get('company_type'),
                'business_scope': c.get('business_scope'),
                'credit_code': code,
                'ai_relevance': c.get('ai_relevance') or 'AI',
                'ai_terms': c.get('ai_terms') or [],
                'ai_basis': '天眼查投资事件描述原文（关键词规则判定）',
                'sector_basis_detail': c.get('sector_basis'),
                'evidence_status': 'source_reported',
                'discovered_at': now_iso,
                'run': run_id,
                'job_id': job_id,
            }
            location = (c.get('city') or '') + (c.get('district') or '') or None
            conn.execute(
                '''INSERT INTO companies (id,name,legal_name,website,founded_on,location,industry,technology_route,product,stage,commercialization,registry_id,details,
                     primary_sector,sector_name,parent_sector,sector_status,technology_tags,sector_evidence,classification_basis,classification_version,classified_at,ai_relevance_status)
                   VALUES (%s,%s,%s,NULL,%s,%s,%s,%s,%s,'新发现',NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),%s)
                   ON CONFLICT (id) DO UPDATE SET legal_name=COALESCE(EXCLUDED.legal_name,companies.legal_name),
                     founded_on=COALESCE(EXCLUDED.founded_on,companies.founded_on),
                     location=COALESCE(EXCLUDED.location,companies.location),
                     industry=COALESCE(EXCLUDED.industry,companies.industry),
                     technology_route=COALESCE(EXCLUDED.technology_route,companies.technology_route),
                     product=COALESCE(EXCLUDED.product,companies.product),
                     registry_id=COALESCE(EXCLUDED.registry_id,companies.registry_id),
                     primary_sector=COALESCE(EXCLUDED.primary_sector,companies.primary_sector),
                     sector_name=COALESCE(EXCLUDED.sector_name,companies.sector_name),
                     parent_sector=COALESCE(EXCLUDED.parent_sector,companies.parent_sector),
                     sector_status=EXCLUDED.sector_status,
                     technology_tags=EXCLUDED.technology_tags,
                     sector_evidence=EXCLUDED.sector_evidence,
                     classification_basis=EXCLUDED.classification_basis,
                     classification_version=EXCLUDED.classification_version,
                     classified_at=EXCLUDED.classified_at,
                     ai_relevance_status=COALESCE(EXCLUDED.ai_relevance_status,companies.ai_relevance_status),
                     details=companies.details||EXCLUDED.details,updated_at=now()''',
                (company_id, c.get('name'), c.get('legal_name'), c.get('founded_on'), location,
                 c.get('sector'), c.get('sector_name'), c.get('product'), code, Jsonb(details),
                 c.get('sector'), c.get('sector_name'), c.get('parent_sector'), c.get('sector_status'),
                 Jsonb(c.get('tags') or []), Jsonb(c.get('sector_scores') or []),
                 c.get('sector_basis'), c.get('taxonomy_version'), c.get('ai_relevance')),
            )
            counts['companies'] += 1

            # 分类留档：一家公司在一个体系版本下只保留一条现行分类
            taxonomy = c.get('taxonomy_version') or 'YX-AI-1.0'
            sector_status = c.get('sector_status') or 'PRIMARY_SECTOR_PENDING'
            sql_classification = (
                '''INSERT INTO company_sector_classifications
                     (id,company_id,taxonomy_version,primary_sector,sector_name,parent_sector,technology_tags,
                      classification_basis,classification_evidence_url,classification_status,classified_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                   ON CONFLICT (company_id,taxonomy_version) DO UPDATE SET
                     primary_sector=EXCLUDED.primary_sector,
                     sector_name=EXCLUDED.sector_name,
                     parent_sector=EXCLUDED.parent_sector,
                     technology_tags=EXCLUDED.technology_tags,
                     classification_basis=EXCLUDED.classification_basis,
                     classification_status=EXCLUDED.classification_status,
                     classified_at=EXCLUDED.classified_at'''
            )
            args_classification = (
                _md5('sector:' + company_id + ':' + taxonomy), company_id, taxonomy,
                c.get('sector'), c.get('sector_name'), c.get('parent_sector'),
                Jsonb(c.get('tags') or []), c.get('sector_basis'), None, sector_status,
            )
            try:
                # 必须放在 SAVEPOINT 里：直接吞掉异常会把整个入库事务打成 aborted，
                # 后面的企业与融资一条都写不进去（表现为 InFailedSqlTransaction）。
                with conn.transaction():
                    conn.execute(sql_classification, args_classification)
                counts['classifications'] = counts.get('classifications', 0) + 1
                if sector_status == 'CLASSIFIED':
                    counts['sector_classified'] = counts.get('sector_classified', 0) + 1
                else:
                    counts['sector_pending'] = counts.get('sector_pending', 0) + 1
            except Exception as exc:  # 分类失败不影响企业入库，但要留痕
                counts['sector_failed'] = counts.get('sector_failed', 0) + 1
                failures.append({'name': c.get('name'), 'reason': '主赛道分类写入失败：' + str(exc)[:160]})

            for person in c.get('people') or []:
                person_id = _md5('tianyancha:person:' + str(person.get('pid') or person['name']))
                conn.execute(
                    '''INSERT INTO people (id,name,affiliation,identity_status) VALUES (%s,%s,%s,'source_reported')
                       ON CONFLICT (id) DO NOTHING''', (person_id, person['name'], c.get('name')))
                conn.execute(
                    '''INSERT INTO company_people (company_id,person_id,role,evidence_id,identity_status)
                       VALUES (%s,%s,%s,NULL,'source_reported')
                       ON CONFLICT (company_id,person_id,role) DO NOTHING''',
                    (company_id, person_id, person.get('role') or '主要人员'))
                counts['people'] += 1

            for ev in c.get('events') or []:
                agency_key = ev.get('agency_resolved') or ev.get('agency')
                source_id = _md5('tianyancha:src:' + str(agency_key))
                if source_id not in seen_sources:
                    body = '\n'.join(agency_text.get(agency_key, []))[:20000]
                    url = 'https://mcp.tianyancha.com/agency/' + str(agency_key)
                    conn.execute(
                        '''INSERT INTO sources (id,url,normalized_url,title,publisher,published_at,retrieved_at,provider,content,content_hash,read_scope,classification,metadata)
                           VALUES (%s,%s,%s,%s,'天眼查',NULL,now(),'tianyancha',%s,%s,'metadata','public_web',%s)
                           ON CONFLICT (id) DO NOTHING''',
                        (source_id, url, url, '天眼查·投资机构公开投资事件｜' + str(agency_key), body, _sha256(body),
                         Jsonb({'tool': 'get_invest_agency_public_investments', 'agency': agency_key, 'run': run_id})),
                    )
                    seen_sources[source_id] = True
                    counts['sources'] += 1

                round_name = ev.get('round') or '未披露'
                date_value = ev.get('date')
                if not date_value:
                    continue
                amount_raw = ev.get('amount')
                amount = None if not amount_raw or amount_raw == '未披露' else amount_raw
                currency = _currency_of(amount_raw)
                investors = [agency_key]
                funding_id = _md5('tianyancha:funding:' + str(identity) + ':' + round_name + ':' + date_value)
                event_key = _md5('tianyancha:event:' + str(identity) + ':' + round_name + ':' + date_value + ':' + str(agency_key))
                fe_id = _md5('tianyancha:fe:' + str(identity) + ':' + round_name + ':' + date_value + ':' + str(agency_key))
                ev_id = _md5('tianyancha:ev:' + fe_id)
                quote = '天眼查 %s 公开投资事件：%s｜轮次 %s｜金额 %s｜投资日期 %s｜标签 %s｜描述 %s' % (
                    agency_key, ev.get('company_name') or ev.get('brand'), round_name,
                    amount_raw or '未披露', date_value, ev.get('tags') or '', ev.get('description') or '')

                conn.execute(
                    '''INSERT INTO evidence (id,source_id,entity_type,entity_id,field,claim,quote,kind,verification)
                       VALUES (%s,%s,'company',%s,'financing_event',%s,%s,'reported_fact','source_reported')
                       ON CONFLICT (id) DO NOTHING''',
                    (ev_id, source_id, company_id,
                     '%s %s %s %s' % (c.get('name'), date_value, round_name, amount_raw or '未披露'), quote[:4000]))
                counts['evidence'] += 1

                conn.execute(
                    '''INSERT INTO funding_rounds (id,company_id,round,announced_on,amount,currency,amount_disclosed,evidence_id,verification,event_key,date_basis,investors,investor_roles,original_statement,period_precision)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'source_reported',%s,'event_date',%s,%s,%s,'day')
                       ON CONFLICT (id) DO NOTHING''',
                    (funding_id, company_id, round_name, date_value, amount, currency, bool(amount), ev_id,
                     event_key, Jsonb(investors),
                     Jsonb([{'role': 'participant', 'institution': agency_key}]), quote[:4000]))
                counts['fundings'] += 1

                participant_id = _md5('tianyancha:part:' + funding_id + ':' + str(agency_key))
                conn.execute(
                    '''INSERT INTO funding_participants (id,funding_id,institution,role,source_id,quote,status)
                       VALUES (%s,%s,%s,'participant',%s,%s,'source_reported') ON CONFLICT (id) DO NOTHING''',
                    (participant_id, funding_id, agency_key, source_id, quote[:4000]))
                counts['participants'] += 1

                # 同一企业同一轮次同一天可能被多家白名单机构投中：funding_id 相同，
                # 但 legacy_funding_id 有唯一约束。此时复用已有事件，把新来源挂到同一事件上。
                existing_fe = conn.execute(
                    'SELECT financing_event_id FROM venture_financing_events WHERE legacy_funding_id=%s LIMIT 1',
                    (funding_id,)).fetchone()
                if existing_fe:
                    fe_id = existing_fe['financing_event_id']
                else:
                    conn.execute(
                        '''INSERT INTO venture_financing_events (financing_event_id,company_id,legacy_funding_id,company_name,credit_code,financing_date,announcement_date,financing_round,financing_amount,currency,valuation,investors,lead_investors,evidence_status,discovered_at,updated_at)
                           VALUES (%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s,'{}'::jsonb,%s,'[]'::jsonb,'source_reported',now(),now())
                           ON CONFLICT (financing_event_id) DO NOTHING''',
                        (fe_id, company_id, funding_id, c.get('legal_name') or c.get('name'), code,
                         date_value, round_name, amount, currency, Jsonb(investors)))
                conn.execute(
                    '''INSERT INTO venture_event_sources (id,financing_event_id,source_provider,source_record_id,source_url,source_id,discovered_at,updated_at)
                       VALUES (%s,%s,'tianyancha_mcp',%s,NULL,%s,now(),now())
                       ON CONFLICT DO NOTHING''',
                    (_md5('tianyancha:ves:' + fe_id + ':' + str(source_id)), fe_id,
                     '%s:%s:%s' % (c.get('graph_id') or identity, date_value, round_name), source_id))
                counts['events'] += 1
                if fe_id not in event_ids:
                    event_ids.append(fe_id)

        limitations = []
        if result.get('aborted'):
            limitations.append('上一轮采集因天眼查配额中断，本轮为续跑结果；未完成机构的覆盖仍以失败清单为准。')
        limitations.append('「AI 相关」由投资事件描述与标签的关键词规则判定，命中口径随附于每家企业；不是投委会结论，也不代表已核验其技术指标。')
        limitations.append('已上市、并购、战略融资及单轮 50 亿元以上的成长期企业不计入「初创」清单，明细见排除清单。')
        limitations.append('法人/注册地/统一社会信用代码取自天眼查企业基础画像；未取得的企业该字段留空，不做推断。')

        conn.execute(
            '''INSERT INTO venture_vc_weekly_runs
               (id,window_start,window_end,executed_at,agencies_total,agencies_matched,records_fetched,records_in_window,
                ai_events,ai_companies,api_calls,cost_note,agency_coverage,failures,limitations,event_ids,window_days,trigger_kind,job_id)
               VALUES (%s,%s,%s,now(),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'collection-task',%s)
               ON CONFLICT (id) DO NOTHING''',
            (run_id, start_day, end_day,
             stats.get('agencies_total') or len(coverage), stats.get('agencies_matched') or 0,
             stats.get('records_fetched') or 0, stats.get('records_in_window') or 0,
             len(event_ids), stats.get('ai_companies') or len(candidates), result.get('api_calls') or 0,
             '天眼查接口未返回计费字段，费用无法核算；本轮请求 %s 次' % (result.get('api_calls') or 0),
             Jsonb(coverage), Jsonb(failures), Jsonb(limitations), Jsonb(event_ids),
             window.get('days'), job_id),
        )
    return run_id, {**stats, **counts}
