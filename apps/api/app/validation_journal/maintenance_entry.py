"""Importable Windows entry for the independent protected VM watchdog."""

import json
import os
import re
import sys
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

from pydantic import Field, model_validator
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.errors import DomainError
from app.development_agent.native_validation import QueuedCommitStateReader
from app.development_validation.evidence import ReceiptVerifier
from app.models.development_validation import Contract, Digest
from app.models.operational_authorization import InstallationTrust
from app.models.source_validation_approval import ValidationPurpose
from app.models.validation_execution import Identifier
from app.self_build.git_image import pinned_image
from app.self_build.policy import RepositoryPolicy
from app.tool_execution.filesystem import open_directory, open_file, read_bytes, windows_directory
from app.validation_journal.guest_boot import GuestBootClaim, refuse
from app.validation_journal.maintenance_watch import (
    MaintenanceDeploymentPins,
    pinned_maintenance_watch,
)
from app.validation_journal.service import ValidationJournalService
from app.validation_runner.cleanup import private_acl, private_windows_acl
from app.validation_runner.collector import NativeIntegrityCollector
from app.validation_runner.guest_channel import _object
from app.validation_runner.guest_registry import pinned_storage_registration
from app.validation_runner.source_storage import stage_native_source
from app.validation_runner.source_transfer import NativeValidationTransfer
from app.validation_runner.windows_credential_store import WindowsCollectorKey

ADMINISTRATORS = "S-1-5-32-544"
ROOT_ENV = "JARVIS_PROTECTED_ENROLLMENT_ROOT"
PROFILE_ENV = "JARVIS_PROTECTED_MAINTENANCE_SHA256"


class WorkerStartup(Contract):
    """Public measured inputs supplied only by the protected installer."""

    repository: Path
    runtime_home: Path
    coordination_home: Path
    python_home: Path
    python_executable: Path
    node_executable: Path
    wrapper: Path
    wrapper_sha256: Digest
    task_sha256: Digest
    startup_sha256: Digest
    environment: dict[str, str] = Field(max_length=16)
    api_port: int = Field(ge=1, le=65535, strict=True)
    web_port: int = Field(ge=1, le=65535, strict=True)


class WorkerVerificationPins(Contract):
    """Optional, independent enrollment. No worker-supplied launch parameters."""

    launch_sha256: Digest
    startup: WorkerStartup
    start_script_sha256: Digest | None = None


class SupervisedValidation(Contract):
    """Protected owner pin for one existing manual approval, never standing authority."""

    task_id: Identifier
    workspace_id: Identifier
    operator_sid: str = Field(pattern=r"^S-1-5-21-[0-9]+-[0-9]+-[0-9]+-[0-9]+$")
    source_actor_id: Identifier
    maintenance_actor_id: Identifier | None = None
    maintenance_task_ids: tuple[Identifier, Identifier] | None = None
    queue_id: Digest
    purpose: ValidationPurpose = "publication"
    validation_approval_id: Identifier
    execution_plan_hash: Digest
    release: str = Field(pattern=r"^release-[a-f0-9]{40}$")
    guest_profile_sha256: Digest
    template_sha256: Digest
    template_layout_sha256: Digest
    collector_key_sha256: Digest
    enrollment_sha256: Digest
    start_script_sha256: Digest
    command_key_id: Identifier
    observation_key_id: Identifier


