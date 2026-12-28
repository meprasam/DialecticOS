"""Hardware-backed / OS keystore abstraction and secret redaction filters.

Security invariants:
- BYOK API keys (`openai`, `anthropic`, `gemini`) and Hosted Proxy tokens (`proxy_jwt`)
  are NEVER persisted in `dialectic_os.db`, `app_settings`, crash logs, or thread exports.
- On Android/iOS (packaged Flet build), delegates to `flet_secure_storage` (Android Keystore
  EncryptedSharedPreferences / iOS Keychain) when attached.
- On Linux/macOS/Windows desktop, uses `keyring` (SecretService / Keychain) when installed,
  falling back to an owner-only (`0600`) runtime keystore file outside the repository.
- In `pytest`, `InMemorySecretBackend` provides isolated, deterministic secret storage.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Protocol

SUPPORTED_BYOK_PROVIDERS: tuple[str, ...] = ("openai", "anthropic", "gemini")

SECRET_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{12,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{16,}", re.IGNORECASE),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
)


def mask_secret(secret: str | None) -> str:
    """Return a UI-safe masked representation (e.g. `sk-••••9a1f`), or empty string if unset."""
    val = (secret or "").strip()
    if not val:
        return ""
    if len(val) <= 8:
        return "••••••••"
    return f"{val[:3]}••••{val[-4:]}"


def redact_secrets(text: str) -> str:
    """Scrub API keys and bearer tokens from arbitrary log, error, or export strings."""
    if not text:
        return ""
    redacted = text
    for pattern in SECRET_REDACTION_PATTERNS:
        redacted = pattern.sub("[REDACTED_SECRET]", redacted)
    return redacted


class SecretBackend(Protocol):
    """Minimal synchronous key-value secret backend interface."""

    def get_secret(self, key: str) -> str | None: ...
    def set_secret(self, key: str, value: str) -> None: ...
    def delete_secret(self, key: str) -> None: ...
    def clear_all(self) -> None: ...


class InMemorySecretBackend:
    """Ephemeral RAM-only secret backend used for offline unit tests and guest sessions."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get_secret(self, key: str) -> str | None:
        return self._data.get(key)

    def set_secret(self, key: str, value: str) -> None:
        cleaned = (value or "").strip()
        if not cleaned:
            self._data.pop(key, None)
        else:
            self._data[key] = cleaned

    def delete_secret(self, key: str) -> None:
        self._data.pop(key, None)

    def clear_all(self) -> None:
        self._data.clear()


class DesktopKeyringOrScopedFileBackend:
    """Uses OS `keyring` (SecretService/Keychain) if available, else a `0600` user-config vault outside Git."""

    SERVICE_NAME = "org.dialecticos.keystore"

    def __init__(self, fallback_dir: Path | None = None) -> None:
        self._keyring: Any = None
        try:
            import keyring  # type: ignore[import-not-found]

            # Probe backend usability (headless containers without D-Bus raise on get_password).
            keyring.get_password(self.SERVICE_NAME, "__probe__")
            self._keyring = keyring
        except Exception:  # noqa: BLE001
            self._keyring = None

        base = fallback_dir or Path(
            os.environ.get("FLET_APP_STORAGE_DATA")
            or os.environ.get("XDG_CONFIG_HOME")
            or (Path.home() / ".config")
        )
        self._vault_dir = Path(base) / "dialectic-os-keystore"
        self._vault_file = self._vault_dir / "secrets.v1.json"

    def _read_file_vault(self) -> dict[str, str]:
        if not self._vault_file.exists():
            return {}
        try:
            return json.loads(self._vault_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def _write_file_vault(self, payload: dict[str, str]) -> None:
        self._vault_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._vault_dir, stat.S_IRWXU)
        except OSError:
            pass
        tmp_path = self._vault_file.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        try:
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        tmp_path.replace(self._vault_file)

    def get_secret(self, key: str) -> str | None:
        if self._keyring is not None:
            try:
                val = self._keyring.get_password(self.SERVICE_NAME, key)
                return str(val) if val else None
            except Exception:  # noqa: BLE001
                pass
        return self._read_file_vault().get(key)

    def set_secret(self, key: str, value: str) -> None:
        cleaned = (value or "").strip()
        if not cleaned:
            self.delete_secret(key)
            return
        if self._keyring is not None:
            try:
                self._keyring.set_password(self.SERVICE_NAME, key, cleaned)
                return
            except Exception:  # noqa: BLE001
                pass
        vault = self._read_file_vault()
        vault[key] = cleaned
        self._write_file_vault(vault)

    def delete_secret(self, key: str) -> None:
        if self._keyring is not None:
            try:
                self._keyring.delete_password(self.SERVICE_NAME, key)
            except Exception:  # noqa: BLE001
                pass
        vault = self._read_file_vault()
        if key in vault:
            vault.pop(key, None)
            self._write_file_vault(vault)

    def clear_all(self) -> None:
        vault = self._read_file_vault()
        for k in list(vault.keys()) + [
            "byok.openai",
            "byok.anthropic",
            "byok.gemini",
            "proxy.jwt",
        ]:
            if self._keyring is not None:
                try:
                    self._keyring.delete_password(self.SERVICE_NAME, k)
                except Exception:  # noqa: BLE001
                    pass
        if self._vault_file.exists():
            try:
                self._vault_file.unlink()
            except OSError:
                pass


class SecureKeyStore:
    """High-level typed secret store for BYOK keys and Hosted Proxy auth credentials."""

    def __init__(self, backend: SecretBackend | None = None) -> None:
        self._backend: SecretBackend = backend or DesktopKeyringOrScopedFileBackend()

    def get_byok_key(self, provider: str) -> str | None:
        norm = provider.strip().lower()
        if norm not in SUPPORTED_BYOK_PROVIDERS:
            raise ValueError(f"Unsupported BYOK provider: {provider!r}")
        return self._backend.get_secret(f"byok.{norm}")

    def set_byok_key(self, provider: str, api_key: str) -> None:
        norm = provider.strip().lower()
        if norm not in SUPPORTED_BYOK_PROVIDERS:
            raise ValueError(f"Unsupported BYOK provider: {provider!r}")
        self._backend.set_secret(f"byok.{norm}", api_key)

    def delete_byok_key(self, provider: str) -> None:
        norm = provider.strip().lower()
        self._backend.delete_secret(f"byok.{norm}")

    def list_configured_byok_providers(self) -> list[str]:
        return [p for p in SUPPORTED_BYOK_PROVIDERS if bool(self.get_byok_key(p))]

    def get_proxy_token(self) -> str | None:
        return self._backend.get_secret("proxy.jwt")

    def set_proxy_token(self, token: str) -> None:
        self._backend.set_secret("proxy.jwt", token)

    def wipe_all_secrets(self) -> None:
        """Remove all stored BYOK keys and proxy tokens during Account/Data Deletion."""
        self._backend.clear_all()
