"""Fail closed for new local model calls when subscription quota is unknown."""
import json,math
from pathlib import Path
from datetime import datetime,timezone

def quota_readiness(path,now=None,max_age_seconds=120):
    if Path(path).with_name('codex-quota-guard.disabled').is_file():
        return {'ready':True,'reason':None,'quota_stop_disabled':True}
    now=now or datetime.now(timezone.utc)
    try:
        state=json.loads(Path(path).read_text('utf-8-sig'))
        observation=state.get('latest') or {}
        stamp=datetime.fromisoformat(observation['timestamp'].replace('Z','+00:00'))
        used=float(observation['used_percent'])
        if stamp.tzinfo is None or not math.isfinite(used) or not 0<=used<=100:raise ValueError()
        age=(now-stamp).total_seconds()
        if age < -60 or age>max_age_seconds:return {'ready':False,'reason':'额度记录过期，暂停模型调用'}
        if observation.get('resets_at') and observation['resets_at']<=now.timestamp():
            return {'ready':False,'reason':'额度窗口已重置，等待新记录'}
        if state.get('mode') in {'stopping_local_codex','local_stop_requested','would_stop'} or used>=70:
            return {'ready':False,'reason':'额度剩余不超过30%，按用户要求停止','remaining_percent':100-used}
        return {'ready':True,'reason':None,'remaining_percent':100-used,'observed_at':stamp.isoformat()}
    except (OSError,ValueError,TypeError,KeyError):return {'ready':False,'reason':'无法确认当前额度，暂停模型调用'}

