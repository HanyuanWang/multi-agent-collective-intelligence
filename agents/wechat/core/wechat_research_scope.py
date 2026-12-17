"""Research-workbench-only removal scope; shared corpus and workers unchanged."""
from contextlib import contextmanager
from contextvars import ContextVar
import time,threading
import wi_db as db
ACTIVE=ContextVar('wechat_research_only_scope',default=False)

def install(app):
    if getattr(db,'_research_scoped_connection',False):return
    original=db.connection
    @contextmanager
    def connection():
        with original() as c:
            if ACTIVE.get():
                c.execute('SET LOCAL search_path=wechat_research_scope,wechat_intelligence,pg_catalog')
            yield c
    db.connection=connection
    db._research_scoped_connection=True
    # The old snapshot belongs to the shared corpus, not this removed scope.
    import wi_research_quality as quality
    original_snapshot=quality.overview_snapshot
    snapshot={};lock=threading.Lock()
    def overview_snapshot():
        if not ACTIVE.get():return original_snapshot()
        with lock:
            if time.monotonic()-snapshot.get('at',-1000)>120:
                value=quality.overview()
                value['statistics_snapshot']={'status':'READY','refresh_state':'READY','scope':'research_wechat_only',
                    'stale':False,'ttl_seconds':120,'live_query_executed':True}
                snapshot.update(value=value,at=time.monotonic())
            return snapshot['value']
    quality.overview_snapshot=overview_snapshot
    @app.middleware('http')
    async def research_scope(request,call_next):
        token=ACTIVE.set(True)
        try:return await call_next(request)
        finally:ACTIVE.reset(token)

