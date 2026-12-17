"""为 Windows 用户准备一个只监听本机的 PostgreSQL 实例（便携版，不解压到系统目录）。

做的事：
  1. 首次运行：下载 PostgreSQL 官方 Windows 二进制包（约 300 MB），只解压 bin/lib/share；
  2. initdb 建一个新集群（随机密码，写进 .env）；
  3. 启动实例，监听 127.0.0.1:55432；
  4. 建 investment_os 库，并应用 backend/migrations。

已有 .env 时不会覆盖；已有集群时只做启动检查，永不删除数据。

用法：
    python scripts/bootstrap_postgres.py            # 默认数据目录 ./data/pg
    python scripts/bootstrap_postgres.py --dir D:\\pgdata

非 Windows 用户请直接用系统的 PostgreSQL、或用 docker compose：
    docker run -d --name vcstudio-pg -p 55432:5432 -e POSTGRES_PASSWORD=vcstudio -e POSTGRES_DB=vcstudio postgres:16
    然后在 .env 里把 DATABASE_URL 指向它。
"""
import argparse
import os
import secrets
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PG_DOWNLOAD = 'https://sbp.enterprisedb.com/getfile.jsp?fileid=1260609'
PG_PORT = int(os.getenv('PG_PORT', '55432'))
PG_USER = 'research'
PG_DB = 'vcstudio'

flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, creationflags=flags, **kwargs)


def main():
    if os.name != 'nt':
        raise SystemExit('该脚本只处理 Windows 便携版。Linux / macOS 请用系统 PostgreSQL 或 docker compose。')

    parser = argparse.ArgumentParser()
    parser.add_argument('--dir', default=str(ROOT / 'data' / 'pg'), help='数据目录（默认 ./data/pg）')
    args = parser.parse_args()

    runtime = Path(args.dir)
    runtime.mkdir(parents=True, exist_ok=True)
    home = runtime / 'postgresql'
    cluster = runtime / 'cluster'
    binary = home / 'pgsql' / 'bin'

    if not (binary / 'initdb.exe').exists():
        archive = runtime / 'postgresql.zip'
        if not archive.exists():
            print(f'[1/4] 下载 PostgreSQL 便携版（约 300 MB）…')
            print(f'      {PG_DOWNLOAD}')
            tmp = archive.with_suffix('.download')
            with urllib.request.urlopen(PG_DOWNLOAD, timeout=120) as source, tmp.open('wb') as out:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            tmp.replace(archive)
        print('[2/4] 解压 bin / lib / share …')
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                name = item.filename.replace('\\', '/')
                if '..' in Path(name).parts:
                    raise ValueError('压缩包路径异常，已中止')
                if any(name.startswith('pgsql/' + d + '/') for d in ('bin', 'lib', 'share')):
                    z.extract(item, home)
    else:
        print('[1/4] 已存在 PostgreSQL 二进制，跳过下载')

    env_file = ROOT / '.env'
    if not (cluster / 'PG_VERSION').exists():
        if env_file.exists():
            raise SystemExit(
                f'已存在 {env_file} 但集群为空。为避免覆盖你的配置，请手工处理：\n'
                f'  删除 {env_file} 后重跑，或直接把 DATABASE_URL 指向你已有的数据库。'
            )
        print('[3/4] 初始化数据库集群 …')
        password = secrets.token_hex(24)
        pwfile = runtime / '.pw'
        pwfile.write_text(password, encoding='ascii')
        try:
            run([binary / 'initdb.exe', '-D', cluster, '-U', PG_USER, '-E', 'UTF8',
                 '--locale=C', '--auth=scram-sha-256', f'--pwfile={pwfile}'],
                stdout=subprocess.DEVNULL)
        finally:
            pwfile.unlink(missing_ok=True)
        env_file.write_text(
            f'DATABASE_URL=postgresql://{PG_USER}:{password}@127.0.0.1:{PG_PORT}/{PG_DB}\n'
            f'API_PORT=18773\n'
            f'FRONTEND_PORT=18770\n'
            f'PG_RUNTIME_DIR={runtime}\n',
            encoding='utf-8',
        )
        print(f'      已写入 {env_file}')
    else:
        print('[3/4] 已存在数据集群，跳过初始化')

    status = subprocess.run([str(binary / 'pg_ctl.exe'), '-D', str(cluster), 'status'],
                            creationflags=flags, capture_output=True)
    if status.returncode:
        print('[4/4] 启动 PostgreSQL …')
        run([binary / 'pg_ctl.exe', '-D', cluster, '-l', runtime / 'postgres.log',
             '-o', f'-h 127.0.0.1 -p {PG_PORT}', 'start'], stdout=subprocess.DEVNULL)
    else:
        print('[4/4] PostgreSQL 已在运行')

    # 建库（幂等）
    psql = binary / 'psql.exe'
    dsn = [l.split('=', 1)[1].strip() for l in env_file.read_text('utf-8').splitlines() if l.startswith('DATABASE_URL=')][0]
    env = dict(os.environ)
    env['PGPASSWORD'] = dsn.split('://', 1)[1].split(':', 1)[1].split('@', 1)[0]

    exists = subprocess.run(
        [str(psql), '-h', '127.0.0.1', '-p', str(PG_PORT), '-U', PG_USER, '-d', 'postgres',
         '-tAc', f"SELECT 1 FROM pg_database WHERE datname='{PG_DB}'"],
        capture_output=True, text=True, env=env, creationflags=flags)
    if exists.stdout.strip() != '1':
        subprocess.run([str(psql), '-h', '127.0.0.1', '-p', str(PG_PORT), '-U', PG_USER, '-d', 'postgres',
                        '-c', f'CREATE DATABASE {PG_DB}'], check=True, env=env, creationflags=flags)
        print(f'      已创建数据库 {PG_DB}')

    print('\n[完成] 数据库就绪。下一步：')
    print('       python scripts/serve.py      # 启动 API')
    print('       cd frontend && npm run dev   # 启动前端')


if __name__ == '__main__':
    sys.exit(main())
