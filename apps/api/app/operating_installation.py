"""Unattended installed-artifact validation inside the pinned, isolated controller."""

import os
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.installed_artifact_verifier import (
    require_installed_measurement,
    run_windows_readback,
    sign_windows_report,
)
from app.models.operational_authorization import MachineInstallationTrust
from app.operational_authorization import (
    DECISION_ISSUER,
    POLICY_APPROVED,
    POLICY_REVOKED,
    READBACK_ACCEPTED,
    deny,
)
from app.self_build.git_image import pinned_image
from app.self_build.policy import digest
from app.tool_execution.filesystem import open_directory, open_file, read_bytes
from app.validation_journal.maintenance_entry import (
    ADMINISTRATORS,
    PROFILE_ENV,
    ROOT_ENV,
    ProtectedRuntimeProfile,
    _configured_profile,
    open_protected_controller,
    open_protected_runtime,
)
from app.validation_runner.cleanup import private_acl


def _pending(installation):
    auth = installation.app.state.operating_authorization
    trust = installation.trust
    if not isinstance(trust, MachineInstallationTrust) or auth.trust() != trust:
        deny("INSTALLATION_TRUST_CHANGED")
    with auth.leases.session_factory() as session:
        state = auth.system(session)
        related = aliased(AuditEventRow)
        resolved = (
            select(related.id)
            .where(
                related.event_session_id == state.event_session_id,
                related.event_type.in_((READBACK_ACCEPTED, POLICY_REVOKED)),
                related.payload["payload"]["policy_id"].as_string() == AuditEventRow.id,
            )
            .exists()
        )
        now = datetime.now(UTC)
        rows = session.scalars(
            select(AuditEventRow.id)
            .where(
                AuditEventRow.event_type == POLICY_APPROVED,
                AuditEventRow.actor == DECISION_ISSUER,
                AuditEventRow.event_session_id == state.event_session_id,
                AuditEventRow.payload["payload"]["policy"]["verifier_trust_sha256"].as_string()
                == digest(trust.model_dump(mode="json")),
                ~resolved,
            )
            .order_by(AuditEventRow.sequence_number.desc())
            .limit(32)
        )
        pending = []
        for identifier in rows:
            try:
                approved, current = auth.current(session, identifier, now)
            except DomainError:
                continue
            if current == trust and approved.policy.standing_evidence_sha256 is not None:
                pending.append(approved)
        return pending


def attest_pending(installation):
    """One pass only. The API never supplies a path, report, signing key or challenge."""
    installation.guard()
    pending = _pending(installation)
    if not pending:
        return 0
    report = installation.measure()
    require_installed_measurement(installation.trust, report, now=datetime.now(UTC))
    installation.guard()
    key = installation.signing_key()
    auth = installation.app.state.operating_authorization
    for approval in pending:
        installation.guard()
        signed = sign_windows_report(
            approval, installation.trust, report, key, now=datetime.now(UTC)
        )
        auth._accept_readback(None, signed, standing=False, installed=True)
    return len(pending)


@dataclass(frozen=True)
class InstalledController:
    app: object
    root: Path
    trust: MachineInstallationTrust
    guard: Callable
    profile: ProtectedRuntimeProfile | None = None

    def measure(self):
        self.guard()
        path = self.root / "readback-installed.ps1"
        with pinned_image(path, self.trust.reader_script_sha256):
            result = run_windows_readback(
                path,
                self.trust.reader_script_sha256,
                self.trust.powershell_sha256,
            )
        self.guard()
        return result

    def validate(self):
        require_installed_measurement(self.trust, self.measure(), now=datetime.now(UTC))

    def signing_key(self):
        # An installation-only key. Never reuse guest, collector or publication credentials.
        self.guard()
        with ExitStack() as stack:
            directory = open_directory(stack, self.root, internal=True)
            with open_file(directory, "installation-signing.pem", os.O_RDONLY, internal=True) as fd:
                private_acl(fd, ADMINISTRATORS)
                key = load_pem_private_key(read_bytes(fd, 8192), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            deny("INSTALLATION_KEY_INVALID")
        self.guard()
        return key


@contextmanager
def installed_controller(*, privileged=False, verification_only=False):
    """The isolated launcher chooses an installed profile, never a caller-provided path."""
    with ExitStack() as stack:
        if privileged:
            root, profile, context = stack.enter_context(
                open_protected_controller(verification_only=verification_only)
            )
            app = context.containment.journal.app
            guard = context.authority_check
        else:
            expected = (os.environ.get(ROOT_ENV), os.environ.get(PROFILE_ENV))
            root, profile = stack.enter_context(_configured_profile(routine=True))
            active = True

            def guard():
                if not active or expected != (
                    os.environ.get(ROOT_ENV),
                    os.environ.get(PROFILE_ENV),
                ):
                    deny("INSTALLATION_TRUST_CHANGED")

            app = stack.enter_context(
                open_protected_runtime(
                    profile, authority_check=guard, verification_only=verification_only
                )
            )
        trust = profile.operating_verifier_trust
        if (
            not isinstance(trust, MachineInstallationTrust)
            or app.state.operating_authorization.trust() != trust
            or profile.operator_id != trust.standing.sponsor_id
            or (trust.standing.hyper_v is not None) != privileged
            or (
                privileged
                and (
                    trust.activation_digest != context.activation_digest
                    or trust.approved_artifacts.enrollment_sha256 != profile.enrollment_digest
                    or trust.powershell_sha256 != profile.powershell_digest
                )
            )
        ):
            deny("INSTALLATION_TRUST_CHANGED")
        try:
            guard()
            yield InstalledController(app, root, trust, guard, profile)
        finally:
            active = False


def main():
    import argparse
    import subprocess

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enrolled-hyperv", action="store_true")
    parser.add_argument(
        "--check-installation",
        action="store_true",
        help="Verify the installed reader and signing key without issuing receipts.",
    )
    args = parser.parse_args()
    try:
        with installed_controller(privileged=args.enrolled_hyperv) as protected:
            if args.check_installation:
                protected.validate()
                public_key = protected.signing_key().public_key().public_bytes_raw().hex()
                if public_key != protected.trust.public_key:
                    deny("INSTALLATION_KEY_INVALID")
                print("Installed artifact readback and verifier key matched enrollment.")
                return

            from app.operating_release import attest_releases

            count = attest_pending(protected) + attest_releases(protected)
    except (OSError, DomainError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "Installed artifact check failed.\n")
    print(f"Authenticated installation receipts recorded: {count}")


if __name__ == "__main__":
    main()
