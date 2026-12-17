"""YanXu VC Studio 便携版启动器（Windows x64）。

双击 `01_start.bat`（或 `YanXuVCStudio.exe`）后，这里把整套环境拉起来：

  1. 定位包内的 Python / PostgreSQL / Node 运行时
  2. 首次运行：在 data/pg 建一个私有集群（随机超级用户密码）
  3. 选一个空闲的回环端口启动 PostgreSQL
  4. 写 .env（数据库连接串 + 服务端口 + 采集脚本用的 Node 路径）
  5. 启动 API（同时托管前端静态产物），自动应用数据库迁移
  6. 等 /api/health 真正连上库，再打开浏览器

不装系统级任何东西，不监听 127.0.0.1 以外的地址；默认端口被占用时自动顺延，
不和本机其它服务抢端口。Ctrl+C 或关闭窗口即同时停掉服务和数据库。
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = 'YanXu VC Studio'
DEFAULT_PORT = 18770
DEFAULT_PG_PORT = 55432

HERE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


def _project_root():
    """找到同时拥有 runtime/ 与 backend/ 的目录。

    三种布局都要能跑：exe 与 runtime 同级、exe 在上一级、直接跑源码。
    """
    starts = []
    if getattr(sys, 'frozen', False):
        starts.append(Path(sys.executable).resolve().parent)
    starts += [HERE, Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent]
    for start in starts:
        for candidate in (start, *start.parents[:2]):
            if (candidate / 'runtime').is_dir() and (candidate / 'backend').is_dir():
                return candidate
    for start in starts:
        if (start / 'backend').is_dir():
            return start
    return Path(sys.executable).resolve().parent


ROOT = _project_root()
DATA = ROOT / 'data'
PGDATA = DATA / 'pg'
LOGS = DATA / 'logs'
ENV_FILE = ROOT / '.env'


def say(text=''):
    print(text, flush=True)


def free_port(start, tries=40):
    for port in range(start, start + tries):
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(('127.0.0.1', port)) != 0:
                return port
    raise SystemExit('找不到可用端口，请关闭占用端口的程序后重试。')


def wait_port(port, seconds=40):
    deadline = time.time() + seconds
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(('127.0.0.1', port)) == 0:
                return True
        time.sleep(0.5)
    return False


def probe_health(url, timeout=3):
    """返回 (是否 200, JSON 或 None)。"""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read().decode('utf-8', 'replace')
            try:
                return r.status == 200, json.loads(body)
            except Exception:  # noqa: BLE001
                return r.status == 200, None
    except Exception:  # noqa: BLE001
        return False, None


def resolve_tool(name):
    for base in (ROOT / 'runtime' / 'pgsql' / 'bin', ROOT / 'runtime' / 'postgresql' / 'pgsql' / 'bin'):
        candidate = base / (name + '.exe')
        if candidate.is_file():
            return candidate
    found = os.environ.get('PG_BIN') and Path(os.environ['PG_BIN']) / (name + '.exe')
    if found and Path(found).is_file():
        return Path(found)
    import shutil

    which = shutil.which(name + '.exe') or shutil.which(name)
    return Path(which) if which else None


def python_exe():
    for rel in ('runtime/python/python.exe', 'runtime/python-embed/python.exe'):
        candidate = ROOT / rel
        if candidate.is_file():
            return candidate
    if (ROOT / '.venv/Scripts/python.exe').is_file():
        return ROOT / '.venv/Scripts/python.exe'
    return Path(sys.executable)


def node_exe():
    for rel in ('runtime/node/node.exe', 'runtime/nodejs/node.exe'):
        candidate = ROOT / rel
        if candidate.is_file():
            return candidate
    import shutil

    which = shutil.which('node.exe') or shutil.which('node')
    return Path(which) if which else None


def read_env():
    values = {}
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text('utf-8', 'replace').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                values[k.strip()] = v.strip()
    return values


def write_env(values):
    lines = [f'{k}={v}' for k, v in values.items() if v is not None]
    ENV_FILE.write_text('\n'.join(lines) + '\n', 'utf-8')


def init_cluster(pg_bin, pg_port):
    PGDATA.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(24)
    pwfile = DATA / '.initdb-pw'
    pwfile.write_text(password, 'utf-8')
    try:
        say('首次运行：正在初始化本地数据库（约 20-40 秒）...')
        result = subprocess.run(
            [str(pg_bin / 'initdb.exe'), '-D', str(PGDATA), '-U', 'postgres',
             '-A', 'scram-sha-256', f'--pwfile={pwfile}', '-E', 'UTF8', '--no-locale'],
            capture_output=True, text=True, encoding='utf-8', errors='replace')
        if result.returncode != 0:
            say(result.stdout[-2000:])
            say(result.stderr[-2000:])
            raise SystemExit('初始化数据库失败。请确认安装路径不含中文或特殊字符。')
    finally:
        pwfile.unlink(missing_ok=True)
    conf = PGDATA / 'postgresql.conf'
    with conf.open('a', encoding='utf-8') as f:
        f.write('\n# yanxu-vc-studio portable settings\n'
                "listen_addresses = '127.0.0.1'\n"
                f'port = {pg_port}\n'
                'max_connections = 100\n'
                'shared_buffers = 128MB\n'
                'fsync = off\n'
                'synchronous_commit = off\n'
                'full_page_writes = off\n')
    return password


def wait_pg_ready(pg_bin, pg_port, seconds=180):
    """等数据库真正接受连接。

    端口在监听不等于能连：上次非正常关闭后 PostgreSQL 会先回放 WAL，
    这期间每个连接都被拒（"the database system is not yet accepting connections"）。
    pg_isready 的退出码正好区分这两件事。
    """
    isready = pg_bin / 'pg_isready.exe'
    deadline = time.time() + seconds
    warned = False
    while time.time() < deadline:
        try:
            result = subprocess.run([str(isready), '-h', '127.0.0.1', '-p', str(pg_port), '-q'],
                                    capture_output=True, timeout=10)
            if result.returncode == 0:
                return True
            if not warned:
                say('数据库正在恢复上次未正常关闭的事务（通常 10-30 秒），等它接受连接…')
                warned = True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return False


def start_postgres(pg_bin, pg_port):
    """启动数据库；若这个数据目录已经在跑，就直接复用。

    上次直接关窗口时 python 被强杀，PostgreSQL 可能还在后台。
    这时再起一个实例会撞 "lock file already exists"。
    """
    LOGS.mkdir(parents=True, exist_ok=True)
    status = subprocess.run([str(pg_bin / 'pg_ctl.exe'), '-D', str(PGDATA), 'status'],
                            capture_output=True)
    if status.returncode == 0:
        say('检测到数据库进程仍在运行，复用它。')
        if wait_pg_ready(pg_bin, pg_port, 60):
            return None

    log = LOGS / 'postgres.log'
    proc = subprocess.Popen([str(pg_bin / 'postgres.exe'), '-D', str(PGDATA),
                             '-p', str(pg_port), '-h', '127.0.0.1'],
                            stdout=open(log, 'ab'), stderr=subprocess.STDOUT)
    if not wait_port(pg_port, 60):
        pid_file = PGDATA / 'postmaster.pid'
        hint = ''
        if pid_file.is_file():
            hint = ('\n数据目录里有 postmaster.pid 但没有进程在监听，通常是上次被强制结束留下的。\n'
                    '确认没有 postgres 进程后，删除 data/pg/postmaster.pid 再启动。')
        raise SystemExit('数据库未能启动，请查看 data/logs/postgres.log' + hint)
    if not wait_pg_ready(pg_bin, pg_port):
        raise SystemExit('数据库端口已监听但一直不接受连接，请查看 data/logs/postgres.log')
    return proc


def ensure_database(py, pg_bin, pg_port, password):
    """建库 + 应用迁移。迁移本身由 scripts/serve.py 在启动时执行，这里只建空库。"""
    psql = pg_bin / 'psql.exe'
    env = dict(os.environ)
    env['PGPASSWORD'] = password
    exists = subprocess.run(
        [str(psql), '-h', '127.0.0.1', '-p', str(pg_port), '-U', 'postgres', '-d', 'postgres',
         '-tAc', "SELECT 1 FROM pg_database WHERE datname='vcstudio'"],
        capture_output=True, text=True, env=env)
    if exists.stdout.strip() == '1':
        return
    result = subprocess.run(
        [str(psql), '-h', '127.0.0.1', '-p', str(pg_port), '-U', 'postgres', '-d', 'postgres',
         '-c', 'CREATE DATABASE vcstudio ENCODING \'UTF8\''],
        capture_output=True, text=True, env=env)
    if result.returncode != 0:
        say(result.stderr[-800:])
        raise SystemExit('创建数据库失败。')


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:  # noqa: BLE001
        pass

    say('=' * 62)
    say(f'  {APP_NAME} · 本地工作台启动器')
    say('=' * 62)
    say(f'项目目录：{ROOT}')
    say()

    py = python_exe()
    pg_ctl = resolve_tool('pg_ctl')
    node = node_exe()

    if not py.is_file():
        raise SystemExit('找不到 Python 运行时（runtime/python）。请重新解压完整压缩包。')
    if not pg_ctl:
        raise SystemExit('找不到 PostgreSQL 运行时（runtime/pgsql）。请重新解压完整压缩包。')

    pg_bin = pg_ctl.parent
    dist = ROOT / 'frontend' / 'out'
    say(f'Python    ：{py}')
    say(f'PostgreSQL：{pg_bin}')
    say(f'Node      ：{node or "未找到（不影响看库，只影响采集）"}')
    if not dist.is_dir():
        say('警告：frontend/out 不存在，页面将无法打开。请确认解压完整。')
    say()

    env_values = read_env()
    pg_port = int(env_values.get('PG_PORT') or DEFAULT_PG_PORT)
    fresh = not (PGDATA / 'PG_VERSION').is_file()

    password = None
    if fresh:
        pg_port = free_port(pg_port)
        password = init_cluster(pg_bin, pg_port)
    else:
        if not wait_port(pg_port, 1):
            pg_port = free_port(pg_port)
        say('检测到已有数据目录，直接启动。')

    say('正在启动数据库...')
    pg_proc = start_postgres(pg_bin, pg_port)
    say(f'数据库已就绪（127.0.0.1:{pg_port}）')

    if fresh or not env_values.get('DATABASE_URL'):
        if password is None:
            say('数据库已存在但缺少连接配置；请在 .env 中手工填写 DATABASE_URL。')
            raise SystemExit(2)
        ensure_database(py, pg_bin, pg_port, password)

    env_values['PG_PORT'] = str(pg_port)
    env_values['DATABASE_URL'] = f'postgresql://postgres:{password}@127.0.0.1:{pg_port}/vcstudio' \
        if password else env_values['DATABASE_URL']
    if node:
        env_values['VC_SCOUT_NODE'] = str(node)
    port = free_port(int(env_values.get('API_PORT') or DEFAULT_PORT))
    env_values['API_PORT'] = str(port)
    write_env(env_values)

    env = dict(os.environ)
    env.update({k: str(v) for k, v in env_values.items()})
    env['API_HOST'] = '127.0.0.1'
    env['API_PORT'] = str(port)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONPATH'] = str(ROOT / 'backend')

    say('正在启动工作台服务...')
    LOGS.mkdir(parents=True, exist_ok=True)
    api_log = open(LOGS / 'service.log', 'ab')

    url = f'http://127.0.0.1:{port}'
    ready = False
    api = None
    for attempt in range(1, 4):
        api = subprocess.Popen([str(py), str(ROOT / 'scripts' / 'serve.py')], cwd=str(ROOT),
                               env=env, stdout=api_log, stderr=subprocess.STDOUT)
        started_at = time.time()
        for i in range(180):
            if api.poll() is not None:
                break
            ok, body = probe_health(url + '/api/health')
            if ok and body and body.get('database'):
                ready = True
                break
            if ok and body and not body.get('database'):
                # 服务起来了但库还没通（迁移还在建表），继续等
                pass
            if i and i % 20 == 0:
                say(f'仍在启动（已等 {i} 秒）…首次启动要建 19 张表，请勿关闭窗口。')
            time.sleep(1)
        if ready:
            break
        uptime = int(time.time() - started_at)
        if api.poll() is None:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()
        if attempt < 3:
            say(f'服务第 {attempt} 次启动未成功（运行 {uptime} 秒后退出），3 秒后重试…')
            time.sleep(3)

    if not ready:
        say('服务启动失败，最近日志：')
        log_path = LOGS / 'service.log'
        if log_path.is_file():
            text = log_path.read_text('utf-8', 'replace').splitlines()[-25:]
            say('\n'.join(text))
        if api and api.poll() is None:
            api.terminate()
        subprocess.run([str(pg_ctl), '-D', str(PGDATA), '-m', 'fast', 'stop'], capture_output=True)
        raise SystemExit(3)

    ok, body = probe_health(url + '/api/health')
    say()
    say(f'工作台已就绪：{url}')
    say(f"数据库：{body.get('companies') if body else '?'} 家企业 / {body.get('events') if body else '?'} 条融资事件")
    say(f'数据目录：{DATA}')
    say('停止服务：按 Ctrl+C 或关闭本窗口。')
    say()
    webbrowser.open(url)

    try:
        api.wait()
    except KeyboardInterrupt:
        say('\n正在停止...')
    finally:
        if api and api.poll() is None:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()
        subprocess.run([str(pg_ctl), '-D', str(PGDATA), '-m', 'fast', 'stop'], capture_output=True)
        say('已停止。')


if __name__ == '__main__':
    main()
