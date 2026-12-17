"""One manually awakened persistent-batch worker; no weekly timer."""
import threading,uuid,logging
from .weekly_execution import claim,next_person,save_step,finish_person,finish_batch,record_failure,STEPS,stash_step_result
from .weekly_quota import quota_readiness

class WeeklyWorker:
    def __init__(self,connection,handlers,select,quota_path,execution_readiness=None):
        self.connection=connection;self.handlers=handlers;self.select=select;self.quota_path=quota_path
        self.execution_readiness=execution_readiness
        self.owner='weekly-'+uuid.uuid4().hex
        self._wake=threading.Event();self._stop=threading.Event();self._lock=threading.Lock();self._thread=None

    def readiness(self):
        if self.execution_readiness:
            provider=self.execution_readiness()
            if not provider['ready']:return provider
        missing=[s for s in STEPS[:-1] if not callable(self.handlers.get(s))]
        if missing:return {'ready':False,'reason':'采集步骤尚未接通：'+','.join(missing)}
        if self.execution_readiness and provider.get('provider')=='openai_compatible':
            return {'ready':True,'provider':'openai_compatible'}
        return quota_readiness(self.quota_path)

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():return
            self._stop.clear()
            self._thread=threading.Thread(target=self._loop,name='weekly-scholar-worker',daemon=True)
            self._thread.start()
            self._wake.set() # recover persisted work once at application startup

    def wake(self):
        self.start();self._wake.set()

    def close(self):
        self._stop.set();self._wake.set()
        if self._thread:self._thread.join(timeout=3)

    def should_pause(self,jid):
        if self._stop.is_set() or not self.readiness()['ready']:return True
        with self.connection() as c:
            row=c.execute('SELECT status,requested_action,lease_owner FROM weekly_scholar_jobs WHERE job_id=%s',(jid,)).fetchone()
            return not row or row['status']!='running' or row['requested_action']=='pause' or row['lease_owner']!=self.owner

    def _loop(self):
        while not self._stop.is_set():
            self._wake.wait();self._wake.clear()
            if self._stop.is_set():break
            if not self.readiness()['ready']:continue
            try:self.run_one_batch()
            except Exception:
                # A database outage must not cause an unbounded immediate retry loop.
                # Durable state remains available for explicit resume or startup recovery.
                logging.getLogger(__name__).exception('Weekly worker stopped until explicit wake; durable checkpoint retained')
                continue

    def run_one_batch(self):
        with self.connection() as c:job=claim(c,self.owner,lease_seconds=600)
        if not job:return
        jid=job['job_id'];aid=None
        try:
            with self.connection() as c:
                count=c.execute('SELECT count(*) n FROM weekly_scholar_items WHERE job_id=%s',(jid,)).fetchone()['n']
            if not count:
                if self.should_pause(jid):raise RuntimeError('pause_before_selection')
                # Selector must write selected people and coverage gaps transactionally.
                self.select(job)
            while not self.should_pause(jid):
                with self.connection() as c:item=next_person(c,jid,self.owner)
                if not item:
                    with self.connection() as c:
                        current=c.execute('SELECT config FROM weekly_scholar_jobs WHERE job_id=%s',(jid,)).fetchone()
                        finish_batch(c,jid,self.owner,current['config'].get('shortfall_reason'))
                    return
                aid=item['author_id'];step=item['current_step']
                if step=='done':
                    with self.connection() as c:
                        finish_person(c,jid,aid,self.owner)
                        guard=c.execute("SELECT config->>'pause_after_completed' AS limit FROM weekly_scholar_jobs WHERE job_id=%s",(jid,)).fetchone()
                        limit=int(guard['limit']) if guard and guard['limit'] else None
                        if limit and limit>0:
                            complete=c.execute("SELECT count(*) AS n FROM weekly_scholar_items WHERE job_id=%s AND status IN ('completed','completed_with_gaps')",(jid,)).fetchone()['n']
                            if complete>=limit:
                                c.execute("UPDATE weekly_scholar_jobs SET requested_action='pause',updated_at=now() WHERE job_id=%s",(jid,))
                    continue
                # No DB transaction is held across network/model I/O.
                pending=item['checkpoint'].get('pending_step') or {}
                result=pending['result'] if pending.get('step')==step else self.handlers[step](job,item,lambda:self.should_pause(jid))
                if self.should_pause(jid):
                    with self.connection() as c:stash_step_result(c,jid,aid,self.owner,step,result)
                    raise RuntimeError('pause_after_step_result_saved')
                with self.connection() as c:save_step(c,jid,aid,self.owner,step,result,lease_seconds=600)
            raise RuntimeError('pause_requested_or_quota_unavailable')
        except Exception as exc:
            with self.connection() as c:record_failure(c,jid,self.owner,type(exc).__name__+':'+str(exc)[:120],aid)
