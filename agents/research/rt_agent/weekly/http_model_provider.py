"""Bounded OpenAI-compatible chat API adapter for self-hosted weekly jobs."""
import json, os, time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def provider_ready(config, env=None):
    env = os.environ if env is None else env
    url = env.get('RT_WEEKLY_MODEL_API_URL', '')
    key = env.get('RT_WEEKLY_MODEL_API_KEY', '')
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        return {'ready': False, 'reason': 'RT_WEEKLY_MODEL_API_URL must be an HTTPS chat-completions endpoint'}
    if not key:
        return {'ready': False, 'reason': 'RT_WEEKLY_MODEL_API_KEY is not configured'}
    if not config.get('external_search_enabled'):
        return {'ready': False, 'reason': 'HTTP model requires a configured external search API for startup evidence'}
    search_url = urlsplit(env.get('RT_SEARCH_API_URL', ''))
    if search_url.scheme != 'https' or not search_url.hostname or not env.get('RT_SEARCH_API_KEY'):
        return {'ready': False, 'reason': 'RT_SEARCH_API_URL and RT_SEARCH_API_KEY are required'}
    return {'ready': True}


def execute_http(prompt, schema, run_dir, config, should_pause=lambda: False, env=None, opener=urlopen):
    env = os.environ if env is None else env
    ready = provider_ready(config, env)
    if not ready['ready']:
        raise RuntimeError(ready['reason'])
    if should_pause():
        return {'status': 'paused_before_call', 'reason': 'pause_requested', 'usage': {'input_tokens': 0, 'output_tokens': 0, 'usage_source': 'not_started'}}
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=False)
    body = {'model': config['model'], 'messages': [{'role': 'user', 'content': prompt}],
            'response_format': {'type': 'json_schema', 'json_schema': {'name': 'weekly_result', 'strict': True, 'schema': schema}}}
    request = Request(env['RT_WEEKLY_MODEL_API_URL'], data=json.dumps(body).encode('utf-8'),
                      headers={'Authorization': 'Bearer ' + env['RT_WEEKLY_MODEL_API_KEY'], 'Content-Type': 'application/json'}, method='POST')
    start = time.monotonic()
    try:
        with opener(request, timeout=min(int(config.get('timeout_seconds', 120)), 180)) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('Model API response exceeds size limit')
        payload = json.loads(raw)
        content = payload['choices'][0]['message']['content']
        result = json.loads(content)
        usage = payload.get('usage') or {}
        inp, out = usage.get('prompt_tokens'), usage.get('completion_tokens')
        if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in (inp, out)):
            raise ValueError('Model API did not return verifiable token usage')
        record = {'status': 'succeeded', 'result': result,
                  'usage': {'input_tokens': inp, 'output_tokens': out, 'usage_source': 'provider_api'},
                  'elapsed_seconds': round(time.monotonic()-start, 2), 'log_path': None,
                  'provider_response_id': payload.get('id')}
    except Exception as exc:
        record = {'status': 'failed', 'reason': type(exc).__name__ + ': ' + str(exc),
                  'result': None, 'usage': {}, 'elapsed_seconds': round(time.monotonic()-start, 2), 'log_path': None}
    (run_dir/'completion.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    return record
