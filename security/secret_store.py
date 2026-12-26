"""OS-backed secret storage using Windows Credential Manager (via keyring).

SECURITY GUARANTEES:
- API keys are NEVER written to source code, SQLite, JSON config, or logs.
- Refuses to use insecure/plaintext/fail keyring backends.
- Returns masked previews (e.g. 'sk-••••1234') for UI display only.
"""

from __future__ import annotations

from typing import Optional, Protocol

SERVICE_NAME = "JARVIS_Personal_AI"

# Known insecure or non-persistent keyring backend module/class substrings.
_BLOCKED_BACKEND_HINTS = ("plaintext", "fail", "null", "chainer")


class SecretStoreError(Exception):
    """Raised when secure credential storage is unavailable or invalid."""


class KeyringBackendProtocol(Protocol):
    def get_password(self, service_name: str, username: str) -> Optional[str]: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


def mask_key_preview(api_key: Optional[str]) -> str:
    """Return a safe masked preview without revealing the secret."""
    clean = (api_key or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••••••"
    prefix = clean[:3] if clean[:3].isascii() else ""
    suffix = clean[-4:]
    return f"{prefix}••••{suffix}"


def _provider_account(provider_id: str) -> str:
    clean_id = (provider_id or "").strip().lower()
    if not clean_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for ch in clean_id):
        raise SecretStoreError(f"Invalid provider id for secret storage: '{provider_id}'")
    return f"provider:{clean_id}"


def _is_backend_allowed(backend_name: str, backend_module: str) -> bool:
    combined = f"{backend_module}.{backend_name}".lower()
    if "winvault" in combined:
        return True
    # Allow injected test doubles outside keyring.backends.*
    if not backend_module.lower().startswith("keyring.backends"):
        return True
    return not any(hint in combined for hint in _BLOCKED_BACKEND_HINTS)


class SecretStore:
    """Wrapper around OS-backed keyring (Windows Credential Manager on Windows)."""

    def __init__(
        self,
        service_name: str = SERVICE_NAME,
        backend: Optional[KeyringBackendProtocol] = None,
    ) -> None:
        self.service_name = service_name
        self._backend = backend

    def _resolve_backend(self) -> tuple[KeyringBackendProtocol, str]:
        if self._backend is not None:
            name = type(self._backend).__name__
            module = type(self._backend).__module__
            if not _is_backend_allowed(name, module):
                raise SecretStoreError(
                    f"Insecure keyring backend blocked: {module}.{name}. "
                    "Use Windows Credential Manager."
                )
            return self._backend, name

        try:
            import keyring
        except ImportError as exc:
            raise SecretStoreError(
                "Package 'keyring' installed nahi hai. Run: .\\.venv\\Scripts\\python.exe -m pip install keyring"
            ) from exc

        active = keyring.get_keyring()
        name = type(active).__name__
        module = type(active).__module__
        if not _is_backend_allowed(name, module):
            raise SecretStoreError(
                f"OS secure vault unavailable (backend: {module}.{name}). "
                "Safety ke liye plain-text storage allow nahi kiya gaya."
            )
        return active, name

    def backend_name(self) -> str:
        _, name = self._resolve_backend()
        if "winvault" in name.lower():
            return "Windows Credential Manager"
        return name

    def save_api_key(self, provider_id: str, api_key: str) -> str:
        clean_key = (api_key or "").strip()
        if not clean_key:
            raise SecretStoreError("API key khaali hai — save nahi ki gayi.")
        if "\n" in clean_key or "\r" in clean_key:
            raise SecretStoreError("API key me newline characters allow nahi hain.")

        backend, _ = self._resolve_backend()
        account = _provider_account(provider_id)
        try:
            backend.set_password(self.service_name, account, clean_key)
        except Exception as exc:  # noqa: BLE001 - wrap OS vault errors safely
            raise SecretStoreError(
                f"Windows Credential Manager me key save fail hui: {exc.__class__.__name__}"
            ) from exc
        return mask_key_preview(clean_key)

    def get_api_key(self, provider_id: str) -> Optional[str]:
        backend, _ = self._resolve_backend()
        account = _provider_account(provider_id)
        try:
            value = backend.get_password(self.service_name, account)
        except Exception as exc:  # noqa: BLE001
            raise SecretStoreError(
                f"Credential read fail hua: {exc.__class__.__name__}"
            ) from exc
        return value.strip() if value and value.strip() else None

    def get_masked_preview(self, provider_id: str) -> str:
        return mask_key_preview(self.get_api_key(provider_id))

    def has_api_key(self, provider_id: str) -> bool:
        return self.get_api_key(provider_id) is not None

    def delete_api_key(self, provider_id: str) -> bool:
        backend, _ = self._resolve_backend()
        account = _provider_account(provider_id)
        existing = self.get_api_key(provider_id)
        if existing is None:
            return False
        try:
            backend.delete_password(self.service_name, account)
        except Exception as exc:  # noqa: BLE001
            raise SecretStoreError(
                f"Credential delete fail hua: {exc.__class__.__name__}"
            ) from exc
        return True
