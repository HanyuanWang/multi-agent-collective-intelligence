"""Bounded, fair discovery pages; existing fetch backpressure stays authoritative."""
def choose_discovery(rows,open_slots,started_keywords,started_accounts,query_order,max_tabs=3):
 active=[r for r in rows if r['has_tab']]
 fresh=[r for r in rows if not r['has_tab']]
 if open_slots<max_tabs and fresh:
  preferred='account' if started_keywords>=2*(started_accounts+1) else 'keyword'
  pool=[r for r in fresh if r['kind']==preferred] or fresh
  rank={q:i for i,q in enumerate(query_order)}
  return min(pool,key=lambda r:(-r['priority'],int(r.get('attempts',0)>0),rank.get(r['target'],1000000) if not r.get('attempts',0) else 1000000,r['next_run'],str(r['id'])))['id']
 if active:
  return min(active,key=lambda r:(r['next_run'],-r['priority'],str(r['id'])))['id']
 return None

def choose_comments(rows,open_slots,max_tabs=2):
 """Alternate two retained public comment pages at the existing request rate."""
 active=[r for r in rows if r['has_tab']]
 fresh=[r for r in rows if not r['has_tab']]
 if open_slots<max_tabs and fresh:
  return min(fresh,key=lambda r:(-r['priority'],r['next_run'],str(r['id'])))['id']
 if active:
  return min(active,key=lambda r:(r['next_run'],-r['priority'],str(r['id'])))['id']
 return None