class ProtectedRuntimeProfile(Contract):
    database: Path
    database_owner: str = Field(pattern=r"^S-1-5-(?:[0-9]+-){0,14}[0-9]+$")
    operator_id: Identifier
    repositories: dict[Identifier, RepositoryPolicy] = Field(min_length=1, max_length=16)
    git_executable: Path
    git_sha256: Digest
    collector_id: Identifier
    receipt_key_id: Identifier
    operating_verifier_trust: InstallationTrust | None = None
    worker_verification: WorkerVerificationPins | None = None
    supervised: SupervisedValidation | None = None

    @model_validator(mode="after")
    def separate_supervised(self):
        scope = self.supervised
        if scope is not None and (
            self.operating_verifier_trust is not None
            or self.worker_verification is not None
            or scope.source_actor_id == self.operator_id
            or (scope.maintenance_actor_id is None) != (scope.maintenance_task_ids is None)
            or (scope.purpose == "review" and scope.maintenance_actor_id is None)
            or scope.maintenance_actor_id in (scope.source_actor_id, self.operator_id)
            or (
                scope.maintenance_task_ids is not None
                and (
                    scope.purpose != "review"
                    or len({*scope.maintenance_task_ids, scope.task_id}) != 3
                    or scope.operator_sid != self.database_owner
                )
            )
            or len({scope.command_key_id, scope.observation_key_id, self.receipt_key_id}) != 3
            or getattr(self, "enrollment_digest", scope.enrollment_sha256)
            != scope.enrollment_sha256
        ):
            raise ValueError("Supervised validation requires a separate exact manual scope")
        return self


class MaintenanceProfile(ProtectedRuntimeProfile):
    system_root: Path
    registration_id: Identifier
    enrollment_id: Identifier
    storage_digest: Digest
    enrollment_digest: Digest
    activation_digest: Digest
    powershell_digest: Digest


class _ProtectedSettings(Settings):
    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        return (init_settings,)


def reopen_protected_maintenance(claim):
    """Spawn entry. The parent supplies only protected profile pins and the boot claim."""
    return _open_protected_maintenance(claim)


@contextmanager
def _configured_profile(*, routine=False):
    if os.name != "nt" or not sys.flags.isolated:
        refuse()
    root = Path(os.environ.get(ROOT_ENV, ""))
    digest = os.environ.get(PROFILE_ENV, "")
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        refuse()
    _require_local_path(root)
    name = f"controller-{'installation' if routine else 'maintenance'}-{digest}.json"
    with ExitStack() as stack:
        try:
            directory = open_directory(stack, root, internal=True)
            stack.enter_context(pinned_image(root / name, digest))
            fd = stack.enter_context(open_file(directory, name, os.O_RDONLY, internal=True))
            private_acl(fd, ADMINISTRATORS)
            raw = read_bytes(fd, 65536)
            if sha256(raw).hexdigest() != digest:
                refuse()
            profile_type = ProtectedRuntimeProfile if routine else MaintenanceProfile
            profile = profile_type.model_validate(
                json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
            )
        except (OSError, ValueError, RecursionError, DomainError):
            refuse()
        yield root, profile


def preflight_protected_maintenance(*, registry_root, enrollment_digest, fence, registration):
    """Check the installed profile and exact storage pin before changing VM media."""
    with _configured_profile() as (root, profile):
        if root != Path(registry_root) or (
            profile.registration_id,
            profile.enrollment_id,
            profile.activation_digest,
            profile.enrollment_digest,
        ) != (fence.registration, fence.enrollment, fence.activation, enrollment_digest):
            refuse()
        with pinned_storage_registration(root, profile.storage_digest) as registered:
            if (
                registered.registration != registration
                or registered.journal_id != fence.delivery.journal_id
            ):
                refuse()
        return profile.storage_digest


@contextmanager
def _open_protected_maintenance(claim):
    if type(claim) is not GuestBootClaim:
        refuse()
    with open_protected_controller(claim=claim) as (_, _, context):
        yield context


@contextmanager
def open_protected_controller(*, claim=None, verification_only=False):
    """Reopen the installed controller profile without starting an API or worker."""
    with ExitStack() as stack:
        try:
            root, profile = stack.enter_context(_configured_profile())
            if claim is not None and (
                claim.registration_id,
                claim.enrollment_id,
                claim.activation_digest,
            ) != (profile.registration_id, profile.enrollment_id, profile.activation_digest):
                refuse()
            environment = (os.environ.get(ROOT_ENV), os.environ.get(PROFILE_ENV))
            for path in (profile.database, profile.git_executable, profile.system_root):
                _require_local_path(path)
            current = True

            def require_current():
                if not current or environment != (
                    os.environ.get(ROOT_ENV),
                    os.environ.get(PROFILE_ENV),
                ):
                    refuse()

            journal = stack.enter_context(
                _open_protected_journal(
                    profile, authority_check=require_current, verification_only=verification_only
                )
            )
            pins = MaintenanceDeploymentPins(
                registry_root=root,
                storage_root=root / "source-storage",
                system_root=profile.system_root,
                registration_id=profile.registration_id,
                enrollment_id=profile.enrollment_id,
                storage_digest=profile.storage_digest,
                enrollment_digest=profile.enrollment_digest,
                activation_digest=profile.activation_digest,
                powershell_digest=profile.powershell_digest,
            )
            context = stack.enter_context(
                pinned_maintenance_watch(journal, pins, authority_check=require_current)
            )
        except (OSError, ValueError, RecursionError, SQLAlchemyError, DomainError):
            refuse()
        try:
            yield root, profile, context
        finally:
            current = False


