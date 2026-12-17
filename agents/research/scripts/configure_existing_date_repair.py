"""Dry-run default; --apply creates one durable cached existing-ID repair task."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent.snapshot_existing_date_repair import seed

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot-id', default='cornell-arxiv-v310')
    parser.add_argument('--campaign-id')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    result = seed(args.snapshot_id, args.campaign_id, args.apply)
    path = ROOT / 'data/acceptance' / ('existing-date-repair-' + ('applied-' if args.apply else 'dry-run-')
        + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with path.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({key: value for key, value in result.items() if key != 'manifest'} |
        {'record': str(path), 'record_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}, ensure_ascii=False, default=str))
