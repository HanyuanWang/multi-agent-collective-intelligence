"""Restart only child handles identified by this project's host runtime record."""
import json
import argparse
from pathlib import Path
import psutil

ROOT = Path(__file__).resolve().parents[1]

if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--child',action='append')
    args=parser.parse_args()
    runtime = json.loads((ROOT / 'data/service/runtime.json').read_text('utf-8'))
    if args.child and any(name not in runtime['children'] for name in args.child):
        raise ValueError('Unknown child; no processes stopped')
    stopped = []
    for name in runtime['children']:
        if args.child and name not in args.child:continue
        expected_script='run.py' if name=='api' else 'worker_main.py' if name=='worker' else 'stage_worker.py'
        child = runtime['children'][name]
        try:
            process = psutil.Process(child['pid'])
            argv = process.cmdline()
            if process.ppid() != runtime['host_pid'] or str(ROOT / expected_script) not in argv:
                raise RuntimeError('Runtime PID identity mismatch; preserved')
            process.terminate()
            stopped.append({'name': name, 'pid': process.pid})
        except psutil.NoSuchProcess:
            pass
    print(json.dumps({'stopped_own_children': stopped, 'host_retained': runtime['host_pid'],
                      'restart': 'Existing background host restarts them within five seconds'}))
