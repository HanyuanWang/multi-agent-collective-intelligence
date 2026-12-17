"""Event-first contracts. No company-list fallback or speculative provider URLs."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol, Literal
from zoneinfo import ZoneInfo

SECTORS = ('具身智能', 'AI for Science', 'AI Agent与自进化', 'AI基础模型',
           'AI芯片与基础设施', 'AI开发工具', '企业级AI应用', '垂直行业AI', '其他AI技术')

@dataclass(frozen=True)
class EventQuery:
    date_start: date
    date_end: date
    date_basis: Literal['financing_date', 'announcement_date', 'discovered_at'] = 'financing_date'
    rounds: tuple[str, ...] = ('种子轮', '天使轮', 'Pre-A轮', 'A轮', 'A+轮')
    region: str = '中国境内'
    include_extended: bool = False
    page_size: int = 20

    def __post_init__(self):
        if self.date_end < self.date_start or not 1 <= self.page_size <= 100:
            raise ValueError('Invalid event window or page size')
        if self.date_basis not in ('financing_date', 'announcement_date', 'discovered_at'):
            raise ValueError('Unknown date semantics')

    @classmethod
    def weekly(cls):
        end = datetime.now(ZoneInfo('Asia/Shanghai')).date()
        return cls(end - timedelta(days=6), end)

@dataclass(frozen=True)
class FeedCapability:
    status: str = 'EVENT_FEED_UNAVAILABLE'
    official_document: str | None = None
    tool_name: str | None = None
    no_company_input: bool = False
    date_filter: bool = False
    pagination: bool = False
    programmatic_license: bool = False
    storage_license: bool = False

    @property
    def ready(self):
        return (self.status == 'READY' and bool(self.official_document) and
                self.no_company_input and self.date_filter and self.pagination and
                self.programmatic_license and self.storage_license)

@dataclass
class EventPage:
    events: list[dict]
    next_cursor: str | None
    total: int | None = None
    raw: dict = field(default_factory=dict)

class OfficialEventFeed(Protocol):
    """Implemented only against an entitled official API or licensed subscription.

    Internal query names are not claimed to be Tianyancha API parameters.
    The concrete adapter must map its verified Schema and date semantics.
    """
    capability: FeedCapability
    def fetch_page(self, query: EventQuery, cursor: str | None) -> EventPage: ...

class UnavailableTianyanchaFeed:
    capability = FeedCapability()
    def fetch_page(self, query, cursor=None):
        raise RuntimeError('EVENT_FEED_UNAVAILABLE')

def readiness(feed=None):
    cap = (feed or UnavailableTianyanchaFeed()).capability
    return {'ready': cap.ready, 'market_discovery': cap.ready,
            'mode': 'financing_event_discovery', 'status': cap.status,
            'reason': '' if cap.ready else '尚未取得无需企业名称的官方融资事件列表接口及采集、存储许可。',
            'fallback_to_company_monitor': False,
            'metrics': {k: 0 for k in ('queried_events', 'new_companies', 'ai_companies',
                'seed_companies', 'angel_companies', 'pre_a_companies', 'a_companies',
                'enriched_companies', 'inserted_companies', 'failures', 'restricted', 'api_calls')},
            'actual_cost': None, 'companies': []}

def event_time_group(event: dict, query: EventQuery) -> str:
    for key, label in (('financing_date', 'FINANCED_IN_WINDOW'),
                       ('announcement_date', 'ANNOUNCED_IN_WINDOW'),
                       ('discovered_at', 'HISTORICAL_NEWLY_RECORDED')):
        value = event.get(key)
        if value and query.date_start <= date.fromisoformat(str(value)[:10]) <= query.date_end:
            return label
    return 'OUTSIDE_WINDOW_OR_UNKNOWN'

def validate_sector(primary_sector, business_evidence):
    if not business_evidence or primary_sector not in SECTORS:
        return {'primary_sector': None, 'classification_status': 'PRIMARY_SECTOR_PENDING'}
    if not all(e.get('source_url') and e.get('quote') and e.get('field') in
               ('core_product', 'main_business', 'core_technology') for e in business_evidence):
        return {'primary_sector': None, 'classification_status': 'PRIMARY_SECTOR_PENDING'}
    return {'primary_sector': primary_sector, 'classification_status': 'EVIDENCE_BACKED'}

class DiscoveryStore(Protocol):
    """A persistent implementation must lock a run and commit page data atomically.

    reserve_call must durably reserve budget BEFORE the external call. commit_page
    stores the raw response, normalized records, versions and cursor in one
    transaction. Event identity is provider + record ID, never a company name.
    """
    def reserve_call(self, run_id: str, max_calls: int) -> bool: ...
    def checkpoint(self, run_id: str) -> dict: ...
    def commit_page(self, run_id: str, page: EventPage, records: list[dict]) -> None: ...
    def mark_failure(self, run_id: str, code: str) -> None: ...

def collect_event_pages(feed: OfficialEventFeed, store: DiscoveryStore,
                        query: EventQuery, run_id: str, max_calls: int):
    """Event discovery only; enrichment is downstream of durable raw events.

    Never invoke a company source, even if feed permission fails. A checkpoint
    is bound to the immutable query by the persistent run creator.
    """
    if not feed.capability.ready:
        return {'status': feed.capability.status if feed.capability.status != 'READY' else 'SOURCE_NOT_ENTITLED', 'api_calls': 0}
    if max_calls < 1:
        raise ValueError('A positive call budget is required')
    checkpoint = store.checkpoint(run_id)
    if checkpoint.get('complete'):
        return {'status': 'COMPLETE', 'api_calls': 0}
    cursor = checkpoint.get('cursor')
    visited = set(checkpoint.get('visited_cursors', []))
    calls = 0
    while True:
        if cursor in visited:
            store.mark_failure(run_id, 'PAGINATION_LOOP')
            return {'status': 'PAGINATION_LOOP', 'api_calls': calls}
        if not store.reserve_call(run_id, max_calls):
            return {'status': 'BUDGET_EXHAUSTED', 'api_calls': calls}
        calls += 1
        try:
            page = feed.fetch_page(query, cursor)
            records = [normalize_event(item, query) for item in page.events]
            if page.next_cursor is not None and (page.next_cursor == cursor or page.next_cursor in visited):
                raise ValueError('PAGINATION_LOOP')
            store.commit_page(run_id, page, records)
        except Exception:
            store.mark_failure(run_id, 'PAGE_FAILED')
            raise
        visited.add(cursor)
        cursor = page.next_cursor
        if cursor is None:
            return {'status': 'COMPLETE', 'api_calls': calls}

def normalize_event(item: dict, query: EventQuery) -> dict:
    """Accept only adapter-normalized semantics, not guessed vendor fields."""
    for key in ('source_provider', 'source_record_id', 'source_url', 'company_name', 'discovered_at'):
        if not item.get(key):
            raise ValueError('Missing event evidence: ' + key)
    if item.get('record_type') != 'financing':
        raise ValueError('Shareholder/capital changes are not financing events')
    amount = item.get('financing_amount')
    if amount is not None and item.get('amount_semantics') != 'event_financing':
        raise ValueError('Financing amount semantics unverified')
    fields = ('financing_event_id', 'company_name', 'company_id', 'financing_round',
              'financing_amount', 'original_amount_text', 'currency', 'financing_date',
              'announcement_date', 'discovered_at', 'source_provider', 'source_record_id',
              'source_url', 'evidence_status')
    result = {key: item.get(key) for key in fields}
    for key in ('lead_investors', 'follow_investors', 'other_investors'):
        result[key] = item.get(key) or []
    result['time_group'] = event_time_group(result, query)
    result['evidence_status'] = result['evidence_status'] or 'needs_review'
    return result
