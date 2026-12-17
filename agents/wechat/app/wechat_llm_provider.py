"""Configurable OpenAI-compatible transport with strict caller-owned schemas."""
import json
import os
import math
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    base_url: str
    api_key: str = field(repr=False)
    model: str = ""
    protocol: str = "openai-chat"
    timeout: float = 120
    max_retries: int = 2
    temperature: float = 0
    max_output_tokens: int = 6000

    @classmethod
    def from_environment(cls):
        return cls(
            provider=os.getenv("LLM_PROVIDER", "openai-compatible"),
            base_url=os.getenv("LLM_BASE_URL") or os.getenv("WI_MODEL_BASE_URL", ""),
            api_key=os.getenv("LLM_API_KEY") or os.getenv("WI_MODEL_API_KEY", ""),
            model=os.getenv("LLM_MODEL") or os.getenv("WI_MODEL_NAME", ""),
            protocol=os.getenv("LLM_API_PROTOCOL", "openai-chat"),
            timeout=float(os.getenv("LLM_TIMEOUT", "120")),
            max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
            temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
            max_output_tokens=int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "6000")),
        )

    def validate(self):
        for value in (self.provider, self.base_url, self.api_key, self.model, self.protocol):
            if not isinstance(value, str):
                raise ValueError("INVALID_LLM_TEXT_SETTING")
        if type(self.max_retries) is not int or type(self.max_output_tokens) is not int:
            raise ValueError("INVALID_LLM_INTEGER_SETTING")
        for value in (self.timeout, self.temperature):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("INVALID_LLM_NUMERIC_SETTING")
        if not 0 <= self.temperature <= 2:
            raise ValueError("INVALID_LLM_TEMPERATURE")
        if self.protocol == "codex-exec":
            if not self.model or self.timeout <= 0 or self.max_output_tokens <= 0 or not 0 <= self.max_retries <= 10:
                raise ValueError("INVALID_CODEX_CONFIGURATION")
            return
        url = urlsplit(self.base_url)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("INVALID_LLM_BASE_URL")
        if not self.api_key or not self.model:
            raise ValueError("LLM_CONFIGURATION_INCOMPLETE")
        if self.protocol not in {"openai-chat", "openai-chat-json", "openai-responses"}:
            raise ValueError("UNSUPPORTED_LLM_PROTOCOL")
        if self.timeout <= 0 or self.max_output_tokens <= 0 or not 0 <= self.max_retries <= 10:
            raise ValueError("INVALID_LLM_LIMITS")


class ProviderError(RuntimeError):
    def __init__(self, code, *, retryable=False, usage=None):
        super().__init__(code)
        self.retryable = retryable
        self.usage = usage


class OpenAICompatibleProvider:
    def __init__(self, config):
        config.validate()
        self.config = config

    def get_model_info(self):
        return {"provider": self.config.provider, "model": self.config.model,
                "protocol": self.config.protocol}

    def generate_structured(self, messages, schema):
        """Perform one billed attempt; the durable worker owns retry and budgeting."""
        Draft202012Validator.check_schema(schema)
        instructions = {"role": "system", "content":
                        "Return only a JSON object satisfying this schema: " + json.dumps(schema, ensure_ascii=False)}
        request = {"model": self.config.model, "messages": [instructions, *messages],
                   "temperature": self.config.temperature,
                   "max_tokens": self.config.max_output_tokens}
        if self.config.protocol == "openai-chat-json":
            request["response_format"] = {"type": "json_object"}
        endpoint = "/chat/completions"
        if self.config.protocol == "openai-responses":
            endpoint = "/responses"
            request = {"model": self.config.model, "input": [instructions, *messages],
                       "max_output_tokens": self.config.max_output_tokens}
        try:
            response = httpx.post(
                self.config.base_url.rstrip("/") + endpoint,
                headers={"Authorization": "Bearer " + self.config.api_key},
                json=request, timeout=self.config.timeout, follow_redirects=False,
            )
        except httpx.TransportError:
            raise ProviderError("LLM_TRANSPORT_ERROR", retryable=True) from None
        if not response.is_success:
            raise ProviderError("LLM_HTTP_" + str(response.status_code),
                                retryable=response.status_code in {408, 429, 500, 502, 503, 504})
        usage = None
        try:
            envelope = response.json()
            usage = envelope.get("usage")
            if self.config.protocol == "openai-responses":
                if envelope.get("status") != "completed":
                    raise ProviderError("LLM_INCOMPLETE_OUTPUT", usage=usage)
                content = "".join(part["text"] for item in envelope["output"]
                                  if item.get("type") == "message"
                                  for part in item.get("content", [])
                                  if part.get("type") == "output_text")
            else:
                choice = envelope["choices"][0]
                if choice.get("finish_reason") != "stop":
                    raise ProviderError("LLM_INCOMPLETE_OUTPUT", usage=usage)
                content = choice["message"]["content"]
            result = json.loads(content)
            Draft202012Validator(schema).validate(result)
        except ProviderError:
            raise
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderError("LLM_INVALID_JSON", usage=usage) from None
        except Exception as exc:
            from jsonschema.exceptions import ValidationError
            if isinstance(exc, ValidationError):
                raise ProviderError("LLM_SCHEMA_VIOLATION", usage=usage) from None
            raise
        return {"result": result, "usage": usage, "model_info": self.get_model_info()}


def create_provider(config):
    if config.protocol == "codex-exec":
        from wechat_codex_provider import CodexCLIProvider
        return CodexCLIProvider(config)
    return OpenAICompatibleProvider(config)
