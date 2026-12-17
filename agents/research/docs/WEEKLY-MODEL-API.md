# Weekly scholar model API

The existing research service exposes `POST /api/weekly-scholars/jobs` with `{"target_count": 1..20}` (default 20, acceptance test 5), `GET /api/weekly-scholars/current`, `GET /api/weekly-scholars/jobs/{job_id}`, and `POST /api/weekly-scholars/jobs/{job_id}/pause|resume`. The API is currently bound to localhost; publishing this repository does not host the service. The current local pilot-gap override permits a source-only batch of 1–20 while acceptance is incomplete; it does not make the batch formally accepted.

To use a separate OpenAI-compatible Chat Completions provider, set the server-side weekly runtime settings (`RT_WEEKLY_RUNTIME/settings.json`) to include:

```json
{
  "model_calls_enabled": true,
  "model_provider": "openai_compatible",
  "model": "your-model-id",
  "external_search_enabled": true,
  "reservation_tokens": 8000,
  "timeout_seconds": 120
}
```

Set `RT_WEEKLY_MODEL_API_URL` to the provider's HTTPS `/v1/chat/completions` endpoint and `RT_WEEKLY_MODEL_API_KEY` in the service environment. Also set `RT_SEARCH_API_URL` and `RT_SEARCH_API_KEY` for the [search adapter](EXTERNAL-SEARCH-API.md). Do not commit keys or paste them into the web form. The model API must support strict `json_schema` response format and return `usage.prompt_tokens` and `usage.completion_tokens`. A response without usage is recorded as unknown and pauses the batch; it is never counted as zero. The search adapter supplies retrieval receipts, and each claimed founder relation still passes the existing source and identity review before company insertion.

The current local installation remains on `codex_chatgpt`. No remote model or search provider has been configured or charged by this change. A third-party deployment needs the existing research database, persistent worker and runtime, external search API, compatible model API, and accessible original evidence sources. Supplying only a model API cannot automatically fill every author field or guarantee six scored dimensions. The five-person acceptance gate still controls formally accepted batches; the local pilot-gap override labels incomplete runs separately.
