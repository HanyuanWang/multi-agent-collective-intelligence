"""Provider configuration with environment or existing Windows DPAPI storage."""
import json
from dataclasses import asdict
from pathlib import Path

from wechat_llm_provider import ProviderConfig


def public_config(config):
    values = asdict(config)
    values.pop("api_key")
    return {**values, "api_key_configured": bool(config.api_key)}


class ProviderSettings:
    def __init__(self, directory):
        from credential_vault import CredentialVault
        self.vault = CredentialVault(Path(directory) / "wechat-investment-llm")

    def load(self):
        payload = self.vault.read()
        if payload is not None:
            return ProviderConfig(**json.loads(payload.decode("utf-8")))
        return ProviderConfig.from_environment()

    def save(self, values):
        """An omitted key preserves the configured secret; an explicit key replaces it."""
        allowed = set(ProviderConfig.__dataclass_fields__)
        if set(values) - allowed:
            raise ValueError("UNKNOWN_PROVIDER_SETTING")
        current = asdict(self.load())
        current.update(values)
        config = ProviderConfig(**current)
        config.validate()
        self.vault.write(json.dumps(asdict(config)).encode("utf-8"))
        return public_config(config)
