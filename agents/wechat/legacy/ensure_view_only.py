"""Restore local browsing only; never invoke the collection/login supervisor."""
import os
from datetime import datetime, timezone
os.environ['WI_DISABLE_WORKER'] = '1'
os.environ['WI_READ_ONLY'] = '1'
import ensure_running as supervisor

PORT = int(os.environ.get('WI_PORT') or 18780)


def main():
    observation = {'observed_at': datetime.now(timezone.utc).isoformat(),
                   'supervisor': 'view_only', 'read_only': True, 'collection_enabled': False}
    try:
        ready = supervisor.ensure_existing_database()
    except Exception as exc:
        ready = False
        observation['database_error'] = type(exc).__name__
    observation['database_ready'] = ready
    if not ready:
        observation['agent'] = {'state': 'BLOCKED_DATABASE'}
        supervisor.record_observation(observation)
        return 1
    root = supervisor.ROOT
    (root / 'logs').mkdir(exist_ok=True)
    agent = supervisor.ensure_service(root / 'server.py', [], root / 'logs/server.pid',
        'view-only-server', PORT, '/api/health', 'wechat_intelligence', allow_start=ready)
    observation['agent'] = agent
    health = agent.get('health') or {}
    if health and (health.get('worker_alive') or not health.get('read_only')):
        observation['mode_mismatch'] = True
    qos_ok = True
    if agent['state'] in ('READY', 'STARTED') and not observation.get('mode_mismatch'):
        from wi_view_qos import configure_read_only_web_qos
        observation['web_qos'] = configure_read_only_web_qos(root, expected_pid=agent.get('started_pid'))
        qos_ok = observation['web_qos']['state'] in ('HIGH_QOS_SET', 'ALREADY_HIGH_QOS', 'UNSUPPORTED_PLATFORM')
    supervisor.record_observation(observation)
    return 0 if agent['state'] in ('READY', 'STARTED') and not observation.get('mode_mismatch') and qos_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
