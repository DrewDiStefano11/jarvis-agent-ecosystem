"""Private workspace encryption. The wrapping key lives outside the database."""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from app.core.errors import DomainError


class LabVault:
    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("Require a 256-bit workspace key")
        self.cipher = AESGCM(key)

    def seal(self, label: str, value: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self.cipher.encrypt(nonce, value, label.encode())

    def open(self, label: str, value: bytes) -> bytes:
        try:
            return self.cipher.decrypt(value[:12], value[12:], label.encode())
        except (InvalidTag, ValueError):
            raise DomainError(
                "MODEL_CREDENTIAL_UNAVAILABLE", "Check the private workspace encryption key.", 409
            ) from None

    def protect(self, name: str, value: SecretStr) -> bytes:
        return self.seal("key/" + name, value.get_secret_value().encode())

    def unprotect(self, name: str, value: bytes) -> SecretStr:
        return SecretStr(self.open("key/" + name, value).decode())
