"""Durable exact dashboard counts, refreshed independently of HTTP requests.

This is a read model, never an acceptance result. Old counts retain their real
observation time; an absent snapshot has unknown counts, never fabricated zeros.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

VERSION = 'dashboard-exact-snapshot-1'
COUNT_FIELDS = (
    'all_indexed_papers', 'metadata_target_total', 'target_verified_dates',
    'target_dates_pending_verification', 'indexed_papers', 'pending_relevance',
    'pending_normalization', 'unknown_first_submission', 'outside_target_window',
    'fulltext_papers', 'fulltext_papers_all_time', 'technical_analysis_complete',
    'technical_analysis_complete_all_time', 'code_linked_papers',
    'code_linked_papers_all_time', 'pending_papers', 'restricted_failed',
    'fulltext_parse_incomplete',
)


def _timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def _epoch(value):
    if not isinstance(value, str):
        raise ValueError('Snapshot time must be an ISO timestamp')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Snapshot time must have a timezone')
    return parsed.timestamp()


def _encode(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError('Unsupported snapshot value: ' + type(value).__name__)


def _serialize(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=_encode)


class SummarySnapshots:
    """One background computation; all HTTP callers only copy the latest value."""

    def __init__(self, path, fingerprint, builder, *, interval=300, retry=30, clock=time.time):
        self.path = Path(path)
        self.fingerprint = fingerprint
        self.builder = builder
        self.interval = interval
        self.retry = retry
        self.clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._snapshot = None
        self._refreshing = False
        self._next_refresh = 0
        self._last_error = None
        self._load()

    def _validate(self, data):
        if not isinstance(data, dict) or any(type(data.get(key)) is not int or data[key] < 0 for key in COUNT_FIELDS):
            raise ValueError('Snapshot must contain all exact non-negative integer counts')
        if not isinstance(data.get('historical'), dict):
            raise ValueError('Missing historical read model')
        observed = _epoch(data['counts_as_of'])
        if observed > self.clock() + 60:
            raise ValueError('Snapshot observation time is in the future')
        return observed

    def _load(self):
        try:
            if not self.path.is_file():
                return
            if self.path.stat().st_size > 10_000_000:
                raise ValueError('Oversized summary snapshot')
            envelope = json.loads(self.path.read_text('utf-8'))
            if envelope.get('version') != VERSION or envelope.get('fingerprint') != self.fingerprint:
                raise ValueError('Snapshot computation or database scope changed')
            value = envelope['value']
            if envelope.get('sha256') != hashlib.sha256(_serialize(value).encode('utf-8')).hexdigest():
                raise ValueError('Snapshot checksum mismatch')
            observed = self._validate(value)
            self._snapshot = value
            self._next_refresh = observed + self.interval
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            # Invalid files are preserved, but never presented as current data.
            self._last_error = {'type': type(exc).__name__, 'message': 'Stored summary rejected; rebuilding from database'}

    def refresh_once(self):
        """Compute outside the serving lock and atomically publish a valid result."""
        with self._lock:
            if self._refreshing:
                return False
            self._refreshing = True
        temporary = None
        try:
            value = json.loads(_serialize(self.builder()))
            self._validate(value)
            encoded = _serialize(value)
            envelope = {'version': VERSION, 'fingerprint': self.fingerprint,
                        'saved_at': _timestamp(self.clock()),
                        'sha256': hashlib.sha256(encoded.encode('utf-8')).hexdigest(), 'value': value}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
            with temporary.open('x', encoding='utf-8') as stream:
                stream.write(_serialize(envelope))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            temporary = None
            with self._lock:
                self._snapshot = value
                self._last_error = None
                self._next_refresh = self.clock() + self.interval
            logging.info('research_dashboard_snapshot_refreshed counts_as_of=%s', value['counts_as_of'])
            return True
        except Exception as exc:
            # Do not expose arbitrary SQL, connection strings or file contents.
            with self._lock:
                self._last_error = {'type': type(exc).__name__, 'message': 'Background statistics refresh failed; retained last successful snapshot'}
                self._next_refresh = self.clock() + self.retry
            logging.warning('research_dashboard_snapshot_failed error_type=%s', type(exc).__name__)
            return False
        finally:
            if temporary is not None:
                # This is our unique unfinished derivative, never user evidence.
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            with self._lock:
                self._refreshing = False

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                delay = max(0, self._next_refresh - self.clock())
            if self._stop.wait(delay):
                break
            self.refresh_once()

    def start(self):
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name='research-dashboard-statistics', daemon=True)
                self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def view(self):
        now = self.clock()
        with self._lock:
            value = copy.deepcopy(self._snapshot)
            error = copy.deepcopy(self._last_error)
            refreshing = self._refreshing
            due = self._next_refresh
        available = value is not None
        age = max(0, now - _epoch(value['counts_as_of'])) if available else None
        stale = bool(available and (age >= self.interval or error))
        if value is None:
            value = {key: None for key in COUNT_FIELDS}
            value.update(counts_as_of=None, data_as_of=None, historical={
                'target_start': '2024-11-03', 'target_end': '2026-11-02', 'verified_complete': False,
            })
        historical = value['historical']
        # A stored check must never become a new live source-coverage approval.
        historical['snapshot_verified_complete'] = historical.get('verified_complete') is True
        historical['snapshot_checked_at'] = value.get('data_as_of') or value.get('counts_as_of')
        historical['verified_complete'] = False
        freshness = historical.setdefault('freshness', {})
        freshness['fresh'] = False
        freshness.setdefault('reasons', []).append('dashboard_snapshot_requires_live_coverage_check')
        value.update(unavailable=not available,
                     counts_status=('stale' if stale else 'ready') if available else ('error' if error else 'warming_up'),
                     counts_refreshing=refreshing, counts_age_seconds=round(age, 1) if age is not None else None,
                     counts_refresh_interval_seconds=self.interval, counts_last_error=error,
                     counts_next_refresh_at=_timestamp(due) if due else None,
                     counts_snapshot_mode='background_exact_snapshot', served_at=_timestamp(now))
        return value


_SERVICE = None
_SERVICE_LOCK = threading.Lock()


def service():
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            from . import historical_api, store
            # No credentials are written into the cache; the digest prevents a
            # prior database, synthetic schema, or changed definition being reused.
            digest = hashlib.sha256(VERSION.encode())
            digest.update(os.getenv('RT_DATABASE_URL', '').encode())
            digest.update(os.getenv('RT_TEST_SCHEMA', '').encode())
            for name in ('historical_api.py', 'coverage_readmodel.py', 'snapshot_proof.py', 'taxonomy.py'):
                digest.update((Path(__file__).parent / name).read_bytes())
            digest.update((store.ROOT / 'config/technology_taxonomy.json').read_bytes())
            data = Path(os.getenv('RT_DATA_DIR') or store.ROOT / 'data')
            _SERVICE = SummarySnapshots(data / 'service/dashboard-summary.json', digest.hexdigest(),
                                        lambda: historical_api.database_summary(background=True))
        return _SERVICE


def start():
    service().start()


def close():
    if _SERVICE is not None:
        _SERVICE.close()


def read():
    current = service()
    current.start()
    return current.view()
