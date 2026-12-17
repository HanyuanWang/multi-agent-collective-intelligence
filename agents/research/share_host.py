"""Own-child supervisor for the authenticated viewer and its Quick Tunnel.

Only run after reviewing the gateway and verifying the official cloudflared
binary. This script does not install dependencies, alter firewall rules, or
modify the research/PG service. Stopping it closes only its own child handles.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies

ROOT = Path(__file__).resolve().parent
URL = re.compile(r'https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com\b')


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf-8')
    os.replace(temporary, path)


def record_tunnel_output(process, log, state_directory):
    try:
        for line in iter(process.stdout.readline, b''):
            log.write(line)
            match = URL.search(line.decode('utf-8', errors='replace'))
            if match:
                record = {'url': match.group(), 'observed_at': now(), 'tunnel_pid': process.pid,
                          'requires_login': True, 'read_only': True,
                          'limitation': 'Temporary tunnel hostname can change on tunnel restart'}
                atomic_json(state_directory / 'public-url.json', record)
                with (state_directory / 'url-history.jsonl').open('a', encoding='utf-8') as history:
                    history.write(json.dumps(record) + '\n')
    finally:
        process.stdout.close()
        log.close()


def scoped_tunnel_environment(base):
    """Bridge this installation's existing local proxy into Go's child env only."""
    environment = dict(base)
    proxies = getproxies()
    for value in (proxies.get('https'), proxies.get('http')):
        try:
            parsed = urlsplit(value or '')
            if (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost')
                    and parsed.port == 12000 and parsed.username is None and parsed.password is None
                    and parsed.path in ('', '/') and not parsed.query and not parsed.fragment):
                proxy = 'http://127.0.0.1:12000'
                environment.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy,
                                   http_proxy=proxy, https_proxy=proxy,
                                   NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
                break
        except ValueError:
            pass
    return environment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cloudflared', required=True, help='Absolute path to the verified official binary')
    parser.add_argument('--runtime', default='D:/ResearchTechnologyIntelligenceAgent-runtime')
    args = parser.parse_args()
    runtime = Path(args.runtime).resolve()
    binary = Path(args.cloudflared).resolve(strict=True)
    if binary.name.lower() not in ('cloudflared.exe', 'cloudflared-windows-amd64.exe', 'cloudflared') or not binary.is_file():
        raise RuntimeError('A verified cloudflared executable must be selected explicitly')
    state_directory = runtime / 'share'
    state_directory.mkdir(parents=True, exist_ok=True)
    lock = (state_directory / 'host.lock').open('a+b')
    lock.seek(0, 2)
    if not lock.tell():
        lock.write(b'0')
        lock.flush()
    lock.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    # Do not adopt or terminate an unrelated listener.
    try:
        connection = socket.create_connection(('127.0.0.1', 18791), timeout=1)
    except OSError:
        pass
    else:
        connection.close()
        raise RuntimeError('Port 18791 is occupied; existing listener preserved')
    sys.path[:0] = [str(ROOT), str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps')]
    from rt_agent.share_gateway import ShareSettings, _load_credentials
    _load_credentials(ShareSettings(runtime).credential_path)
    work = runtime / 'work'
    for name in ('tmp', 'pycache'):
        (work / name).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, RT_SHARE_RUNTIME=str(runtime), PYTHONUNBUFFERED='1',
               TEMP=str(work / 'tmp'), TMP=str(work / 'tmp'),
               PYTHONPYCACHEPREFIX=str(work / 'pycache'))
    tunnel_env = scoped_tunnel_environment(env)
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    gateway = tunnel = None
    gateway_log = None
    tunnel_reader = None
    last_tunnel_launch = 0.0
    try:
        while True:
            if gateway is None or gateway.poll() is not None:
                if gateway_log is not None:
                    gateway_log.close()
                gateway_log = (state_directory / 'gateway.log').open('ab', buffering=0)
                gateway = subprocess.Popen([sys.executable, str(ROOT / 'run_share.py')], cwd=ROOT,
                    env=env, stdin=subprocess.DEVNULL, stdout=gateway_log, stderr=gateway_log, creationflags=flags)
            if (tunnel is None or tunnel.poll() is not None) and time.monotonic() - last_tunnel_launch >= 30:
                # Check listener readiness before publishing a route.
                try:
                    probe = socket.create_connection(('127.0.0.1', 18791), timeout=1)
                    probe.close()
                except OSError:
                    pass
                else:
                    last_tunnel_launch = time.monotonic()
                    log = (state_directory / 'tunnel.log').open('ab', buffering=0)
                    try:
                        tunnel = subprocess.Popen([str(binary), 'tunnel', '--no-autoupdate',
                            '--url', 'http://127.0.0.1:18791', '--protocol', 'http2', '--loglevel', 'info'],
                            cwd=state_directory, env=tunnel_env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
                    except BaseException:
                        log.close()
                        raise
                    tunnel_reader = threading.Thread(target=record_tunnel_output,
                        args=(tunnel, log, state_directory), daemon=True)
                    tunnel_reader.start()
            atomic_json(state_directory / 'runtime.json', {
                'host_pid': os.getpid(), 'heartbeat': now(), 'gateway_port': 18791,
                'gateway_pid': gateway.pid if gateway else None,
                'gateway_running': gateway is not None and gateway.poll() is None,
                'tunnel_pid': tunnel.pid if tunnel else None,
                'tunnel_running': tunnel is not None and tunnel.poll() is None,
                'cloudflared': str(binary), 'requires_login': True, 'read_only': True,
                'research_service_preserved': True})
            time.sleep(5)
    finally:
        for process in (tunnel, gateway):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        if tunnel_reader:
            tunnel_reader.join(timeout=2)
        if gateway_log is not None:
            gateway_log.close()
        lock.close()


if __name__ == '__main__':
    main()
