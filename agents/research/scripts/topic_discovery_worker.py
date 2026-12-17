"""Independent durable metadata worker; safe to run beside the six old workers."""
import argparse
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import acquisition, store, topic_discovery


def run(loop=False, migrate=False):
    os.environ['RT_WORKER_ROLE'] = 'topic_discovery'
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    # OS lock automatically releases on exit. Never signal another process.
    lock_path = acquisition.data_dir() / 'service' / 'topic-discovery.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a+b') as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {'status': 'already_running'}
        recovery_needed = True
        migrated = not migrate
        consecutive_failures = 0
        while not stop.is_set():
            stage = 'startup_recovery' if recovery_needed else 'claim_or_process'
            try:
                if not migrated:
                    store.migrate()
                    migrated = True
                if recovery_needed:
                    # OS lock remains held across outages. Requeue only this
                    # role's interrupted claims once the database responds.
                    store.one("""UPDATE pipeline_queue SET state='queued',claimed_by=NULL
                        WHERE role=%s AND state='running' RETURNING id""", (topic_discovery.ROLE,))
                    recovery_needed = False
                stage = 'claim_or_process'
                result = topic_discovery.process_once('topic-discovery:' + str(os.getpid()))
                stage = 'heartbeat'
                store.one('''INSERT INTO service_runtime(id,pid,details) VALUES('topic-discovery',%s,%s)
                    ON CONFLICT(id) DO UPDATE SET pid=excluded.pid,heartbeat=now(),details=excluded.details RETURNING id''',
                    (os.getpid(), topic_discovery.Jsonb({'metadata_only': True, 'last_result': result})))
                if consecutive_failures:
                    logging.info(json.dumps({'event': 'topic_worker_recovered', 'failed_attempts': consecutive_failures}))
                consecutive_failures = 0
            except Exception as exc:
                consecutive_failures += 1
                recovery_needed = True
                delay = min(60, 2 ** min(consecutive_failures, 6))
                # Exception text/tracebacks can contain connection strings.
                # Only the type and fixed operation labels enter service logs.
                error = {'event': 'topic_worker_retry_wait', 'stage': stage,
                         'error_type': type(exc).__name__, 'retry_after': delay}
                logging.warning(json.dumps(error))
                if not loop:
                    return {'status': 'retry_wait', **error}
                stop.wait(delay)
                continue
            if result:
                print(json.dumps(result, ensure_ascii=False, default=str), flush=True)
            if not loop:
                return result
            stop.wait(3 if result else 10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--loop', action='store_true')
    parser.add_argument('--migrate', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    run(loop=args.loop, migrate=args.migrate)