@contextmanager
def open_protected_runtime(profile, *, authority_check, verification_only=False):
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or type(profile) not in {ProtectedRuntimeProfile, MaintenanceProfile}
        or not callable(authority_check)
    ):
        refuse()
    if profile.supervised is not None:
        from app.validation_journal.supervised import _require_scope

        _require_scope(profile)
    for path in (profile.database, profile.git_executable):
        _require_local_path(path)
    authority_check()
    with ExitStack() as stack:
        # Hold directory identities while the existing runtime reopens SQLite and its sidecars.
        for path in reversed(profile.database.parents):
            handle = stack.enter_context(windows_directory(path, internal=True))
        private_windows_acl(handle, profile.database_owner)
        database_dir = open_directory(stack, profile.database.parent, internal=True)
        database = stack.enter_context(
            open_file(database_dir, profile.database.name, os.O_RDONLY, internal=True)
        )
        private_acl(database, profile.database_owner)
        app = _open_runtime(profile, verification_only=verification_only)
        stack.callback(app.state.engine.dispose)
        if profile.supervised is not None:
            if verification_only:
                refuse()
            app.state.supervised_validation = (profile.supervised, authority_check)
            stack.callback(delattr, app.state, "supervised_validation")
        trust = profile.operating_verifier_trust
        if trust is not None and trust.standing is not None:
            auth = app.state.operating_authorization
            auth.runtime_installation = (trust, authority_check)
            stack.callback(setattr, auth, "runtime_installation", None)
        authority_check()
        yield app


def collector_provider(profile):
    """Never use a same-user Credential Manager secret for a supervised installation."""
    scope = getattr(profile, "supervised", None)
    if scope is None:
        return WindowsCollectorKey()

    from app.validation_runner.windows_credential_store import ProtectedCollectorKey

    return ProtectedCollectorKey(
        root=Path(os.environ.get(ROOT_ENV, "")),
        release=scope.release,
        expected_sha256=scope.collector_key_sha256,
    )


def _protected_receipt_verifier(profile):
    key = collector_provider(profile)()
    if type(key) is not bytes or len(key) != 32 or not any(key):
        refuse()
    return ReceiptVerifier({(profile.collector_id, profile.receipt_key_id): key})


@contextmanager
def _open_protected_journal(profile, *, authority_check, verification_only=False):
    with open_protected_runtime(
        profile, authority_check=authority_check, verification_only=verification_only
    ) as app:
        # A controller reads the acknowledged queue without installing an executor's
        # commit consumer. The verification-only process does not need this reader.
        journal = ValidationJournalService(
            app,
            state_reader=QueuedCommitStateReader(
                app, controller_guard=None if verification_only else authority_check
            ),
            receipt_verifier=_protected_receipt_verifier(profile),
            manual_purpose=profile.supervised.purpose if profile.supervised else "publication",
        )
        authority_check()
        yield journal


def supervised_source(journal):
    from app.models.validation_journal import JournalRequest
    from app.validation_journal.maintenance_watch import MaintenanceWatchContext

    scope, check = journal.app.state.supervised_validation
    check()
    actor = journal.runtime.authenticate_actor(scope.source_actor_id)
    with journal.repository.sessions() as session:
        row = journal.repository.lookup(session, scope.workspace_id)
        if row is None or row.task_id != scope.task_id or row.actor_id != actor.actor_id:
            refuse()
        request = JournalRequest(
            expected_plan_hash=scope.execution_plan_hash,
            approval_id=scope.validation_approval_id,
            worker_id=row.worker_id,
            lease_token=MaintenanceWatchContext._original_lease(session, row),
        )
    return actor, request


