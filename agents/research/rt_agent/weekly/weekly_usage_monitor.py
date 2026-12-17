"""Observe this child session only; cumulative reported usage is not a hard cap."""
import json
from pathlib import Path
from datetime import datetime,timedelta

class JsonlTail:
    def __init__(self,path):self.path=Path(path);self.offset=0;self.pending=b''
    def read(self):
        try:
            with self.path.open('rb') as f:
                if f.seek(0,2)<self.offset:self.offset=0;self.pending=b''
                f.seek(self.offset);chunk=f.read(4*1024*1024);self.offset=f.tell()
        except FileNotFoundError:return []
        lines=(self.pending+chunk).split(b'\n');self.pending=lines.pop()
        if len(self.pending)>4*1024*1024:self.pending=b''
        out=[]
        for raw in lines:
            try:
                event=json.loads(raw)
                if isinstance(event,dict):out.append(event)
            except (ValueError,UnicodeError):continue
        return out

def valid_usage(value):
    if not isinstance(value,dict):return None
    inp,out=value.get('input_tokens'),value.get('output_tokens')
    if any(not isinstance(v,int) or isinstance(v,bool) or v<0 for v in (inp,out)):return None
    return {'input_tokens':inp,'output_tokens':out,'total_tokens':inp+out}

class UsageMonitor:
    def __init__(self,events_path,sessions_root,started_at):
        self.events=JsonlTail(events_path);self.root=Path(sessions_root);self.started_at=started_at
        self.session_id=None;self.session_tail=None;self.observed=None;self.completed_usage=None
        self.next_lookup=0;self.polls=0
    def poll(self):
        self.polls+=1
        for event in self.events.read():
            if event.get('type')=='thread.started':
                sid=event.get('thread_id')
                if isinstance(sid,str) and len(sid)==36 and all(x in '0123456789abcdef-' for x in sid.lower()):self.session_id=sid
            if event.get('type')=='turn.completed':
                usage=valid_usage(event.get('usage'))
                if usage:self.completed_usage=usage;self._observe(usage)
        # Search only date folders near this process start, at most once per 10 polls.
        if self.session_id and not self.session_tail and self.polls>=self.next_lookup:
            self.next_lookup=self.polls+10
            day=datetime.fromtimestamp(self.started_at)
            found=[]
            for delta in (-1,0,1):
                directory=self.root/(day+timedelta(days=delta)).strftime('%Y/%m/%d')
                if directory.is_dir():found.extend(directory.glob('*'+self.session_id+'.jsonl'))
            if len(found)==1:self.session_tail=JsonlTail(found[0])
        if self.session_tail:
            for event in self.session_tail.read():
                if event.get('type')!='event_msg':continue
                payload=event.get('payload') or {}
                if payload.get('type')!='token_count':continue
                usage=valid_usage((payload.get('info') or {}).get('total_token_usage'))
                if usage:self._observe(usage)
        return self.observed
    def _observe(self,usage):
        if self.observed is None or usage['total_tokens']>=self.observed['total_tokens']:self.observed=usage
    def receipt(self):
        return {'session_id':self.session_id,'observed_usage':self.observed,
          'session_log_found':self.session_tail is not None,'usage_scope':'provider-reported cumulative usage; updates may arrive after a request; not a hard cap'}
