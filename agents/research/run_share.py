"""Run the read-only gateway locally or behind one explicit HTTPS server proxy.

No public listener or trusted forwarding wildcard is enabled by default. Server
Compose exposes this process only to its fixed-IP HTTPS reverse proxy.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / '.local-deps'))
sys.path.insert(0, str(ROOT / '.vendor'))
sys.path.insert(0, str(ROOT))


def configuration(environ=None):
    from rt_agent.share_gateway import ShareSettings, trusted_proxy_addresses
    environ = os.environ if environ is None else environ
    default_runtime = 'D:/ResearchTechnologyIntelligenceAgent-runtime' if os.name == 'nt' else str(ROOT / 'data')
    runtime = Path(environ.get('RT_SHARE_RUNTIME', default_runtime)).resolve()
    configured_origin = environ.get('RT_SHARE_PUBLIC_ORIGIN') or None
    settings = ShareSettings(runtime, configured_public_origin=configured_origin,
                             upstream=environ.get('RT_SHARE_UPSTREAM', 'http://127.0.0.1:18790'))
    bind = environ.get('RT_SHARE_BIND_HOST', '127.0.0.1')
    if bind not in ('127.0.0.1', '0.0.0.0'):
        raise ValueError('RT_SHARE_BIND_HOST must be loopback or the isolated container bind')
    if bind == '0.0.0.0' and (not settings.configured_public_origin or not environ.get('RT_SHARE_FORWARDED_ALLOW_IPS')):
        raise ValueError('Container bind requires an explicit HTTPS origin and exact reverse proxy IP')
    trusted = trusted_proxy_addresses(environ.get('RT_SHARE_FORWARDED_ALLOW_IPS', '127.0.0.1'))
    return settings, {'host': bind, 'port': 18791, 'access_log': False,
                      'proxy_headers': True, 'forwarded_allow_ips': trusted,
                      'limit_concurrency': 32, 'backlog': 64}


if __name__ == '__main__':
    import uvicorn
    from rt_agent.share_gateway import create_app
    settings, options = configuration()
    uvicorn.run(create_app(settings), **options)
