"""Offline verification only. The app key never enters the publication process."""

import base64
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa


@dataclass(frozen=True)
class VerifiedReviewProof:
    """Local identity of the exact signed bytes verified for one decision."""

    issued_at: int
    path: Path = field(repr=False)
    fingerprint: bytes = field(repr=False)

    def current(self) -> bool:
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(2049)
            return len(raw) <= 2048 and sha256(raw).digest() == self.fingerprint
        except OSError:
            return False


@dataclass(frozen=True)
class ReviewerApp:
    app_id: int
    installation_id: int
    owner_id: int
    bot_id: int
    slug: str
    modulus: str
    proof_path: Path

    def __post_init__(self):
        if (
            any(
                type(i) is not int or i <= 0
                for i in (self.app_id, self.installation_id, self.owner_id, self.bot_id)
            )
            or self.bot_id == self.owner_id
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,38}", self.slug)
            or not self.proof_path.is_absolute()
            or self.public_key().key_size not in (2048, 3072, 4096)
        ):
            raise ValueError("Invalid protected reviewer configuration")

    def public_key(self):
        raw = base64.b64decode(self.modulus, validate=True)
        return rsa.RSAPublicNumbers(65537, int.from_bytes(raw, "big")).public_key()

    @property
    def login(self):
        return self.slug + "[bot]"

    def confirms(self, target, number, base, head, item, *, issued_times=None, review_proofs=None):
        """Verify a fresh installation check bound to this exact GitHub approval."""
        try:
            user = item["user"]
            if (
                user.get("type") != "Bot"
                or user["id"] != self.bot_id
                or type(user["id"]) is not int
                or user["login"] != self.login
                or item["state"] != "APPROVED"
                or item["commit_id"] != head
                or not re.fullmatch("[0-9a-f]{40}", head)
                or not re.fullmatch("[0-9a-f]{40}", base)
                or any(type(i) is not int or i <= 0 for i in (number, item["id"]))
            ):
                return False
            submitted = datetime.fromisoformat(item["submitted_at"])
            if submitted.tzinfo is None:
                return False
            with self.proof_path.open("rb") as stream:
                raw = stream.read(2049)
            if len(raw) > 2048:
                return False
            issued, installed, signature = raw.decode("ascii").strip().split(":")
            if not (issued.isdecimal() and installed.isdecimal()):
                return False
            if not (0 < int(installed) <= submitted.timestamp() <= int(issued)):
                return False
            if not 0 <= time.time() - int(issued) <= 60:
                return False
            message = (
                f"jarvis-review-v1:{self.app_id}:{self.installation_id}:{self.owner_id}:"
                f"{self.bot_id}:{self.slug}:{target.repository_id}:{target.owner}/{target.name}:"
                f"{target.base_branch}:{number}:{base}:{head}:{item['id']}:{issued}:{installed}"
            )
            self.public_key().verify(
                base64.b64decode(signature, validate=True),
                message.encode("ascii"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            if review_proofs is not None:
                review_proofs.append(
                    VerifiedReviewProof(int(issued), self.proof_path, sha256(raw).digest())
                )
            if issued_times is not None:
                issued_times.append(int(issued))
            return True
        except (InvalidSignature, OSError, TypeError, ValueError, OverflowError, KeyError):
            return False
