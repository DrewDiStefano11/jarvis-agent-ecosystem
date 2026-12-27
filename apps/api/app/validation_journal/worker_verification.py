"""Verify one bounded challenge inside an already enrolled controller."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from app.development_validation.evidence import WORKER_VERIFICATION_SOURCES, ReceiptVerifier
from app.github_publication.validation_consumer import require_guard
from app.installed_artifact_verifier import require_installed_measurement
from app.models.development_validation import Contract, Digest
from app.models.validation_execution import SignedReceipt
from app.operational_authorization import deny
from app.self_build.policy import digest
from app.validation_runner.guest_channel import _constant, _object

MAX_REQUEST = 16_384
UNAVAILABLE = "STANDING_WORKER_INSTALLATION_REQUIRED"


class Request(Contract):
    binding: Digest
    nonce: Digest
    receipt: SignedReceipt | None


def worker_database(app):
    return local_database(app.state.engine.url)


def local_database(url):
    from app.runtime_supervisor.config import _is_remote_windows_path

    if (
        url.drivername != "sqlite"
        or url.host
        or url.username
        or url.password
        or not url.database
        or url.database == ":memory:"
        or url.query
    ):
        deny(UNAVAILABLE)
    raw = Path(url.database)
    if not raw.is_absolute() or _is_remote_windows_path(raw) or ".." in raw.parts:
        deny(UNAVAILABLE)
    path = raw.resolve(strict=True)
    if _is_remote_windows_path(path) or path != raw or not path.is_file():
        deny(UNAVAILABLE)
    return path


def git_identity(executable, sha256):
    from app.runtime_supervisor.config import _is_remote_windows_path
    from app.self_build.git_observer import GitObserver

    if not isinstance(executable, (str, Path)) or not isinstance(sha256, str):
        deny(UNAVAILABLE)
    # Use the same native implementation rule as the self-build observer.
    path = GitObserver(executable, sha256).executable
    if ".." in path.parts or _is_remote_windows_path(path):
        deny(UNAVAILABLE)
    actual = path.resolve(strict=True)
    if actual != path or not actual.is_file():
        deny(UNAVAILABLE)
    return str(actual), sha256


def binding(trust, database, git_executable, git_sha256):
    root = Path(__file__).resolve().parents[1]
    modules = {
        name: sha256((root / name).read_text(encoding="utf-8").encode()).hexdigest()
        for name in (*WORKER_VERIFICATION_SOURCES, "development_validation/evidence.py")
    }
    return digest(
        [
            "jarvis-enrolled-worker-v2",
            trust.model_dump(mode="json"),
            str(database),
            git_identity(git_executable, git_sha256),
            modules,
        ]
    )


def confirmation(raw):
    # Correlation only. Authentication is provided by the local OS pipe, not this digest.
    return sha256(b"jarvis-verified-worker-v1\0" + raw).digest()


def answer(controller, profile, verifier, report, raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_REQUEST:
        deny(UNAVAILABLE)
    message = Request.model_validate(
        json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    )
    if (
        message.model_dump_json().encode() != raw
        or message.binding
        != binding(controller.trust, profile.database, profile.git_executable, profile.git_sha256)
        or controller.trust != profile.operating_verifier_trust
        or type(verifier) is not ReceiptVerifier
    ):
        deny(UNAVAILABLE)
    require_guard(controller.guard, UNAVAILABLE)
    if message.receipt is not None:
        verifier.verify(message.receipt)
    require_installed_measurement(controller.trust, report, now=datetime.now(UTC))
    require_guard(controller.guard, UNAVAILABLE)
    return confirmation(raw)
