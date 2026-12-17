"""Short operator lease lets source-reference checks finish before new L2 work.

No source lock/cooldown, task state or budget is modified. Expiration and the
actual native task states make this independent of the operator conversation.
"""
import json,re
from datetime import datetime,timezone
from . import acquisition,store


def parse_lease(value,now):
    try:
        if value['kind']!='metadata_reference_priority' or value['version']!=1:return None
        created=datetime.fromisoformat(value['created_at']);until=datetime.fromisoformat(value['until'])
        if created.tzinfo is None or until.tzinfo is None:return None
        if not created<=now<until or not 0<(until-created).total_seconds()<=600:return None
        ids=value['task_ids']
        if not isinstance(ids,list) or not 1<=len(ids)<=550 or len(set(ids))!=len(ids):return None
        if any(not isinstance(x,str) or not re.fullmatch('[a-f0-9]{32}',x) for x in ids):return None
        return {'task_ids':ids,'until':until}
    except (KeyError,ValueError,TypeError):return None


def pause_seconds(path=None,now=None):
    path=path or acquisition.data_dir()/'service/metadata-priority.json'
    if not path.is_file():return 0
    try:value=json.loads(path.read_text('utf8'))
    except (OSError,ValueError):return 0
    now=now or datetime.now(timezone.utc);lease=parse_lease(value,now)
    if not lease:return 0
    row=store.one("""SELECT EXISTS(SELECT 1 FROM pipeline_queue
        WHERE id=ANY(%s) AND kind='independent_census'
        AND state IN ('queued','running','retry_wait','waiting_children')
        AND next_run_at<%s) pending""",(lease['task_ids'],lease['until']))
    return min(2,(lease['until']-now).total_seconds()) if row['pending'] else 0