def with_supervised_source(journal, operation):
    """Pin one physical measurement per supervised process, never transfer authority."""
    selection = getattr(journal.app.state, "supervised_validation", None)
    if selection is None:
        return operation()
    from app.development_validation.evidence import pin_collector_sources

    with pin_collector_sources():
        actor, request = supervised_source(journal)
        return journal.with_queued_source(actor, selection[0].workspace_id, request, operation)


def stage_protected_gate_source(
    profile,
    actor_id,
    workspace_id,
    request,
    journal_id,
    *,
    registry_root,
    enrollment_digest,
    enrollment_id,
    binding,
    authority_check,
    resume_registration_digest=None,
):
    """Stage or recover source for an already-started gate before its assigned service disk and activation exist."""
    if type(profile) is not ProtectedRuntimeProfile:
        refuse()
    registry_root = Path(registry_root)
    _require_local_path(registry_root)
    with _open_protected_journal(profile, authority_check=authority_check) as journal:
        actor = journal.runtime.authenticate_actor(actor_id)
        transfer = NativeValidationTransfer(journal_service=journal, reader=journal.state_reader)
        return stage_native_source(
            transfer,
            actor,
            workspace_id,
            request,
            journal_id,
            storage_root=registry_root / "source-storage",
            registry_root=registry_root,
            enrollment_digest=enrollment_digest,
            enrollment_id=enrollment_id,
            binding=binding,
            authority_check=authority_check,
            resume_registration_digest=resume_registration_digest,
        )


def measure_protected_gate_integrity(
    profile, actor_id, workspace_id, request, journal_id, *, authority_check
):
    """Run the already-started host integrity gate without executing candidate commands."""
    if type(profile) is not ProtectedRuntimeProfile:
        refuse()
    with _open_protected_journal(profile, authority_check=authority_check) as journal:
        return journal.measure_native_integrity(
            journal.runtime.authenticate_actor(actor_id),
            workspace_id,
            request,
            journal_id,
            collector=NativeIntegrityCollector(
                reader=journal.state_reader,
                collector_id=profile.collector_id,
                key_id=profile.receipt_key_id,
                key_provider=collector_provider(profile),
                authority_check=authority_check,
            ),
        )


def _require_local_path(path):
    if (
        not path.is_absolute()
        or path == Path(path.anchor)
        or path.drive.startswith("\\\\")
        or ".." in path.parts
    ):
        refuse()


def _open_runtime(profile, *, verification_only=False):
    from app.main import create_app

    policies = {key: value.model_dump() for key, value in profile.repositories.items()}
    mode = "ro" if verification_only else "rw"
    settings = _ProtectedSettings(
        JARVIS_DATABASE_URL=f"sqlite:///{profile.database.as_uri()}?mode={mode}&uri=true",
        JARVIS_DATA_DIRECTORY=profile.database.parent,
        JARVIS_AUTO_MIGRATE=False,
        JARVIS_SELF_BUILD_ENABLED=True,
        JARVIS_SELF_BUILD_REPOSITORIES_JSON=json.dumps(policies),
        JARVIS_SELF_BUILD_GIT_EXECUTABLE=str(profile.git_executable),
        JARVIS_SELF_BUILD_GIT_SHA256=profile.git_sha256,
        JARVIS_OPERATING_VERIFIER_TRUST_JSON=(
            profile.operating_verifier_trust.model_dump_json()
            if profile.operating_verifier_trust is not None
            else ""
        ),
        JARVIS_REMOTE_CONTROL_ENABLED=True,
        JARVIS_REMOTE_OPERATOR_ID=profile.operator_id,
        JARVIS_REMOTE_OPERATOR_TOKEN=token_urlsafe(48),
        JARVIS_REMOTE_ORIGIN="https://localhost",
    )
    return create_app(
        delay_ms=0,
        recover_interrupted_workflow=False,
        protected_settings=settings,
        receipt_verification_only=verification_only,
    )
