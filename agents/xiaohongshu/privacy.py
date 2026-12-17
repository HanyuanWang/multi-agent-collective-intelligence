"""Server-side privacy boundary: uploads never become network evidence."""
import hashlib
import hmac
import json
import secrets
import threading
import uuid
import contextvars
from pathlib import Path
from urllib.parse import unquote_plus

ROOT = Path(__file__).resolve().parent
PRIVATE_ROOT = ROOT / 'data/private'
_KEY = secrets.token_bytes(32)
_LOCK = threading.RLock()
_protected = set()
NETWORK_DEADLINE=contextvars.ContextVar('public_network_deadline',default=None)
FIELDS = ('title', 'url', 'date', 'content', 'fetch_state', 'warning','publisher','channel','source_role','identity_status','evidence_kind','evidence_tier','research_questions','relevance_reason')


def save_private(title, text):
    """Return a local handle, never inline private text in a research request."""
    identifier = uuid.uuid4().hex
    record = {'id': identifier, 'title': str(title)[:200], 'content': str(text), 'classification': 'private'}
    with _LOCK:
        PRIVATE_ROOT.mkdir(parents=True, exist_ok=True)
        path = PRIVATE_ROOT / (identifier + '.json')
        path.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        remember(record)
    return {'private_id': identifier, 'title': record['title'], 'characters': len(text), 'classification': 'private',
            'notice': '仅在本地解析与保存；不参与联网搜索、模型分析或远程向量化。'}


def remember(record):
    if len(record.get('title', '')) >= 6:
        _protected.add(record['title'])
    text = record.get('content', '')
    # A second boundary catches accidentally forwarded excerpts and filenames.
    for line in text.splitlines():
        line = line.strip()
        if len(line) >= 24:
            _protected.add(line[:120])
    if len(text) >= 24:
        for offset in range(0, min(len(text), 160000)-23, 80):
            _protected.add(text[offset:offset+48])


def load_private(identifier):
    if not isinstance(identifier, str) or len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
        raise ValueError('私密资料编号无效。')
    with _LOCK:
        path = PRIVATE_ROOT / (identifier + '.json')
        if not path.exists():
            raise ValueError('本地私密资料不存在。')
        record = json.loads(path.read_text('utf-8'))
        remember(record)
        return record


def private_summary(identifier):
    record = load_private(identifier)
    return {'private_id': identifier, 'title': record['title'], 'characters': len(record['content']), 'classification': 'private',
            'notice': '本地存档，未发送给联网模型；未配置本地模型，未执行综合分析。'}


def _canonical(source):
    return json.dumps({k: str(source.get(k, '')) for k in FIELDS}, ensure_ascii=False, sort_keys=True).encode()


def issue_public(source):
    """Internal retrieval adapters only. No HTTP endpoint issues this proof."""
    clean = {k: str(source.get(k, '')) for k in FIELDS}
    clean['classification'] = 'public_web'
    clean['_proof'] = hmac.new(_KEY, _canonical(clean), hashlib.sha256).hexdigest()
    return clean


def is_public(source):
    return isinstance(source, dict) and source.get('classification') == 'public_web' and hmac.compare_digest(
        str(source.get('_proof', '')), hmac.new(_KEY, _canonical(source), hashlib.sha256).hexdigest())


def require_public(sources):
    if not isinstance(sources, list) or any(not is_public(s) for s in sources):
        raise ValueError('隐私拦截：只有后台联网取得的公开资料可用于联网模型。上传或粘贴材料只能留在本地。')


def check_outbound(payload):
    def walk(value):
        if isinstance(value, dict):
            if value.get('classification') == 'private' or 'private_id' in value or 'private_materials' in value:
                raise ValueError('隐私拦截：请求包含本地保密资料。')
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value: walk(item)
    walk(payload)
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    with _LOCK:
        if any(fragment and fragment in text for fragment in _protected):
            raise ValueError('隐私拦截：外发请求命中了本地保密资料内容或文件名。')


def check_url(url):
    check_outbound(unquote_plus(url))


# Restore the outgoing-content guard after restart without exposing text to models.
if PRIVATE_ROOT.exists():
    for path in PRIVATE_ROOT.glob('*.json'):
        try:
            remember(json.loads(path.read_text('utf-8')))
        except (OSError, ValueError):
            pass
