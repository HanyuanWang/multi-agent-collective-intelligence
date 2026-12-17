"""Extract actual completed CLI search events and their bounded source results."""
import json
from urllib.parse import urlsplit

def search_receipts(path):
    receipts=[]
    with open(path,encoding='utf-8',errors='replace') as stream:
        for line in stream:
            try:event=json.loads(line)
            except ValueError:continue
            if event.get('type')!='item.completed':continue
            item=event.get('item') or {}
            if item.get('type') not in {'web_search','web_search_call'}:continue
            results=[];seen=set()
            for result in (item.get('results') or [])[:40]:
                if not isinstance(result,dict):continue
                url=result.get('url')
                try:
                    parsed=urlsplit(url or '')
                    if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or url in seen:continue
                except (ValueError,TypeError):continue
                seen.add(url);results.append({'url':url,'title':str(result.get('title') or '')[:300],
                    'snippet':str(result.get('snippet') or '')[:1000],'provenance':'provider_returned_search_result_not_verified_fact'})
                if len(results)==20:break
            receipts.append({'item_id':item.get('id'),'type':item['type'],'query':item.get('query'),
              'action':item.get('action'),'status':item.get('status'),'results':results,
              'source_urls':[r['url'] for r in results],
              'usage_note':'Actual provider event; snippets are source candidates, not verified identity or company assertions'})
    return receipts
