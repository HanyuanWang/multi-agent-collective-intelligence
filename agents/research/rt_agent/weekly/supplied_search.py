"""Operator-supplied bounded search receipts, with explicit provenance."""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit

def supplied_envelope(directory, author_id, now=None):
    if not directory:
        return None
    path=Path(directory)/f'{author_id}.json'
    if not path.is_file():
        return None
    payload=json.loads(path.read_text('utf-8-sig'))
    if payload.get('author_id')!=str(author_id) or payload.get('provider')!='operator_web_search':
        raise ValueError('Supplied search identity or provenance mismatch')
    now=now or datetime.now(timezone.utc)
    collected=datetime.fromisoformat(payload['collected_at'].replace('Z','+00:00'))
    if collected.tzinfo is None or not timedelta(0)<=now-collected<=timedelta(days=7):
        raise ValueError('Supplied search receipt expired')
    receipts=payload.get('search_receipts')
    if not isinstance(receipts,list) or not 1<=len(receipts)<=3:
        raise ValueError('Supplied search receipts missing or unbounded')
    sources=[]
    for receipt in receipts:
        if not receipt.get('query') or not isinstance(receipt.get('results'),list):
            raise ValueError('Supplied search query or results missing')
        for row in receipt['results'][:8]:
            url=str(row.get('url') or '')
            part=urlsplit(url)
            if part.scheme not in {'https','http'} or not part.hostname or part.username or part.password:
                continue
            sources.append({'url':url,'title':str(row.get('title') or '')[:300],
                            'snippet':str(row.get('snippet') or '')[:1000]})
    review=payload.get('operator_review')
    founder=payload.get('founder_review')
    if founder is not None:
        if not isinstance(founder,dict) or founder.get('author_id')!=str(author_id) or founder.get('role') not in {'FOUNDER','COFOUNDER'}:
            raise ValueError('Founder review identity or role mismatch')
    if review is not None:
        if review.get('status') not in {'NO_STARTUP_EVIDENCE','STARTUP_RELATED'} or not review.get('reviewer') or not review.get('limitations'):
            raise ValueError('Operator review cannot confirm founder status')
        if not isinstance(review.get('reviewed_source_urls'),list) or not review['reviewed_source_urls']:
            raise ValueError('Operator review requires opened original sources')
        if any(url not in {item['url'] for item in sources} for url in review['reviewed_source_urls']):
            raise ValueError('Reviewed source was absent from search receipts')
    return {'search_receipts':receipts,'prompt_context':json.dumps(sources[:12],ensure_ascii=False)[:12000],
            'operator_supplied':True,'operator_review':review,'founder_review':founder}
