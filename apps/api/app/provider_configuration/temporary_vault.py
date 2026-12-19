"""Authenticated credential encryption for isolated Resources deployments."""

import os
from datetime import UTC, datetime, timedelta
from threading import Lock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from app.core.errors import DomainError


def _now():
    return datetime.now(UTC)


class ResourcesCredentialVault:
    def __init__(self, *, clock=_now, storage_key=None):
        self._clock = clock
        self.expires_at = None if storage_key is not None else clock() + timedelta(hours=8)
        self.storage = "persistent_encrypted" if storage_key is not None else "temporary_encrypted"
        if storage_key is not None and len(storage_key) != 32:
            raise ValueError("Resources credential storage requires a 256-bit key.")
        self._cipher = AESGCM(
            storage_key if storage_key is not None else AESGCM.generate_key(bit_length=256)
        )
        self._lock = Lock()

    def close(self):
        with self._lock:
            self._cipher = None

    def active(self):
        with self._lock:
            if self.expires_at is not None and self._clock() >= self.expires_at:
                self._cipher = None
            return self._cipher is not None

    def _current_cipher(self):
        if not self.active():
            raise DomainError(
                "MODEL_REMOTE_SESSION_EXPIRED", "The temporary Resources session expired.", 403
            )
        with self._lock:
            if self._cipher is not None:
                return self._cipher
        raise DomainError(
            "MODEL_REMOTE_SESSION_EXPIRED", "The temporary Resources session expired.", 403
        )

    @staticmethod
    def _scope(provider, integration):
        return f"jarvis-resources/v1\0{integration}\0{provider}".encode()

    def seal(self, key: SecretStr, provider, integration):
        nonce = os.urandom(12)
        return nonce + self._current_cipher().encrypt(
            nonce, key.get_secret_value().encode(), self._scope(provider, integration)
        )

    def open(self, payload: bytes, provider, integration):
        try:
            return SecretStr(
                self._current_cipher()
                .decrypt(payload[:12], payload[12:], self._scope(provider, integration))
                .decode()
            )
        except (InvalidTag, ValueError):
            raise DomainError(
                "MODEL_CREDENTIAL_UNAVAILABLE", "Protected credential storage is unavailable.", 503
            ) from None


class TemporaryCredentialVault(ResourcesCredentialVault):
    def __init__(self, *, clock=_now):
        super().__init__(clock=clock)
