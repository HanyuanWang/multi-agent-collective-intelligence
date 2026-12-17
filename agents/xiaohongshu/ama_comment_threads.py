"""Preserve visible discussion roots without inferring direct reply targets."""
import re
ID=re.compile(r'^[a-f0-9]{24}$')
COMMENTS_JS=r"""(()=>[...document.querySelectorAll('.comment-item')].map(e=>{const own=s=>[...e.querySelectorAll(s)].find(n=>n.closest('.comment-item')===e);const a=own('.author-wrapper a.name');const sub=e.classList.contains('comment-item-sub');const container=e.closest('.parent-comment');const root=sub?[...container?.children||[]].find(n=>n.matches('.comment-item:not(.comment-item-sub)')):e;return {id:e.id?.replace(/^comment-/,''),author_id:a?.getAttribute('data-user-id')||a?.href.match(/profile\/([a-f0-9]{24})/)?.[1],author_name:a?.innerText,text:own('.content .note-text')?.innerText||'',date_display:own('.info .date')?.innerText,is_reply:sub,thread_root_id:root?.id?.replace(/^comment-/,'')}}).filter(x=>x.text))()"""

def merge_metadata(existing,comment,observed_at):
    """Only admit IDs observed in the DOM; retain conflicting observations."""
    result=dict(existing or {})
    root=comment.get('thread_root_id') or ''
    cid=comment.get('id') or ''
    if not ID.fullmatch(root) or not ID.fullmatch(cid):return result
    if (comment.get('is_reply') and root==cid) or (not comment.get('is_reply') and root!=cid):return result
    observations=list(result.get('thread_root_observations') or [])
    if not any(x.get('root_id')==root for x in observations):
        observations.append({'root_id':root,'observed_at':observed_at,'method':'VISIBLE_DOM_PARENT_COMMENT_V1'})
    roots={x['root_id'] for x in observations}
    result.update(thread_root_observations=observations,thread_root_id=root if len(roots)==1 else None,
                  thread_status='ROOT_OBSERVED' if len(roots)==1 else 'CONFLICTED')
    # The root identifies the discussion, not the exact person/comment replied to.
    result.setdefault('reply_parent','unknown')
    return result

def enrich(c,note_id,comments,observed_at=None):
    if observed_at is None:
        from datetime import datetime,timezone
        observed_at=datetime.now(timezone.utc).isoformat()
    existing={x['platform_comment_id']:x for x in c.execute('select comment_key,platform_comment_id,metadata from ama_comments where note_id=%s',(note_id,)).fetchall() if x['platform_comment_id']}
    changed=conflicts=0
    for x in comments:
        row=existing.get(x.get('id'))
        if not row:continue
        metadata=merge_metadata(row['metadata'],x,observed_at)
        if metadata==row['metadata']:continue
        from pg_store import Jsonb
        c.execute('update ama_comments set metadata=%s where note_id=%s and comment_key=%s',(Jsonb(metadata),note_id,row['comment_key']))
        row['metadata']=metadata
        changed+=1;conflicts+=metadata.get('thread_status')=='CONFLICTED'
    return {'thread_metadata_added':changed,'thread_conflicts_observed':conflicts}
