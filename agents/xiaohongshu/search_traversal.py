"""Normal visible-page traversal. Persist each observation before scrolling again."""
import time
from browser_cdp import CDP
STATE_JS="({url:location.href,text:document.body?.innerText?.slice(0,2000),notes:!!document.querySelector('section.note-item'),login:[...document.querySelectorAll('.login-container,.login-modal')].some(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden')})"
SCROLL_JS="(()=>{let el=document.querySelector('section.note-item');for(let p=el?.parentElement;p;p=p.parentElement){if(p.scrollHeight>p.clientHeight+50&&['auto','scroll'].includes(getComputedStyle(p).overflowY)){const before=p.scrollTop;p.scrollTop=p.scrollHeight;return {before,after:p.scrollTop}}}const p=document.scrollingElement;const before=p.scrollTop;p.scrollTop=p.scrollHeight;return {before,after:p.scrollTop}})()"

def traverse(page,read_js,persist,resume=0,budget=3,sleep=time.sleep):
    resume=max(0,min(int(resume),30));budget=max(1,min(int(budget),30-resume or 1))
    seen=set();stagnant=0;history=[];reason='BATCH_BUDGET_REACHED'
    for index in range(resume+budget):
        CDP.check(page.evaluate(STATE_JS) or {})
        rows=page.evaluate(read_js) or []
        ids={r['note_id'] for r in rows if r.get('note_id')}
        fresh=ids-seen
        # Replay observations are persisted too: ranking can change between runs.
        observation={'index':index,'phase':'replay' if index<resume else 'advance','visible':len(rows),'unique_in_run':len(fresh)}
        persist(rows,observation)  # must commit; exception stops before next scroll
        seen.update(ids);history.append(observation)
        if index>=resume:
            stagnant=stagnant+1 if not fresh else 0
            if stagnant>=2:reason='SEARCH_DEPTH_LIMITED';break
        if index+1>=resume+budget:break
        move=page.evaluate(SCROLL_JS) or {}
        if move and move.get('after')==move.get('before'):
            reason='SEARCH_DEPTH_LIMITED';break
        sleep(8)
    return {'batches':len(history),'unique_observed':len(seen),'next_scroll':max(0,len(history)-1),'reason':reason,'history':history,'historical_complete':False}
