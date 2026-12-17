"""Validated internal contract; provider-specific parsing must supply explicit semantics."""
from datetime import date
from urllib.parse import urlsplit

FIELDS = ('company_id', 'company_name', 'credit_code', 'financing_date',
          'announcement_date', 'financing_round', 'financing_amount', 'currency',
          'valuation', 'investors', 'lead_investors', 'source_provider',
          'source_record_id', 'source_url')

def validate_event(record):
    if record.get('event_kind') != 'financing':
        raise ValueError('Only explicit financing records are admissible')
    if record.get('subject_role') != 'recipient':
        raise ValueError('Investment activity must identify the financing recipient')
    for field in ('company_id', 'company_name', 'source_provider', 'source_record_id'):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ValueError(f'Missing {field}')
    result = {field: record.get(field) for field in FIELDS}
    for field in ('financing_date', 'announcement_date'):
        value = result[field]
        if value is not None:
            if not isinstance(value, str):
                raise ValueError(f'{field} must be an ISO date or null')
            date.fromisoformat(value)
    if result['financing_amount'] is not None:
        if record.get('amount_kind') != 'financing_amount':
            raise ValueError('Amount semantics are not financing amount')
        if str(result['financing_amount']).strip() in ('', '未披露', '未公开', '未知', '不详'):
            result['financing_amount'] = None
    for field in ('investors', 'lead_investors'):
        if result[field] is None:
            result[field] = []
        if not isinstance(result[field], list):
            raise ValueError(f'{field} must be a list')
    if result['source_url']:
        parsed = urlsplit(result['source_url'])
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError('Invalid source URL')
    result['evidence_status'] = 'provider_reported'
    return result
