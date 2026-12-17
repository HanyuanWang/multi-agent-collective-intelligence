"""Provision viewer credentials without printing them. Does not start a tunnel."""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps')]

if __name__ == '__main__':
    from rt_agent.share_gateway import ShareSettings, initialize_credentials
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', default='D:/ResearchTechnologyIntelligenceAgent-runtime')
    parser.add_argument('--public-origin', default=os.getenv('RT_SHARE_PUBLIC_ORIGIN') or None)
    arguments = parser.parse_args()
    print(json.dumps(initialize_credentials(ShareSettings(Path(arguments.runtime).resolve(), configured_public_origin=arguments.public_origin)), ensure_ascii=False))
