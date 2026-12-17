"""Cross-process advisory lock for one canonical public body acquisition."""
from contextlib import contextmanager
from contextvars import ContextVar
import wi_db as db
from wi_acquisition import canonical_url

_HELD=ContextVar('held_public_body_locks',default=frozenset())

class AcquisitionBusy(RuntimeError):
    """Local contention, never a remote access/rate-limit verdict."""
    retry_seconds=60
    def __init__(self):super().__init__('The same public article URL is already being acquired; retry locally after 60 seconds')

@contextmanager
def public_body_lock(url):
    key='public-body:'+db.SCHEMA+':'+canonical_url(url)
    if key in _HELD.get():
        yield
        return
    with db.connection() as conn:
        conn.autocommit=True
        locked=conn.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0)) acquired',(key,)).fetchone()['acquired']
        if not locked:raise AcquisitionBusy()
        token=_HELD.set(_HELD.get()|{key})
        try:yield
        finally:
            _HELD.reset(token)
            conn.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))
