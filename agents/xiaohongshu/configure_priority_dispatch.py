"""Reversible live policy update: retain broad discovery and prioritize researched sources."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
path=root/'throughput-policy.json'
policy=json.loads(path.read_text(encoding='utf-8-sig'))
policy['dispatch_cycle']=['account','detail','publication','keyword','detail','account','detail','profile_review','keyword','detail']
path.write_text(json.dumps(policy,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print('Priority account lanes increased; existing cooldown and browser access latch preserved')
