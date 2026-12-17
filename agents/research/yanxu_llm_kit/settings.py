"""Per-agent provider configuration stored in Windows DPAPI."""
import json
from dataclasses import asdict
from pathlib import Path

from .provider import ProviderConfig


def public_config(config):
    values = asdict(config)
    values.pop("api_key")
    return {**values, "api_key_configured": bool(config.api_key)}


class ProviderSettings:
    def __init__(self, directory, vault_name="llm", env_prefix=""):
        from credential_vault import CredentialVault
        self.vault = CredentialVault(Path(directory) / vault_name)
        self.env_prefix = env_prefix

    def load(self):
        payload = self.vault.read()
        if payload is not None:
            try:
                return ProviderConfig(**json.loads(payload.decode("utf-8")))
            except (ValueError, TypeError, KeyError):
                # Never fall back to plaintext on a corrupt encrypted blob.
                raise ValueError("STORED_PROVIDER_CONFIG_INVALID") from None
        return ProviderConfig.from_environment(self.env_prefix)

    def save(self, values):
        """An omitted api_key preserves the stored secret; an explicit one replaces it."""
        allowed = set(ProviderConfig.__dataclass_fields__)
        if set(values) - allowed:
            raise ValueError("UNKNOWN_PROVIDER_SETTING")
        current = asdict(self.load())
        if not values.get("api_key"):
            values = {k: v for k, v in values.items() if k != "api_key"}
        current.update(values)
        config = ProviderConfig(**current)
        config.validate()
        self.vault.write(json.dumps(asdict(config)).encode("utf-8"))
        return public_config(config)
