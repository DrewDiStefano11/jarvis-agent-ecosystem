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


@dataclass(frozen=True, slots=True)
class ReviewProofRequest:
    """Parsed, single-purpose input to the protected reviewer. All times are UTC seconds."""

    app_id: int
    installation_id: int
    owner_id: int
    bot_id: int
    slug: str
    repository_id: int
    owner: str
    name: str
    base_branch: str
    pr: int
    base: str
    head: str
    review_id: int
    issued_at: int
    installed_at: int

    def __post_init__(self):
        self.message()

    def message(self) -> bytes:
        ids = (
            self.app_id,
            self.installation_id,
            self.owner_id,
            self.bot_id,
            self.repository_id,
            self.pr,
            self.review_id,
            self.issued_at,
            self.installed_at,
        )
        if (
            any(type(i) is not int or not 0 < i < 2**63 for i in ids)
            or self.bot_id == self.owner_id
            or self.installed_at > self.issued_at
            or self.base_branch != "main"
            or self.base == self.head
            or any(
                type(s) is not str
                for s in (self.slug, self.owner, self.name, self.base_branch, self.base, self.head)
            )
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,38}", self.slug)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", self.owner)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", self.name)
            or not all(re.fullmatch("[a-f0-9]{40}", s) for s in (self.base, self.head))
        ):
            raise ValueError("Invalid protected review proof request")
        return (
            f"jarvis-review-v1:{self.app_id}:{self.installation_id}:{self.owner_id}:"
            f"{self.bot_id}:{self.slug}:{self.repository_id}:{self.owner}/{self.name}:"
            f"{self.base_branch}:{self.pr}:{self.base}:{self.head}:{self.review_id}:"
            f"{self.issued_at}:{self.installed_at}"
        ).encode("ascii")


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
            return (
                len(raw) <= 2048
                and raw.startswith(f"{self.issued_at}:".encode("ascii"))
                and sha256(raw).digest() == self.fingerprint
            )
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
            request = ReviewProofRequest(
                self.app_id,
                self.installation_id,
                self.owner_id,
                self.bot_id,
                self.slug,
                target.repository_id,
                target.owner,
                target.name,
                target.base_branch,
                number,
                base,
                head,
                item["id"],
                int(issued),
                int(installed),
            )
            if str(request.issued_at) != issued or str(request.installed_at) != installed:
                return False
            self.public_key().verify(
                base64.b64decode(signature, validate=True),
                request.message(),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            if not 0 <= time.time() - request.issued_at <= 60:
                return False
            if review_proofs is not None:
                review_proofs.append(
                    VerifiedReviewProof(request.issued_at, self.proof_path, sha256(raw).digest())
                )
            if issued_times is not None:
                issued_times.append(int(issued))
            return True
        except (
            InvalidSignature,
            OSError,
            TypeError,
            ValueError,
            OverflowError,
            KeyError,
            AttributeError,
        ):
            return False
