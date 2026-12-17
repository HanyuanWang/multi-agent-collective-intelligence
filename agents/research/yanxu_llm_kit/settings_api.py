"""Local-only settings routes; secrets are accepted for encrypted storage only."""
import json
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request

from .settings import public_config


def settings_router(settings, prefix="/api/model-settings"):
    router = APIRouter(prefix=prefix)

    def local_request(request):
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "模型设置仅供本机访问")
        host = urlsplit("//" + request.headers.get("host", "")).hostname
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise HTTPException(403, "Local hostname required")
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "请求来源不匹配")

    @router.get("")
    def read(request: Request):
        local_request(request)
        return public_config(settings.load())

    @router.put("")
    async def save(request: Request):
        local_request(request)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "请使用JSON配置")
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 32768:
                raise HTTPException(413, "配置过大")
        try:
            values = json.loads(raw)
            if not isinstance(values, dict):
                raise ValueError("Invalid settings")
            return settings.save(values)
        except (ValueError, TypeError):
            raise HTTPException(422, "模型配置无效，请检查地址、协议及参数") from None

    return router
