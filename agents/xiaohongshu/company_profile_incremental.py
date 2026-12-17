"""Incremental reconciliation using existing raw data and the durable profile queue."""
import threading
import logging
from company_profile_worker import initialize, step
import pg_store as s


def reconcile_once():
    with s.db() as c:
        paused=c.execute('select paused from company_profile_control').fetchone()['paused']
    if paused:
        return {'status':'paused'}
    # Schema migration is an explicit installation/init step, never a minute tick.
    counts=initialize(migrate=False)
    with s.db() as c:
        control=c.execute('select * from company_profile_control').fetchone()
    if not control.get('auto_enabled'):
        return {'queued_snapshot':counts,'model_calls':0}
    if not control.get('auto_enabled_at'):
        return {'queued_snapshot':counts,'status':'automatic_activation_time_required','model_calls':0}
    return {'queued_snapshot':counts,'processed':step(1,automatic=True)}


def install(app):
    stop=threading.Event()
    def run():
        while not stop.wait(60):
            try:
                reconcile_once()
            except Exception as exc:
                logging.getLogger(__name__).error('Profile reconciliation failed: %s',type(exc).__name__)
    @app.on_event('startup')
    def start():
        threading.Thread(target=run,name='company-profile-incremental',daemon=True).start()
    @app.on_event('shutdown')
    def shutdown():
        stop.set()
