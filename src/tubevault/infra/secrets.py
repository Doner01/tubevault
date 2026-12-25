"""Reads and stores the Sim API key: environment variable first, then the OS keychain."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from typing import TYPE_CHECKING, Final, Protocol

from tubevault import APP_NAME

if TYPE_CHECKING:
    from keyring.backend import KeyringBackend as NativeBackend

_log = logging.getLogger(__name__)

SIM_ENV_VAR: Final = "SIM_API_KEY"
SIM_KEY_NAME: Final = "sim_api_key"
_UNAVAILABLE_MSG: Final = (
    "No secure OS keychain is available. Set the SIM_API_KEY environment variable instead."
)


# keyring costs about a tenth of a second to import, so it is loaded only when a key is needed.


@cache
def _backend_errors() -> tuple[type[BaseException], ...]:
    from keyring.errors import KeyringError

    errors: list[type[BaseException]] = [KeyringError, OSError, RuntimeError]
    if sys.platform == "win32":
        try:
            from win32ctypes.pywin32 import pywintypes  # type: ignore[import-untyped]
        except ImportError:
            pass  # keyring then uses another backend, which cannot raise this error.
        else:
            errors.append(pywintypes.error)
    return tuple(errors)


class SecretStatus(StrEnum):
    ENVIRONMENT = "environment"
    KEYCHAIN = "keychain"
    NOT_SET = "not_set"


@dataclass(frozen=True)
class SecretInfo:
    """Safe to display or serialize. Never contains the secret value."""

    source: SecretStatus
    keychain_available: bool
    keychain_has_key: bool = False
    keychain_detail: str | None = None


class KeychainUnavailable(Exception):
    """The OS keychain cannot be used safely. Never fall back to a plain file."""


class KeyringBackend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


def _is_secure_backend(backend: NativeBackend) -> bool:
    """Reject missing, null, fail, and plaintext backends."""
    from keyring.backends.chainer import ChainerBackend

    if isinstance(backend, ChainerBackend):
        return any(_is_secure_backend(child) for child in backend.backends)
    module = type(backend).__module__.lower()
    name = type(backend).__name__.lower()
    if any(word in module or word in name for word in ("fail", "null", "plaintext")):
        return False
    try:
        priority = float(backend.priority)
    except (TypeError, ValueError, RuntimeError):
        return False
    return priority >= 1.0


def _default_backend() -> KeyringBackend | None:
    import keyring
    from keyring.errors import KeyringError

    try:
        backend = keyring.get_keyring()
    except KeyringError:
        return None
    return backend if _is_secure_backend(backend) else None


class SecretStore:
    """Never caches a secret on self and never falls back to disk."""

    def __init__(
        self,
        *,
        env: Mapping[str, str] | None = None,
        backend: KeyringBackend | None = None,
        use_system_keyring: bool = True,
        service_name: str = APP_NAME,
    ) -> None:
        self._env = env
        self._injected_backend = backend
        self._use_system_keyring = use_system_keyring
        self._service = service_name

    def _backend(self) -> KeyringBackend | None:
        if self._injected_backend is not None:
            return self._injected_backend
        if not self._use_system_keyring:
            return None
        return _default_backend()

    def _env_key(self) -> str | None:
        source = os.environ if self._env is None else self._env
        value = source.get(SIM_ENV_VAR, "").strip()
        return value or None

    def _keychain_key(self, backend: KeyringBackend) -> tuple[bool, str | None]:
        """Return (accessible, key). Distinguishes an empty keychain from an unreadable one."""
        try:
            stored = backend.get_password(self._service, SIM_KEY_NAME)
        except _backend_errors():
            _log.warning("the OS keychain could not be read")
            return False, None
        cleaned = (stored or "").strip()
        return True, (cleaned or None)

    def get_sim_key(self) -> str | None:
        """Return the active Sim API key (env var first, then OS keychain), or None."""
        env_key = self._env_key()
        if env_key is not None:
            return env_key
        backend = self._backend()
        if backend is None:
            return None
        _, key = self._keychain_key(backend)
        return key

    def status(self) -> SecretInfo:
        """Describe where the key comes from without returning its value."""
        env_key = self._env_key()
        backend = self._backend()
        if backend is None:
            available, has_keychain_key = False, False
        else:
            available, key = self._keychain_key(backend)
            has_keychain_key = key is not None
        if env_key is not None:
            source = SecretStatus.ENVIRONMENT
        elif has_keychain_key:
            source = SecretStatus.KEYCHAIN
        else:
            source = SecretStatus.NOT_SET
        return SecretInfo(
            source=source,
            keychain_available=available,
            keychain_has_key=has_keychain_key,
            keychain_detail=None if available else _UNAVAILABLE_MSG,
        )

    def set_sim_key(self, value: str) -> None:
        """Save the key in the OS keychain. Refuses empty values or insecure backends."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Enter a non-empty Sim API key.")
        backend = self._backend()
        if backend is None:
            raise KeychainUnavailable(_UNAVAILABLE_MSG)
        try:
            backend.set_password(self._service, SIM_KEY_NAME, cleaned)
        except _backend_errors() as exc:
            _log.warning("the OS keychain could not save the Sim API key")
            raise KeychainUnavailable(_UNAVAILABLE_MSG) from exc

    def delete_sim_key(self) -> None:
        """Remove the key from the OS keychain, if present."""
        from keyring.errors import PasswordDeleteError

        backend = self._backend()
        if backend is None:
            raise KeychainUnavailable(_UNAVAILABLE_MSG)
        try:
            backend.delete_password(self._service, SIM_KEY_NAME)
        except PasswordDeleteError:
            return
        except _backend_errors() as exc:
            _log.warning("the OS keychain could not delete the Sim API key")
            raise KeychainUnavailable(_UNAVAILABLE_MSG) from exc

    def __repr__(self) -> str:
        return f"SecretStore(service={self._service!r})"


def redact_secrets(store: SecretStore, redact: Callable[[str], None]) -> str | None:
    """Read the current key and register it with the redactor before use."""
    key = store.get_sim_key()
    if key:
        redact(key)
    return key
