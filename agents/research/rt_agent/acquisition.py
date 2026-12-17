"""Read-only public research connectors. No investment-platform runtime dependency.

Network fetches pin a validated public IP while preserving TLS hostname verification.
Redirect targets are revalidated and GitHub credentials never leave api.github.com.
Raw files remain local: a raw_path is not permission to redistribute its contents.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

EXTRACTOR_VERSION = "sections-1.6"
_THREAD_LOCK = threading.Lock()
_PROVIDER_THREAD_LOCKS = {}
_NS = {"a": "http://www.w3.org/2005/Atom", "ar": "http://arxiv.org/schemas/atom",
       "o": "http://a9.com/-/spec/opensearch/1.1/"}
_ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]+/\d{7})(?:v\d+)?", re.I)
_ROBOTICS = re.compile(r"\b(?:robot|robots|robotic|robotics|embodied|humanoid)\b|机器人|具身(?:智能)?", re.I)


_REQUEST_ACTIVITY = ContextVar('research_request_activity', default=None)


@contextmanager
def request_activity():
    """Count actual network attempts in this thread, including failed connections."""
    prior = _REQUEST_ACTIVITY.get()
    activity = {'attempts': 0}
    token = _REQUEST_ACTIVITY.set(activity)
    try:
        yield activity
    finally:
        _REQUEST_ACTIVITY.reset(token)
        if prior is not None:
            prior['attempts'] += activity['attempts']


class AcquisitionError(RuntimeError):
    def __init__(self, message, *, code="fetch_failed", retry_after=None,request_started=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after
        self.request_started=request_started


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def data_dir():
    path = stored_path(os.getenv("RT_DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def raw_dir():
    """New source bodies may use a configured volume; existing files stay put."""
    path=stored_path(os.getenv('RT_RAW_DIR',str(data_dir()/'raw'))).expanduser()
    if not path.is_absolute():
        raise AcquisitionError('RT_RAW_DIR must be an absolute local directory',code='invalid_storage_config')
    path.mkdir(parents=True,exist_ok=True)
    return path.resolve()


def allowed_raw_path(path):
    resolved=stored_path(path).resolve()
    roots={raw_dir(),(data_dir()/'raw').resolve()}
    return any(resolved!=root and resolved.is_relative_to(root) for root in roots)


def raw_asset(digest):
    if not re.fullmatch('[a-f0-9]{64}',str(digest)):
        raise AcquisitionError('Invalid source asset digest',code='invalid_raw_digest')
    candidates=[raw_dir()/digest,data_dir()/'raw'/digest]
    return next((path for path in candidates if path.is_file()),candidates[0])


def public_target(url):
    """Return (split URL, pinned address), rejecting any non-global DNS answer."""
    if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 33 for c in url):
        raise AcquisitionError("链接包含空白/控制字符或过长", code="unsafe_url")
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError("http(s) public URL required")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in (80, 443):
            raise ValueError("only public HTTP(S) ports allowed")
        addresses = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
        ips = list(dict.fromkeys(item[4][0] for item in addresses))
        if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
            raise ValueError("private/non-global address blocked")
        return parts, ips[0]
    except OSError as exc:
        raise AcquisitionError("公开域名解析失败: " + str(exc), code="dns_failed") from exc
    except ValueError as exc:
        raise AcquisitionError("公开地址校验失败: " + str(exc), code="unsafe_url") from exc


@contextmanager
def _provider_lock(provider):
    # OS locks coordinate every worker that uses this RT_DATA_DIR; keep the lock
    # through the request so the provider also sees a single active connection.
    lock_dir = data_dir() / "provider-locks"
    lock_dir.mkdir(exist_ok=True)
    with _THREAD_LOCK:
        gate=_PROVIDER_THREAD_LOCKS.setdefault(provider,threading.Lock())
    if not gate.acquire(blocking=False):
        raise AcquisitionError('Shared provider request already active in this process',code='provider_busy',retry_after=15)
    try:
        with _provider_file_lock(lock_dir,provider) as state_path:
            yield state_path
    finally:
        gate.release()


@contextmanager
def _provider_file_lock(lock_dir,provider):
    with (lock_dir / (provider + ".lock")).open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise AcquisitionError('上游全局请求队列已有请求执行，等待共享限流锁',code='provider_busy',retry_after=15) from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise AcquisitionError('上游全局请求队列已有请求执行，等待共享限流锁',code='provider_busy',retry_after=15) from exc
        try:
            yield lock_dir / (provider + ".json")
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _provider(url):
    host = (urlsplit(url).hostname or "").lower()
    if host == "arxiv.org" or host.endswith(".arxiv.org"):
        return "arxiv", 3.1
    if host in ("api.github.com", "github.com", "raw.githubusercontent.com"):
        return "github", 6.1 if "/search/" in url else 1.1
    return "web-" + hashlib.sha256(host.encode()).hexdigest()[:12], 1.0


def _request_once(url, max_bytes, extra_headers):
    started = time.monotonic()
    parts, address = public_target(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    timeout = 90 if parts.hostname == 'oaipmh.arxiv.org' else 25
    try:
        total = float(os.getenv('RT_HTTP_TOTAL_TIMEOUT_SECONDS', '120' if parts.hostname == 'oaipmh.arxiv.org' else '60'))
        if not 0 < total <= 3600:
            raise ValueError('must be finite and within (0, 3600]')
    except ValueError as exc:
        raise AcquisitionError('Invalid RT_HTTP_TOTAL_TIMEOUT_SECONDS', code='invalid_network_timeout') from exc
    deadline = started + total
    expired = threading.Event()
    opened = {'socket': None}

    def remaining():
        value = deadline - time.monotonic()
        if expired.is_set() or value <= 0:
            raise AcquisitionError('HTTP request exceeded its total wall-clock deadline; partial body not accepted',
                                   code='request_deadline_exceeded', retry_after=30)
        return value

    connection = (http.client.HTTPSConnection(parts.hostname, port, timeout=min(timeout, remaining()),
                                            context=ssl.create_default_context())
                  if parts.scheme == "https" else http.client.HTTPConnection(parts.hostname, port, timeout=min(timeout, remaining())))
    # Host stays the original hostname for SNI/certificate verification. A new
    # TCP socket gets only the remaining total time, including the TLS handshake.
    def create_connection(_addr, timeout=timeout, source_address=None):
        sock = socket.create_connection((address, port), min(timeout, remaining()), source_address)
        opened['socket'] = sock
        try:
            sock.settimeout(min(timeout, remaining()))
        except BaseException:
            sock.close()
            raise
        return sock
    connection._create_connection = create_connection

    def expire():
        expired.set()
        # close() alone can leave HTTPResponse.makefile() holding the fd. An
        # explicit shutdown interrupts both slow header lines and drip bodies.
        # Never close the buffered response here: another thread may own its lock.
        for sock in (getattr(connection, 'sock', None), opened['socket']):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except (OSError, ValueError):
                pass
            try:
                sock.close()
            except (OSError, ValueError):
                pass

    watchdog = threading.Timer(remaining(), expire)
    watchdog.daemon = True
    headers = {"User-Agent": "ResearchTechnologyAgent/0.1 (read-only personal research)",
               "Accept-Encoding": "identity", **extra_headers}
    if parts.hostname == "api.github.com":
        headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        if os.getenv("RT_GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["RT_GITHUB_TOKEN"]
    try:
        watchdog.start()
        target = urlunsplit(("", "", parts.path or "/", parts.query, ""))
        connection.request("GET", target, headers=headers)
        remaining()
        response = connection.getresponse()
        remaining()
        result_headers = {k.lower(): v for k, v in response.getheaders()}
        size = int(result_headers.get("content-length", "0"))
        if size > max_bytes:
            raise AcquisitionError("响应超过本次字节预算；未截断为成功正文", code="byte_budget")
        body = response.read(max_bytes + 1)
        remaining()
        if len(body) > max_bytes:
            raise AcquisitionError("响应超过本次字节预算；未截断为成功正文", code="byte_budget")
        if ("content-length" in result_headers and not getattr(response, 'chunked', False)
                and response.status not in (204, 304) and size != len(body)):
            raise AcquisitionError('HTTP body ended before the declared content length; partial body not accepted',
                                   code='response_incomplete', retry_after=30)
        return response.status, result_headers, body
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if expired.is_set() or time.monotonic() >= deadline:
            raise AcquisitionError('HTTP request exceeded its total wall-clock deadline; partial body not accepted',
                                   code='request_deadline_exceeded', retry_after=30) from exc
        raise AcquisitionError(str(exc), code="network_error") from exc
    finally:
        watchdog.cancel()
        connection.close()


def _retry_delay(value):
    if str(value).isdigit():
        return int(value)
    try:
        timestamp = parsedate_to_datetime(str(value))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return max(0, int(timestamp.timestamp() - time.time()) + 1)
    except (ValueError, TypeError, OverflowError):
        return 0



def _decode_content(body, encoding, max_bytes):
    """Bound decompressed bytes, reject incomplete streams and unsupported encodings."""
    import gzip,zlib
    encoding=encoding.strip().lower()
    try:
        if encoding in ('','identity'):
            decoded=body
        elif encoding in ('gzip','x-gzip'):
            with gzip.GzipFile(fileobj=io.BytesIO(body),mode='rb') as stream:
                decoded=stream.read(max_bytes+1)
        elif encoding=='deflate':
            decoder=zlib.decompressobj()
            decoded=decoder.decompress(body,max_bytes+1)
            if len(decoded)>max_bytes:
                raise AcquisitionError('Decoded HTTP response exceeds byte budget',code='byte_budget')
            if not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:
                raise AcquisitionError('Deflate HTTP response is incomplete or has trailing bytes',code='content_decode_failed')
        else:
            raise AcquisitionError('Unsupported HTTP Content-Encoding: '+encoding,code='unsupported_content_encoding')
        if len(decoded)>max_bytes:
            raise AcquisitionError('Decoded HTTP response exceeds byte budget',code='byte_budget')
        return decoded
    except (OSError,EOFError,zlib.error) as error:
        raise AcquisitionError('HTTP content decoding failed: '+type(error).__name__,code='content_decode_failed') from error


def _preserve_response_body(body):
    digest=hashlib.sha256(body).hexdigest();path=raw_asset(digest)
    if not path.exists():
        try:
            with path.open('xb') as stream:stream.write(body)
        except FileExistsError:pass
    return {'raw_sha256':digest,'raw_path':str(path.resolve()),'byte_count':len(body)}


def response_provenance(response):
    return {key:response[key] for key in ('content_decoding','wire_source') if key in response}


def fetch(url, max_bytes=12_000_000):
    """Bounded GET, conditional cache, explicit errors, checked manual redirects."""
    initial = url
    for _ in range(6):
        provider, interval = _provider(url)
        key = hashlib.sha256(url.encode()).hexdigest()
        cache_dir = data_dir() / "http-cache"
        cache_dir.mkdir(exist_ok=True)
        metadata_path = cache_dir / (key + ".json")
        cached = json.loads(metadata_path.read_text("utf-8")) if metadata_path.exists() else {}
        conditional = {}
        if cached.get("etag"):
            conditional["If-None-Match"] = cached["etag"]
        elif cached.get("last-modified"):
            conditional["If-Modified-Since"] = cached["last-modified"]
        with _provider_lock(provider) as state_path:
            state = json.loads(state_path.read_text("utf-8")) if state_path.exists() else {}
            delay = float(state.get("next_at", 0)) - time.time()
            if delay > 10:
                raise AcquisitionError("上游限流冷却中", code="rate_limited", retry_after=int(delay) + 1,request_started=False)
            if delay > 0:
                time.sleep(delay)
            try:
                activity = _REQUEST_ACTIVITY.get()
                if activity is not None:
                    activity['attempts'] += 1
                status, headers, body = _request_once(url, max_bytes, conditional)
            finally:
                state_path.write_text(json.dumps({"next_at": time.time() + interval}), "utf-8")
            if status in (403, 429, 503):
                wait = max(60, _retry_delay(headers.get("retry-after", "0")))
                if headers.get("x-ratelimit-remaining") == "0":
                    wait = max(wait, int(headers.get("x-ratelimit-reset", 0)) - int(time.time()))
                state_path.write_text(json.dumps({"next_at": time.time() + wait}), "utf-8")
                raise AcquisitionError(f"HTTP {status}；访问受限或上游限流", code="rate_limited", retry_after=wait)
        if status in (301, 302, 303, 307, 308):
            if not headers.get("location"):
                raise AcquisitionError("重定向缺少 Location", code="redirect_error")
            url = urljoin(url, headers["location"])
            continue
        if status == 304:
            path = stored_path(cached.get("raw_path", ""))
            if not path.is_file() or not allowed_raw_path(path):
                raise AcquisitionError("304 缓存正文缺失", code="cache_missing")
            body = path.read_bytes()
            if len(body) > max_bytes:
                raise AcquisitionError("缓存超过预算", code="byte_budget")
            headers = {**cached.get("headers", {}), **headers}
        elif not 200 <= status < 300:
            raise AcquisitionError(f"HTTP {status}: {url}", code="http_" + str(status))
        encoding=headers.get('content-encoding','').strip().lower()
        already_decoded=status==304 and cached.get('content_decoding',{}).get('decoded_body_stored') is True
        if already_decoded:
            wire_source=dict(cached.get('wire_source') or {})
            wire_path=stored_path(wire_source.get('raw_path',''))
            if not wire_path.is_file() or not allowed_raw_path(wire_path):
                raise AcquisitionError('304 wire-source evidence is missing',code='cache_missing')
            wire=wire_path.read_bytes()
            if len(wire)>max_bytes:raise AcquisitionError('Cached wire response exceeds byte budget',code='byte_budget')
            if hashlib.sha256(wire).hexdigest()!=wire_source.get('raw_sha256'):
                raise AcquisitionError('304 wire-source SHA mismatch',code='cache_integrity_failed')
            if cached.get('raw_sha256') and hashlib.sha256(body).hexdigest()!=cached['raw_sha256']:
                raise AcquisitionError('304 decoded-source SHA mismatch',code='cache_integrity_failed')
            decoding=dict(cached['content_decoding'])
        else:
            wire_source=dict(_preserve_response_body(body),content_encoding=encoding or 'identity')
            try:
                body=_decode_content(body,encoding,max_bytes)
            except AcquisitionError as error:
                error.wire_source=wire_source
                error.args=(str(error)+'; wire_sha256='+wire_source['raw_sha256']+'; wire_path='+wire_source['raw_path'],)
                raise
            decoding={'decoded_body_stored':True,'version':'bounded-http-content-decoding-1',
              'content_encoding':encoding or 'identity','wire_byte_count':wire_source['byte_count'],
              'decoded_byte_count':len(body),'decoded_body_is_derived_from_wire':encoding not in ('','identity')}
        preserved=_preserve_response_body(body)
        cached = {"url": url, "etag": headers.get("etag"), "last-modified": headers.get("last-modified"),
                  **preserved,"headers": headers,"checked_at": utcnow(),'wire_source':wire_source,'content_decoding':decoding}
        metadata_path.write_text(json.dumps(cached), "utf-8")
        return {"body": body, "url": url, "original_url": initial, "headers": headers,
                "raw_sha256":preserved['raw_sha256'],"raw_path":preserved['raw_path'],"fetched_at":utcnow(),
                "not_modified":status==304,'wire_source':wire_source,'content_decoding':decoding}
    raise AcquisitionError("重定向次数超过限制", code="redirect_limit")


def _json(url, max_bytes=5_000_000):
    response = fetch(url, max_bytes)
    try:
        return json.loads(response["body"]), response
    except (ValueError, UnicodeDecodeError) as exc:
        raise AcquisitionError("接口未返回可解析 JSON", code="parse_failed") from exc


def _arxiv_id(url):
    parts = urlsplit(url)
    if parts.hostname not in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
        return None
    value = re.sub(r"^/(?:abs|pdf|html)/", "", parts.path).removesuffix(".pdf")
    return value if _ARXIV_ID.fullmatch(value) else None


def _arxiv_entries(raw):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise AcquisitionError("XML 实体声明不受支持", code="unsafe_xml")
    root = ET.fromstring(raw)
    result = []
    for entry in root.findall("a:entry", _NS):
        url = entry.findtext("a:id", "", _NS).replace("http://arxiv.org", "https://arxiv.org")
        identifier = _arxiv_id(url)
        if not identifier:
            continue
        links = [{"url": node.get("href"), "rel": node.get("rel"), "type": node.get("type")}
                 for node in entry.findall("a:link", _NS)]
        authors = [{"name": a.findtext("a:name", "", _NS),
                    "affiliation": a.findtext("ar:affiliation", "", _NS) or None}
                   for a in entry.findall("a:author", _NS)]
        result.append({"url": url, "kind": "paper", "title": " ".join(entry.findtext("a:title", "", _NS).split()),
                       "metadata": {"arxiv_id": identifier, "authors": authors,
                                    "abstract": entry.findtext("a:summary", "", _NS).strip(),
                                    "first_submitted_at": entry.findtext("a:published", "", _NS),
                                    "version_at": entry.findtext("a:updated", "", _NS),
                                    "doi": entry.findtext("ar:doi", "", _NS) or None,
                                    "journal_reference": entry.findtext("ar:journal_ref", "", _NS) or None,
                                    "publication_status": "preprint_unverified", "links": links,
                                    "categories": [c.get("term") for c in entry.findall("a:category", _NS)]}})
    total = int(root.findtext("o:totalResults", str(len(result)), _NS))
    return result, total


def _date(value, end=False):
    date = datetime.strptime(str(value), "%Y-%m-%d")
    return date.strftime("%Y%m%d") + ("2359" if end else "0000")


def _discover_page(scope, cursor=None, limit=5):
    """Fetch one persisted page; caller owns budgets, looping and checkpoints."""
    cursor = cursor or {}
    limit = max(1, min(int(limit), 25))
    provider = scope.get("provider", "arxiv")
    if scope.get("url") and provider != "official":
        if cursor.get("direct_done"):
            return {"candidates": [], "cursor": cursor, "exhausted": True, "coverage": {"mode": "direct_url"}}
        kind = "paper" if _arxiv_id(scope["url"]) else "repository" if urlsplit(scope["url"]).hostname == "github.com" else "official_page"
        return {"candidates": [{"url": scope["url"], "kind": kind, "metadata": {"discovery": "user_submitted"}}],
                "cursor": {"direct_done": True}, "exhausted": True, "coverage": {"mode": "direct_url", "total": 1}}
    if provider == "arxiv":
        query = scope.get("query", "").strip()
        if not query:
            raise AcquisitionError("arXiv 查询不能为空", code="invalid_scope")
        if not re.search(r"\b(?:all|ti|au|abs|cat|id|submittedDate|lastUpdatedDate):", query):
            query = 'all:"' + query.replace('"', '') + '"'
        if scope.get("start_date") or scope.get("end_date"):
            query += " AND submittedDate:[" + _date(scope.get("start_date", "1991-01-01")) + " TO " + _date(scope.get("end_date", datetime.now(timezone.utc).date().isoformat()), True) + "]"
        start = int(cursor.get("start", 0))
        endpoint = "https://export.arxiv.org/api/query?" + urlencode({"search_query": query, "start": start,
                       "max_results": limit, "sortBy": "lastUpdatedDate", "sortOrder": "descending"})
        response = fetch(endpoint, 5_000_000)
        try:
            candidates, total = _arxiv_entries(response["body"])
        except (ET.ParseError, ValueError) as exc:
            raise AcquisitionError("arXiv Atom 解析失败", code="parse_failed") from exc
        return {"candidates": candidates, "cursor": {"start": start + len(candidates)},
                "exhausted": start + len(candidates) >= total or not candidates,
                "coverage": {"provider": provider, "query": query, "total_reported": total,
                             "page_start": start, "page_count": len(candidates), "endpoint": endpoint,
                             "ordering": "lastUpdatedDate descending; changing feed may shift offsets"}}
    if provider == "github":
        query = scope.get("query", "").strip()
        if not query:
            raise AcquisitionError("GitHub 查询不能为空", code="invalid_scope")
        if scope.get("start_date") or scope.get("end_date"):
            query += " created:" + str(scope.get("start_date", "2008-01-01")) + ".." + str(scope.get("end_date", datetime.now(timezone.utc).date().isoformat()))
        endpoint = cursor.get("next_url") or "https://api.github.com/search/repositories?" + urlencode({"q": query, "per_page": limit, "sort": "updated", "order": "desc"})
        if urlsplit(endpoint).hostname != "api.github.com" or urlsplit(endpoint).path != "/search/repositories":
            raise AcquisitionError("GitHub 游标入口不合法", code="invalid_cursor")
        payload, response = _json(endpoint)
        candidates = [{"url": row["html_url"], "kind": "repository", "title": row["full_name"],
                       "metadata": {"repository_id": row["id"], "discovery": "github_search",
                                    "description": row.get("description"), "official_status": "unverified"}}
                      for row in payload.get("items", [])]
        next_match = re.search(r'<([^>]+)>;\s*rel="next"', response["headers"].get("link", ""))
        seen = int(cursor.get("seen", 0)) + len(candidates)
        next_url = next_match.group(1) if next_match and seen < 1000 else None
        incomplete = bool(payload.get("incomplete_results"))
        return {"candidates": candidates, "cursor": {"next_url": next_url, "seen": seen},
                "exhausted": not next_url and not incomplete and int(payload.get("total_count", 0)) <= 1000,
                "coverage": {"provider": provider, "query": query, "endpoint": endpoint,
                             "total_reported": payload.get("total_count"), "incomplete_results": incomplete,
                             "search_cap": 1000, "needs_partition": not next_url and (incomplete or int(payload.get("total_count", 0)) > 1000),
                             "page_count": len(candidates)}}
    if provider == "official":
        if not scope.get("url"):
            raise AcquisitionError("官方源巡检需要明确入口 URL", code="invalid_scope")
        response = fetch(scope["url"], 8_000_000)
        soup = BeautifulSoup(response["body"], "html.parser")
        links = _links(soup, response["url"])
        candidates = [{"url": response["url"], "kind": "official_page", "title": _title(soup),
                       "metadata": {"discovery": "configured_official_entry", "identity_status": "entry_only_unverified"}}]
        for link in links:
            if _arxiv_id(link["url"]):
                candidates.append({"url": link["url"], "kind": "paper", "title": link["text"],
                                   "metadata": {"discovery": "official_page_link", "discovered_on": response["url"]}})
            elif urlsplit(link["url"]).hostname == "github.com" and _repo_name(link["url"]):
                candidates.append({"url": link["url"], "kind": "repository", "title": link["text"],
                                   "metadata": {"discovery": "official_page_link", "discovered_on": response["url"], "official_status": "linked_from_entry_unverified"}})
            elif urlsplit(link["url"]).hostname == urlsplit(response["url"]).hostname and re.search(r"publications?|research|projects?|papers?", link["url"], re.I):
                candidates.append({"url": link["url"], "kind": "official_page", "title": link["text"],
                                   "metadata": {"discovery": "official_research_navigation", "discovered_on": response["url"]}})
        candidates = list({c["url"]: c for c in candidates}.values())
        if scope.get('entry_only'):
            candidates = candidates[:1]
        offset = int(cursor.get("offset", 0))
        batch = candidates[offset:offset + limit]
        return {"candidates": batch, "cursor": {"offset": offset + len(batch)},
                "exhausted": offset + len(batch) >= len(candidates),
                "coverage": {"provider": provider, "entry_url": response["url"], "total_candidates_on_entry": len(candidates),
                             "boundary": "entry availability only" if scope.get('entry_only') else "only this entry and directly linked research pages; not whole institution history"}}
    raise AcquisitionError("尚未接通此提供方", code="unsupported_provider")


def discover(scope, cursor=None, limit=5):
    """Apply the inherited research boundary after advancing the raw page cursor.

    Relevance here is based only on candidate title/abstract (or repository
    description), never the full text of an official entry's navigation/footer.
    A direct URL without metadata remains boundary-undetermined until acquired.
    """
    page = _discover_page(scope, cursor, limit)
    raw_candidates = page["candidates"]
    accepted, excluded, undetermined = [], [], 0
    for candidate in raw_candidates:
        metadata = candidate.get("metadata", {})
        title = candidate.get("title") or ""
        description = metadata.get("abstract") or (metadata.get("description") if candidate.get("kind") == "repository" else "") or ""
        text = title + "\n" + description
        if not text.strip():
            undetermined += 1
        match = _ROBOTICS.search(text)
        if match and not scope.get("include_robotics", False):
            excluded.append({"url": candidate["url"], "title": title, "reason": "robotics_excluded_by_config", "matched_term": match.group(0)})
        else:
            accepted.append(candidate)
    page["candidates"] = accepted
    page["coverage"] = {**page.get("coverage", {}), "include_robotics": bool(scope.get("include_robotics", False)),
                        "upstream_page_count": len(raw_candidates), "accepted_count": len(accepted),
                        "excluded_count": len(excluded), "excluded_candidates": excluded,
                        "boundary_undetermined_count": undetermined,
                        "boundary_basis": "candidate title and abstract/repository description; no webpage footer scan"}
    return page


def _title(soup):
    meta = soup.select_one('meta[property="og:title"]')
    if meta and meta.get('content', '').strip():
        return meta['content'].strip()
    article = soup.find('article') or soup.find('main')
    title = (article.find('h1') if article else None) or soup.title or soup.find('h1')
    return title.get_text(" ", strip=True) if title else "未命名研究资料"


def _links(soup, base):
    links = []
    seen = set()
    for node in soup.find_all("a", href=True):
        url = urljoin(base, node["href"])
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username or parts.password:
            continue
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
        if url not in seen:
            seen.add(url)
            parent = node.find_parent(['p','li','figcaption']) or node.parent
            context = parent.get_text(' ', strip=True) if parent else node.get_text(' ', strip=True)
            links.append({"url": url, "text": node.get_text(" ", strip=True), "context": context[:2000],
                          "locator": {"href": node["href"], "element_id": parent.get('id') if parent else None}})
    return links


def _table_rows(table):
    """Expand HTML spans so a BLEU value cannot shift under a FLOPs header."""
    grid = {}
    row_count = 0
    for r, row in enumerate(table.find_all("tr")):
        row_count = r + 1
        column = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            while (r, column) in grid:
                column += 1
            colspan = min(100, max(1, int(cell.get("colspan", 1))))
            rowspan = min(100, max(1, int(cell.get("rowspan", 1))))
            value = cell.get_text(" ", strip=True)
            for y in range(rowspan):
                for x in range(colspan):
                    grid[r + y, column + x] = value
            column += colspan
    width = max((c + 1 for r, c in grid), default=0)
    return [[grid.get((r, c), "") for c in range(width)] for r in range(row_count)]


def parse_html(raw, url, *, paper=False):
    from bs4 import Comment, NavigableString
    import unicodedata
    represented_text_nodes=set()
    def mark_represented(node):
        for value in node.descendants:
            if isinstance(value,NavigableString) and not isinstance(value,Comment):
                represented_text_nodes.add(id(value))
    soup = BeautifulSoup(raw, "html.parser")
    title = _title(soup)
    if re.search(r"access denied|just a moment|captcha|验证|forbidden", title, re.I):
        raise AcquisitionError("页面为访问限制/验证页", code="access_restricted")
    links = _links(soup, url)
    article = soup.find("article") or soup.find("main")
    if paper and not (soup.select_one("article.ltx_document") or soup.select_one(".ltx_section")):
        raise AcquisitionError("没有检测到 arXiv HTML 论文正文", code="html_not_fulltext")
    target = article or soup.body or soup
    if paper:
        # Global arXiv support/navigation links are not paper-to-code evidence.
        links = _links(target, url)
    for node in target.select("script,style,nav,footer,header,aside,form,[hidden],[aria-hidden='true']"):
        node.decompose()
    sections = []
    heading_stack = {}
    heading = "正文"
    locator = {"type": "html", "source_url": url, "section": heading}
    blocks = []
    for node in target.find_all(["h1", "h2", "h3", "h4", "p", "li", "table", "pre", "figcaption"]):
        # Nested p/li/table cells are included exactly once by the outer block.
        if node.find_parent(["p", "li", "table", "pre", "figcaption"]) is not None:
            continue
        value = node.get_text(" ", strip=True)
        if not value:
            continue
        if node.name.startswith("h"):
            mark_represented(node)
            if blocks:
                sections.append({"heading": heading, "text": "\n\n".join(blocks), "locator": locator})
            heading = value
            level = int(node.name[1])
            heading_stack = {k: v for k, v in heading_stack.items() if k < level}
            heading_stack[level] = value
            identifier = node.get("id") or (node.parent.get("id") if node.parent else None)
            locator = {"type": "html", "source_url": url, "section": heading, "element_id": identifier,
                       "heading_path": list(heading_stack.values())}
            blocks = []
        elif node.name == "table":
            if blocks:
                sections.append({"heading": heading, "text": "\n\n".join(blocks), "locator": locator})
                blocks = []
            # Preserve row/column boundaries and a table-specific locator rather
            # than flattening a numeric result into an unrelated paragraph.
            caption = node.find("caption")
            if not caption:
                figure = node.find_parent("figure")
                caption = figure.find("figcaption") if figure else None
            table_label = caption.get_text(" ", strip=True) if caption else node.get("id") or "表格"
            if caption is not None:mark_represented(caption)
            for cell in node.find_all(['th','td']):mark_represented(cell)
            table_locator = {**locator, "table_id": node.get("id") or (node.parent.get("id") if node.parent else None),
                             "table_label": table_label}
            rows = _table_rows(node)
            table_locator["rows"] = rows
            table_locator["table_kind"] = "data" if caption or "ltx_tabular" in node.get("class", []) else "layout_or_equation"
            sections.append({"heading": heading + " · " + table_label, "text": table_label + "\n" + "\n".join(" | ".join(row) for row in rows),
                             "locator": table_locator})
        else:
            mark_represented(node)
            blocks.append(value)
    if blocks:
        sections.append({"heading": heading, "text": "\n\n".join(blocks), "locator": locator})
    if not sections:
        text = target.get_text("\n", strip=True)
        if text:
            sections = [{"heading": "正文", "text": text, "locator": {"type": "html", "source_url": url}}]
            mark_represented(target)
    # arXiv/LaTeXML emits code and prompts as div.ltx_listing, not pre.
    # Append these blocks to preserve all pre-existing section indices/locators.
    listing_count = 0
    unreadable_listings = []
    for index, node in enumerate(target.select('.ltx_listing')):
        if node.find_parent(class_='ltx_listing') or node.find_parent(['p','li','table','pre','figcaption']):
            continue
        lines = node.select('.ltx_listingline')
        value = "\n".join(line.get_text('', strip=False).rstrip('\r\n') for line in lines)
        if not lines:
            clone = BeautifulSoup(str(node), 'html.parser')
            for control in clone.select('.ltx_listing_data'):control.decompose()
            value = clone.get_text('\n',strip=True)
        identifier = node.get('id') or 'unidentified-listing-'+str(index)
        if not value.strip():
            unreadable_listings.append(identifier)
            continue
        parent_section = node.find_parent('section')
        label = parent_section.find(['h1','h2','h3','h4']) if parent_section else None
        listing_heading = (label.get_text(' ',strip=True) if label else 'Code / prompt')+' · Listing '+identifier
        sections.append({'heading':listing_heading,'text':value,'locator':{
            'type':'html_code_listing','source_url':url,'element_id':identifier,
            'section':listing_heading,'source_listing_index':index,'line_count':len(lines),
            'extraction':'DOM text only; code and prompts are not executed'}})
        if lines:
            for line in lines:mark_represented(line)
        else:mark_represented(node)
        listing_count += 1
    # Recover every remaining readable DOM text node, irrespective of the CSS
    # class used to render it. Existing sections remain an unchanged prefix.
    meaningful=[];control_characters_removed=0
    control_tags={'script','style','nav','footer','header','aside','form','button','input','select','option','textarea','noscript','template'}
    for value in target.descendants:
        if not isinstance(value,NavigableString) or isinstance(value,Comment):continue
        parents=list(value.parents)
        excluded=False
        for parent in parents:
            attrs=parent.attrs or {};classes=set(attrs.get('class') or [])
            style=str(attrs.get('style','')).replace(' ','').lower()
            if (parent.name in control_tags or 'hidden' in attrs or str(attrs.get('aria-hidden','')).lower()=='true'
                or str(attrs.get('role','')).lower() in ('navigation','button','menu','menubar','toolbar')
                or classes & {'ltx_listing_data','ltx_control','ltx_controls'}
                or 'display:none' in style or 'visibility:hidden' in style):
                excluded=True;break
            if parent is target:break
        if excluded:continue
        literal=str(value)
        cleaned=''.join(char for char in literal if unicodedata.category(char)!='Cc' or char in '\n\r\t')
        control_characters_removed+=len(literal)-len(cleaned)
        cleaned=cleaned.strip()
        if cleaned:meaningful.append((value,cleaned))
    missing=[(index,value,text) for index,(value,text) in enumerate(meaningful) if id(value) not in represented_text_nodes]
    grouped={}
    for index,value,text in missing:
        parents=[parent for parent in value.parents if getattr(parent,'attrs',None) is not None]
        container=next((parent for parent in parents if 'ltx_minipage' in (parent.get('class') or []) and parent.get('id')),None)
        if container is None:container=next((parent for parent in parents if 'ltx_para' in (parent.get('class') or []) and parent.get('id')),None)
        if container is None:container=next((parent for parent in parents if parent.get('id')),target)
        group=grouped.setdefault(id(container),{'container':container,'values':[]})
        group['values'].append((index,value,text))
    for group in grouped.values():
        container=group['container'];values=group['values'];identifier=container.get('id') or 'unidentified-dom-container-'+str(values[0][0])
        parent_section=container if container.name=='section' else container.find_parent('section')
        title_node=parent_section.find(['h1','h2','h3','h4','h5','h6']) if parent_section else None
        context=title_node.get_text(' ',strip=True) if title_node else title or '正文'
        recovered_heading=context+' · Recovered text '+identifier
        sections.append({'heading':recovered_heading,'text':' '.join(value[2] for value in values),'locator':{
            'type':'html_recovered_text','source_url':url,'element_id':container.get('id'),'section':recovered_heading,
            'container_tag':container.name,'container_classes':list(container.get('class') or []),
            'source_text_node_indices':[value[0] for value in values],
            'extraction':'Previously unrepresented readable DOM text only; existing blocks excluded; code and prompts are not executed'}})
        represented_text_nodes.update(id(value[1]) for value in values)
    residual_after=sum(id(value) not in represented_text_nodes for value,_ in meaningful)
    dom_text_coverage={'meaningful_text_nodes':len(meaningful),'unrepresented_before_recovery':len(missing),
        'recovered_text_nodes':len(missing),'recovered_sections':len(grouped),'unrepresented_after_recovery':residual_after,
        'control_characters_removed_from_recovery':sum(len(str(value))-len(''.join(char for char in str(value) if unicodedata.category(char)!='Cc' or char in '\n\r\t')) for _,value,_ in missing),
        'all_readable_DOM_text_represented':residual_after==0,'images_visually_verified':False}
    full_text = "\n".join(section["text"] for section in sections)
    if len(full_text) < 150:
        raise AcquisitionError("正文过短或入口仅有导航", code="body_unavailable")
    return {"title": title, "sections": sections, "links": links,
            "coverage": {"format": "html", "sections_parsed": len(sections), "characters": len(full_text), "code_listings_parsed": listing_count,
                         "unreadable_code_listings": unreadable_listings,"dom_text_coverage":dom_text_coverage,
                         "nontext_image_elements":len(target.find_all('img')),
                         "nontext_media_boundary":"DOM text recovery does not read images or visually validate tables/figures",
                         "truncated": False, "figures_visually_verified": False, "tables_visually_verified": False,
                         "supplementary_material_status": "not_verified"}}


def parse_pdf(raw, url):
    from pypdf import PdfReader
    if not raw.lstrip().startswith(b"%PDF"):
        raise AcquisitionError("响应不是 PDF", code="pdf_invalid")
    try:
        reader = PdfReader(io.BytesIO(raw), strict=False)
        if reader.is_encrypted:
            raise AcquisitionError("PDF 加密，未尝试绕过", code="pdf_encrypted")
        sections, empty = [], []
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if len(text.strip()) < 30:
                empty.append(number)
            sections.append({"heading": f"第 {number} 页", "text": text,
                             "locator": {"type": "pdf", "source_url": url, "page": number}})
    except AcquisitionError:
        raise
    except Exception as exc:
        raise AcquisitionError("PDF 文本解析失败: " + str(exc), code="pdf_parse_failed") from exc
    return {"sections": sections, "links": [], "coverage": {"format": "pdf", "pages_total": len(sections),
            "pages_parsed": len(sections) - len(empty), "empty_or_unreadable_pages": empty, "truncated": False,
            "figures_visually_verified": False, "tables_visually_verified": False,
            "supplementary_material_status": "not_verified"}}


def _base(candidate, response, *, kind, key, version, parsed, metadata=None, gaps=None):
    coverage = parsed["coverage"]
    partial = bool(coverage.get("empty_or_unreadable_pages"))
    return {"artifact_key": key, "kind": kind, "title": candidate.get("title") or parsed.get("title") or key,
            "source_url": candidate["url"], "version": version, "metadata": metadata or candidate.get("metadata", {}),
            "content_status": "parse_incomplete" if partial else "fulltext_acquired" if kind == "paper" else "document_acquired",
            "sections": parsed["sections"], "links": parsed.get("links", []), "assets": [],
            "raw_sha256": response["raw_sha256"], "raw_path": response["raw_path"],
            "fetched_at": response["fetched_at"], "gaps": gaps or [], "coverage": coverage,
            "extractor_version": EXTRACTOR_VERSION}


def _selected_official_arxiv_version(identifier, metadata):
    """An exact, locally rehashed Raw version needs no moving-latest API call."""
    if (not re.search(r'v[1-9]\d*$', identifier or '') or metadata.get('arxiv_id') != identifier
            or metadata.get('metadata_source') != 'arxiv_official_oai_pmh'
            or metadata.get('oai_metadata_prefix') != 'arXivRaw'):
        return False
    label=re.search(r'v[1-9]\d*$',identifier)[0]
    history=metadata.get('version_history') or []
    if not any(isinstance(v,dict) and v.get('version')==label and v.get('date') for v in history):
        return False
    path=stored_path(metadata.get('raw_path') or '')
    digest=metadata.get('raw_sha256') or ''
    ledger_ids=[]
    if not metadata.get('raw_path') or not digest:
        # Early Raw metadata versions omitted transport fields. Resolve the
        # exact original observation without rewriting that metadata version.
        source_url=metadata.get('source_url');response_date=metadata.get('oai_response_date')
        parts=urlsplit(source_url or '')
        if parts.scheme!='https' or parts.hostname not in ('oaipmh.arxiv.org','export.arxiv.org','arxiv.org') or not response_date:
            return False
        try:
            from . import store
            rows=store.rows('''SELECT raw_sha256,raw_path,array_agg(id) page_ids FROM harvest_pages
                WHERE source_url=%s AND response_date=%s::timestamptz
                GROUP BY raw_sha256,raw_path LIMIT 2''',(source_url,response_date))
        except Exception:
            return False
        if len(rows)!=1:return False
        path=stored_path(rows[0]['raw_path']);digest=rows[0]['raw_sha256'];ledger_ids=rows[0]['page_ids']
    if not re.fullmatch('[a-f0-9]{64}',digest) or not allowed_raw_path(path) or not path.is_file():
        return False
    if path.stat().st_size>64_000_000:return False
    hasher=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1_048_576),b''):hasher.update(block)
    if hasher.hexdigest()!=digest:return False
    # Re-read the exact original record, not just its metadata flags. The Raw
    # file can contain many unrelated IDs; only a matching record is evidence.
    try:
        from defusedxml.ElementTree import iterparse
        from . import oai
        source={'endpoint':metadata.get('source_url'),'raw_sha256':digest,
                'raw_path':str(path),'fetched_at':metadata.get('last_synced_at')}
        ordinal=0
        with path.open('rb') as raw_file:
            for event,node in iterparse(raw_file,events=('end',),forbid_dtd=True,forbid_entities=True,forbid_external=True):
                if node.tag!='{http://www.openarchives.org/OAI/2.0/}record':continue
                ordinal+=1
                item=oai._record(node,ordinal-1,{'metadata_prefix':'arXivRaw'},source)
                actual=item.get('metadata',{})
                if actual.get('arxiv_id')==identifier:
                    if (actual.get('version_history')==history
                            and actual.get('title')==metadata.get('title')
                            and actual.get('abstract')==metadata.get('abstract')):
                        return {'raw_path':str(path),'raw_sha256':digest,'harvest_page_ids':ledger_ids,
                            'record_ordinal':ordinal,'arxiv_id':identifier,
                            'verification':'rehash_and_exact_original_raw_record_history_title_abstract',
                            'old_metadata_unchanged':True}
                    return False
                node.clear()
    except Exception:
        return False
    return False


def _acquire_arxiv(candidate):
    identifier = _arxiv_id(candidate["url"])
    metadata = dict(candidate.get("metadata", {}))
    metadata_gaps = []
    # Resolve version with canonical metadata before fetching either format.
    try:
        pinned_proof=_selected_official_arxiv_version(identifier,metadata)
        if pinned_proof:
            metadata['metadata_version_status']='selected_official_raw_history_verified'
            metadata['selected_version_evidence']=pinned_proof
        else:
            feed = fetch("https://export.arxiv.org/api/query?" + urlencode({"id_list": identifier}), 2_000_000)
            rows, _ = _arxiv_entries(feed["body"])
            matching = next((r for r in rows if re.sub(r"v\d+$", "", r["metadata"]["arxiv_id"]) == re.sub(r"v\d+$", "", identifier)), None)
            if matching:
                returned_id = matching["metadata"]["arxiv_id"]
                if re.search(r"v\d+$", identifier) and returned_id != identifier:
                    # Some metadata responses resolve an old id to the current work.
                    # The latest version's date/abstract/title must not describe v1.
                    metadata = {k: v for k, v in metadata.items() if k not in (
                        "version_at", "abstract", "authors", "doi", "journal_reference", "links", "categories")}
                    metadata["metadata_version_status"] = "version_mismatch"
                    metadata["metadata_returned_arxiv_id"] = returned_id
                    candidate = {k: v for k, v in candidate.items() if k != "title"}
                    metadata_gaps.append(f"元数据返回 {returned_id} 与指定版本 {identifier} 不同；未沿用新版日期、摘要或作者信息")
                else:
                    metadata.update(matching["metadata"])
                    metadata["metadata_version_status"] = "matched"
                    candidate = {**candidate, "title": matching["title"]}
                if not re.search(r"v\d+$", identifier):
                    identifier = matching["metadata"]["arxiv_id"]
    except Exception as exc:
        # A shared source wait is not a missing paper or a completed network attempt.
        if getattr(exc, 'code', None) == 'provider_busy' or getattr(exc, 'request_started', None) is False:
            raise
        metadata_gaps.append("元数据核对失败: " + str(exc))
    if not re.search(r"v\d+$", identifier):
        # Never turn an unknown moving 'latest' into a stable numbered version.
        raise AcquisitionError("无法确认 arXiv 版本；需明确 vN 或稍后重试元数据接口", code="version_unresolved")
    version = re.search(r"v\d+$", identifier)[0]
    canonical = re.sub(r"v\d+$", "", identifier)
    metadata["arxiv_id"] = identifier
    metadata["publication_status"] = "preprint_unverified"
    failures = []
    for format_name, url in (("html", "https://arxiv.org/html/" + identifier), ("pdf", "https://arxiv.org/pdf/" + identifier)):
        try:
            response = fetch(url, 24_000_000 if format_name == "pdf" else 12_000_000)
            resolved_id = _arxiv_id(response["url"])
            if resolved_id != identifier:
                raise AcquisitionError("重定向后的全文版本不匹配", code="version_mismatch")
            parsed = parse_html(response["body"], response["url"], paper=True) if format_name == "html" else parse_pdf(response["body"], response["url"])
            if not any(s["text"].strip() for s in parsed["sections"]):
                raise AcquisitionError("全文无可读文本", code="parse_failed")
            gaps = metadata_gaps + ["关键图表尚未视觉核对；全文取得不等于深度分析完成", "附录与补充材料完整性尚未人工核验"]
            if parsed["coverage"].get("empty_or_unreadable_pages"):
                gaps.append("部分页面没有可读文本；仅可使用成功解析页面")
            document = _base(candidate, response, kind="paper", key="arxiv:" + canonical,
                             version=version, parsed=parsed, metadata=metadata, gaps=gaps)
            document["metadata"]["acquisition_attempts"] = failures
            document["assets"] = [{"url": url, "kind": format_name, "version": version}]
            # PDF text URLs are clues only; actual relationship remains unverified.
            if format_name == "pdf":
                for section in document["sections"]:
                    for link in re.findall(r"https?://(?:github\.com|huggingface\.co|modelscope\.cn)/[^\s<>]+", section["text"]):
                        document["links"].append({"url": link.rstrip(".,);]"), "text": "正文链接", "locator": section["locator"]})
            return document
        except Exception as exc:
            if getattr(exc, 'code', None) == 'provider_busy' or getattr(exc, 'request_started', None) is False:
                raise
            failures.append({"url": url, "error": str(exc), "code": getattr(exc, "code", "parse_failed")})
    # Retain truthful metadata-only record, never upgrade the abstract to fulltext.
    return {"artifact_key": "arxiv:" + canonical, "kind": "paper", "title": candidate.get("title") or identifier,
            "source_url": candidate["url"], "version": version, "metadata": {**metadata, "acquisition_attempts": failures},
            "content_status": "metadata_only", "sections": [], "links": metadata.get("links", []), "assets": [],
            "raw_sha256": "", "gaps": metadata_gaps + ["HTML 与 PDF 全文获取失败，摘要不作为全文证据"],
            "coverage": {"format": None, "sections_parsed": 0, "truncated": False}, "extractor_version": EXTRACTOR_VERSION}


def _repo_name(url):
    parts = urlsplit(url)
    if parts.hostname not in ("github.com", "www.github.com"):
        return None
    match = re.fullmatch(r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:/.*)?", parts.path)
    if not match or match[1].split("/")[0] in ("orgs", "topics", "search", "collections", "marketplace", "settings"):
        return None
    return match[1].removesuffix(".git")


def _acquire_github(candidate):
    full_name = _repo_name(candidate["url"])
    if not full_name:
        raise AcquisitionError("需要明确 GitHub 仓库链接", code="invalid_repository")
    repository, response = _json("https://api.github.com/repos/" + full_name)
    full_name = repository["full_name"]
    endpoint = "https://api.github.com/repos/" + full_name
    commit, _ = _json(endpoint + "/commits/" + quote(repository["default_branch"], safe=""))
    sha = commit["sha"]
    tree, _ = _json(endpoint + "/git/trees/" + sha + "?recursive=1", 8_000_000)
    blobs = [item for item in tree.get("tree", []) if item.get("type") == "blob"]
    docs = [item for item in blobs if "/" not in item["path"] and re.match(r"(?:readme|citation|requirements|pyproject|environment|setup|license)", item["path"], re.I)]
    code = [item for item in blobs if item["path"].endswith((".py", ".ts", ".js", ".cpp", ".rs")) and not re.search(r"(?:^|/)(?:test|tests|vendor|third_party|node_modules)/", item["path"])]
    # Prefer explicit method/entry/benchmark names. This is a bounded inspection,
    # not a claim that the whole repository or core algorithm has been audited.
    code.sort(key=lambda item: (not bool(re.search(r"model|train|infer|eval|main|attention|agent", item["path"], re.I)), len(item["path"])))
    selected = docs[:5] + code[:3]
    sections, gaps, assets = [], [], []
    for item in selected:
        path = item["path"]
        if item.get("size", 0) > 180_000:
            gaps.append("文件超过本次读取预算: " + path)
            continue
        try:
            payload, fetched = _json(endpoint + "/contents/" + quote(path, safe="/") + "?ref=" + sha, 400_000)
            if payload.get("encoding") != "base64" or not payload.get("content"):
                raise AcquisitionError("文件内容不可直接读取", code="file_unavailable")
            raw = base64.b64decode(payload["content"], validate=False)
            text = raw.decode("utf-8")
            locator = {"type": "code", "repository": full_name, "commit_sha": sha, "path": path,
                       "line_start": 1, "line_end": len(text.splitlines()),
                       "source_url": f"https://github.com/{full_name}/blob/{sha}/{quote(path, safe='/')}"}
            sections.append({"heading": path, "text": text, "locator": locator})
            assets.append({"url": locator["source_url"], "path": path, "commit_sha": sha,
                           "raw_sha256": hashlib.sha256(raw).hexdigest(), "raw_path": fetched["raw_path"]})
        except Exception as exc:
            gaps.append(path + ": " + str(exc))
    releases, release_error = [], None
    try:
        rows, _ = _json(endpoint + "/releases?per_page=5")
        releases = [{"tag": row["tag_name"], "published_at": row["published_at"], "url": row["html_url"]} for row in rows]
    except Exception as exc:
        release_error = str(exc)
        gaps.append("release 获取失败: " + release_error)
    links = []
    for section in sections:
        if re.search(r"readme|citation", section["heading"], re.I):
            for url in re.findall(r"https?://[^\s<>\]\)\"']+", section["text"]):
                links.append({"url": url.rstrip(".,;"), "text": section["heading"] + " 链接", "locator": section["locator"]})
    metadata = {**candidate.get("metadata", {}), "repository_id": repository["id"], "owner_name": full_name,
                "description": repository.get("description"), "created_at": repository.get("created_at"),
                "updated_at": repository.get("updated_at"), "pushed_at": repository.get("pushed_at"),
                "archived": repository.get("archived"), "fork": repository.get("fork"),
                "language": repository.get("language"), "license": repository.get("license"),
                "homepage": repository.get("homepage"), "default_branch": repository.get("default_branch"),
                "commit_sha": sha, "releases": releases, "official_status": "unverified",
                "repository_type": "fork" if repository.get("fork") else "implementation_unverified",
                "reproduction_status": "not_run"}
    gaps += ["仅按预算读取根文档和最多3个实现文件，未运行科研代码，未完成独立复现", "论文与仓库链接不直接证明官方实现或企业原创归属"]
    return {"artifact_key": "github:" + str(repository["id"]), "kind": "repository", "title": full_name,
            "source_url": repository["html_url"], "version": sha, "metadata": metadata,
            "content_status": "repository_partial" if sections else "metadata_only", "sections": sections,
            "links": links, "assets": assets, "raw_sha256": response["raw_sha256"], "raw_path": response["raw_path"],
            "fetched_at": response["fetched_at"], "gaps": gaps,
            "coverage": {"files_in_tree": len(blobs), "tree_truncated": bool(tree.get("truncated")),
                         "files_selected": len(selected), "files_read": len(sections), "entire_repository_read": False,
                         "executed": False, "commit_sha": sha}, "extractor_version": EXTRACTOR_VERSION}


def acquire(candidate):
    url = candidate.get("url", "")
    if _arxiv_id(url):
        return _acquire_arxiv(candidate)
    if _repo_name(url):
        return _acquire_github(candidate)
    response = fetch(url, 12_000_000)
    is_pdf = response["body"].lstrip().startswith(b"%PDF")
    parsed = parse_pdf(response["body"], response["url"]) if is_pdf else parse_html(response["body"], response["url"])
    version = "sha256:" + response["raw_sha256"]
    document = _base(candidate, response, kind="official_page", key="url:" + hashlib.sha256(url.encode()).hexdigest(),
                     version=version, parsed=parsed,
                     gaps=["网页正文解析未覆盖需要 JavaScript 的动态内容", "机构身份与正式发表状态须另行核验"])
    document["metadata"] = {**document["metadata"], "final_url": response["url"], "license": "not_verified"}
    return document
