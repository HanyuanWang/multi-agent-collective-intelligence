"""Heartbeat plus an actual matching container process; not collection proof."""
import os
from pathlib import Path
import sys

sys.path.insert(0, '/app')
from rt_agent import store

role = os.environ.get('RT_WORKER_ROLE')
if role not in ('historical', 'normalization', 'fulltext', 'github', 'linking', 'incremental'):
    raise SystemExit(1)
row = store.one("""SELECT pid,details FROM service_runtime
  WHERE id=%s AND heartbeat>now()-interval '90 seconds'""", (role,))
if not row or row['details'].get('owner') != role + ':' + str(row['pid']):
    raise SystemExit(1)
try:
    command = (Path('/proc') / str(int(row['pid'])) / 'cmdline').read_bytes().decode().split('\0')
    ok = ('stage_worker.py' in command or '/app/stage_worker.py' in command) and '--role' in command
    ok = ok and command[command.index('--role') + 1] == role
except (OSError, ValueError, IndexError):
    ok = False
raise SystemExit(0 if ok else 1)
