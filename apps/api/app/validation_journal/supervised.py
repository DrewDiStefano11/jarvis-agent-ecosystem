"""One-shot, isolated Windows console for an explicitly approved native validation.

Run from a separately verified, administrator-only installation. No worker, API,
inference, new identities, credential export, policy issuance or unattended boot.
"""

import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from app.core.errors import DomainError
from app.development_validation.evidence import pin_collector_sources
from app.models.development_validation import Digest
from app.models.hyper_v_control import HyperVBinding
from app.models.validation_execution import Identifier
from app.validation_journal.guest_boot import refuse, require_fresh_gate
from app.validation_journal.guest_launcher import (
    _advance_settled_gate,
    _recover_detachment,
    _verify_settlement_off,
    run_enrolled_protected_gate,
)
from app.validation_journal.maintenance_entry import (
    ADMINISTRATORS,
    PROFILE_ENV,
    ROOT_ENV,
    ProtectedRuntimeProfile,
    _configured_profile,
    _open_protected_journal,
    _require_local_path,
    collector_provider,
    open_protected_controller,
    supervised_source,
    with_supervised_source,
)
from app.validation_runner.activation_preflight import evaluate_activation_preflight
from app.validation_runner.collector import NativeIntegrityCollector
from app.validation_runner.guest_backend import PublicationProfile
from app.validation_runner.guest_channel import _object
from app.validation_runner.guest_registry import OfflineVm, _pinned_registry_record
from app.validation_runner.guest_template import seal_template
from app.validation_runner.isolation import provisioning_digest
from app.validation_runner.source_storage import (
    _private_creation,
    _write_new,
    stage_native_source,
    staged_source_delivery,
)
from app.validation_runner.source_transfer import NativeValidationTransfer


def _elevated_owner():
    import ctypes
    from ctypes import wintypes

    from app.validation_runner.worker_pipe import _api, _user_sid

    token = wintypes.HANDLE(-4)
    ptr = ctypes.c_void_p
    info = _api(
        "advapi32",
        "GetTokenInformation",
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_int,
        ptr,
        wintypes.DWORD,
        ptr,
    )
    string = _api("advapi32", "ConvertSidToStringSidW", wintypes.BOOL, ptr, ptr)
    length, elevated = wintypes.DWORD(), wintypes.DWORD()
    if (
        not info(token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(length))
        or elevated.value != 1
    ):
        refuse()
    return _user_sid(token, info, string, length)


def _require_scope(profile):
    if profile.supervised is None or _elevated_owner() != profile.supervised.operator_sid:
        refuse()
    return profile.supervised


@contextmanager
def source_session():
    environment = (os.environ.get(ROOT_ENV), os.environ.get(PROFILE_ENV))

    def current():
        if environment != (os.environ.get(ROOT_ENV), os.environ.get(PROFILE_ENV)):
            refuse()

    with _configured_profile(routine=True) as (root, profile):
        _require_scope(profile)
        with _open_protected_journal(profile, authority_check=current) as journal:
            actor, request = supervised_source(journal)
            yield root, profile, journal, actor, request, current


def _public_record(root, name, pin, model):
    with _pinned_registry_record(root, name, pin) as raw:
        return model.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_object))


def _store_record(root, kind, content, guard):
    """Immutable outputs survive a lost console response. Never replace existing files."""
    from contextlib import ExitStack

    from app.self_build.git_image import pinned_image
    from app.tool_execution.filesystem import open_directory, open_file, read_bytes
    from app.validation_runner.cleanup import private_acl

    data = (
        content
        if type(content) is bytes
        else json.dumps(
            content, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("ascii")
    )
    if (
        kind
        not in {
            "guest-preboot",
            "controller-settled",
            "controller-seal",
            "controller-installation",
            "review",
        }
        or not 0 < len(data) <= 131072
    ):
        refuse()
    pin = sha256(data).hexdigest()
    name = f"{kind}-{pin}.json"
    path = root / name
    guard()
    if not path.exists():
        with _private_creation(ADMINISTRATORS) as (_, create, security, kernel):
            _write_new(path, data, pin, ADMINISTRATORS, create, security, kernel, guard)
    with ExitStack() as stack:
        directory = open_directory(stack, root, internal=True)
        stack.enter_context(pinned_image(path, pin))
        with open_file(directory, name, os.O_RDONLY, internal=True) as fd:
            private_acl(fd, ADMINISTRATORS)
            if read_bytes(fd, 131072) != data:
                refuse()
            guard()
    return pin


def _trial_paths(profile, source_path):
    from re import fullmatch

    from app.development_agent.owner_trial import REPO

    directory = source_path.parent
    repo = profile.repositories.get("jarvis")
    if (
        directory.parent != Path("C:/Jarvis")
        or not fullmatch("Trial-[a-f0-9]{32}", directory.name)
        or source_path.name != "review-scope.json"
        or repo is None
        or profile.database != directory / "data" / "trial.db"
        or Path(repo.primary_root) != directory / "source"
        or Path(repo.worktree_root) != directory / "trees"
        or repo.repository_identity != REPO
        or repo.base_branch != "main"
    ):
        refuse()


def _verify_installed_release(root, profile):
    from contextlib import ExitStack

    from app.development_agent.owner_trial import GIT, Release
    from app.self_build.git_image import pinned_image
    from app.tool_execution.filesystem import (
        open_directory,
        open_file,
        read_bytes,
        windows_directory,
    )
    from app.validation_runner.cleanup import private_acl, private_windows_acl

    scope = profile.supervised
    if profile.git_executable != GIT:
        refuse()
    expected = Release(
        **{key: getattr(scope, key) for key in Release.model_fields if key != "git_sha256"},
        git_sha256=profile.git_sha256,
    )
    path = root / scope.release
    with ExitStack() as stack:
        private_windows_acl(
            stack.enter_context(windows_directory(path, internal=True)), ADMINISTRATORS
        )
        folder = open_directory(stack, path, internal=True)
        with open_file(folder, "release.json", os.O_RDONLY, internal=True) as fd:
            private_acl(fd, ADMINISTRATORS)
            release = Release.model_validate(
                json.loads(read_bytes(fd, 8192).decode("ascii"), object_pairs_hook=_object)
            )
            if expected != release:
                refuse()
        stack.enter_context(pinned_image(GIT, release.git_sha256))


def _bind(args):
    """Enroll one explicit request from the administrator's own isolated console."""
    from app.self_build.git_image import pinned_image
    from app.tool_execution.filesystem import windows_directory
    from app.validation_runner.cleanup import private_windows_acl

    root = Path(os.environ.get(ROOT_ENV, ""))
    _require_local_path(root)
    _require_local_path(args.profile)
    if (
        root != Path(r"C:\Program Files\JarvisValidation-20261212")
        or not sys.stdin.isatty()
        or not sys.stdout.isatty()
        or args.profile.resolve(strict=True) != args.profile
        or not args.profile.is_file()
    ):
        refuse()
    with args.profile.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or sha256(raw).hexdigest() != args.sha256:
        refuse()
    profile = ProtectedRuntimeProfile.model_validate(
        json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    )
    scope = _require_scope(profile)
    if len(profile.repositories) != 1:
        refuse()
    if scope.maintenance_actor_id is not None:
        _trial_paths(profile, args.profile)
    for path in (profile.database, profile.git_executable):
        _require_local_path(path)
    print(json.dumps(profile.model_dump(mode="json"), sort_keys=True, indent=2))
    if (
        input("Bind this manual scope by entering its reviewed file SHA-256 > ").strip()
        != args.sha256
    ):
        refuse()
    with windows_directory(root, internal=True) as handle:
        private_windows_acl(handle, ADMINISTRATORS)
        _verify_installed_release(root, profile)
        _public_record(root, "controller-enrollment-v1.json", scope.enrollment_sha256, OfflineVm)
        guest = _public_record(
            root,
            f"guest-profile-{scope.guest_profile_sha256}.json",
            scope.guest_profile_sha256,
            PublicationProfile,
        )
        if (
            guest.provisioning.image_digest != scope.template_sha256
            or guest.provisioning.execution_authorized
        ):
            refuse()
        with pinned_image(root / "start-enrolled-guest.ps1", scope.start_script_sha256):

            def live():
                _require_scope(profile)
                if Path(os.environ.get(ROOT_ENV, "")) != root:
                    refuse()

            collector_provider(profile)()
            pin = _store_record(root, "controller-installation", raw, live)
    return {"installation": pin, "executionEnabled": False}


_GUEST_GATES = ("backend_ruff", "backend_tests")


def _require_closed_stops(session, scope, snapshot, count):
    """A successor marker by itself cannot prove the previous stop committed."""
    from app.db.models import (
        AgentRuntimeProcessedCommandRow,
        AgentRuntimeRunRow,
        TaskLeaseRow,
        TaskRow,
    )
    from app.validation_journal.owner_run import stop_request

    if scope.maintenance_actor_id is None:
        if scope.purpose == "review":
            refuse()
        return
    if count not in (0, 1, 2) or len(snapshot.steps) < count:
        refuse()
    for index in range(count):
        gate = _GUEST_GATES[index]
        step = snapshot.steps[index]
        stop = scope.maintenance_task_ids[index]
        task = session.get(TaskRow, stop)
        if (
            task is None
            or task.status != "completed"
            or task.original_request != stop_request(scope.task_id, gate)
            or session.get(TaskLeaseRow, stop) is not None
            or step.gate != gate
            or step.state != "measured"
            or step.receipt is None
            or step.receipt.measurement.outcome != "passed"
            or not re.fullmatch(r"validation-stop:[a-f0-9]{64}", task.result or "")
        ):
            refuse()
        pin = task.result.removeprefix("validation-stop:")
        root = Path(os.environ[ROOT_ENV])
        with _pinned_registry_record(root, "controller-settled-" + pin + ".json", pin) as raw:
            record = json.loads(raw, object_pairs_hook=_object)
        if (
            record.get("journal"),
            record.get("gate"),
            record.get("gateCommand"),
            record.get("stopTask"),
        ) != (snapshot.intent.journal_id, gate, step.command_run_id, stop):
            refuse()
        run = session.get(AgentRuntimeRunRow, record["stopRun"])
        if (
            run is None
            or run.task_id != stop
            or run.agent_id != scope.maintenance_actor_id
            or run.state != "succeeded"
        ):
            refuse()
        proof = session.get(AgentRuntimeProcessedCommandRow, (run.run_id, "finish-stop-" + pin))
        if (
            proof is None
            or proof.command_type != "complete_run"
            or proof.verified_actor_id != run.agent_id
        ):
            refuse()


def _require_gate_stop(session, scope, snapshot, task_id):
    """Bind a new or resumed maintenance run to the one active gate."""
    if scope.maintenance_actor_id is None:
        return
    index = len(snapshot.steps) - 1
    if (
        index not in (0, 1)
        or snapshot.steps[index].state != "started"
        or snapshot.steps[index].gate != _GUEST_GATES[index]
        or scope.maintenance_task_ids[index] != task_id
    ):
        refuse()
    _require_closed_stops(session, scope, snapshot, index)


def _prepare(journal, actor, scope, request):
    snapshot = journal.prepare(actor, scope.workspace_id, request)
    if snapshot.intent.owner.approval_id != scope.validation_approval_id:
        refuse()
    if len(snapshot.steps) > 1:
        with journal.repository.sessions() as session:
            _require_closed_stops(session, scope, snapshot, len(snapshot.steps) - 1)
    if not snapshot.steps or snapshot.steps[-1].state == "intended":
        snapshot = journal.begin_next_gate(
            actor,
            scope.workspace_id,
            request,
            snapshot.intent.journal_id,
            expected_snapshot=snapshot,
        )
    return snapshot


def _review_document(transfer, actor, scope, request, snapshot, verdict, guard):
    from app.validation_runner.source_transfer import receive_payload

    if (
        scope.purpose != "review"
        or snapshot.intent.plan.validation.boundary != "iteration"
        or snapshot.digest != verdict.journal_digest
        or not verdict.assessment.ready
        or tuple(s.gate for s in snapshot.steps)
        != ("backend_ruff", "backend_tests", "repository_integrity")
        or any(
            s.receipt is None
            or s.receipt.measurement.outcome != "passed"
            or not s.receipt.measurement.native_observation_digest
            or bool(s.receipt.measurement.guest_binding_digest)
            != (s.gate != "repository_integrity")
            for s in snapshot.steps
        )
        or snapshot.state != "finalized"
        or snapshot.intent.owner.approval_id != scope.validation_approval_id
        or snapshot.intent.plan.execution_plan_hash != scope.execution_plan_hash
    ):
        refuse()
    capsule, payload = transfer.freeze(
        actor, scope.workspace_id, request, snapshot.intent.journal_id
    )
    if capsule.owner != snapshot.intent.owner or capsule.execution_plan != snapshot.intent.plan:
        refuse()
    (change,) = snapshot.intent.plan.code_state.changes
    records = receive_payload(capsule, payload, authority_check=guard)
    (content,) = [raw for path, mode, raw in records if path == change.path and mode == "100644"]
    if not 0 < len(content) <= 16384 or sha256(content).hexdigest() != change.after_hash:
        refuse()
    guard()
    return {
        "purpose": "local_review_only",
        "workspace": scope.workspace_id,
        "task": scope.task_id,
        "queue": scope.queue_id,
        "journal": snapshot.intent.journal_id,
        "journalDigest": snapshot.digest,
        "verdict": verdict.verdict_digest,
        "parent": snapshot.intent.plan.code_state.head_sha,
        "change": change.model_dump(mode="json"),
        "untrustedSourceText": content.decode("utf-8"),
    }


def _review(root, journal, actor, profile, request, snapshot, guard):
    scope = profile.supervised
    args = (actor, scope.workspace_id, request, snapshot.intent.journal_id)
    with journal.repository.sessions() as session:
        _require_closed_stops(session, scope, snapshot, 2)
    if snapshot.state != "finalized":
        if not snapshot.steps or snapshot.steps[-1].gate != "repository_integrity":
            refuse()
        if snapshot.steps[-1].state == "started":
            snapshot = journal.measure_native_integrity(
                *args,
                collector=NativeIntegrityCollector(
                    reader=journal.state_reader,
                    collector_id=profile.collector_id,
                    key_id=profile.receipt_key_id,
                    key_provider=collector_provider(profile),
                    authority_check=guard,
                ),
            )
        snapshot = journal.begin_next_gate(*args, expected_snapshot=snapshot)
        if snapshot.state != "finalized":
            return _summary(snapshot)
    verdict = journal.record_verdict(*args, expected_journal_digest=snapshot.digest)
    answer = _summary(snapshot) | {
        "verdict": verdict.verdict_digest,
        "assessment": verdict.assessment.model_dump(mode="json"),
        "purpose": scope.purpose,
    }
    if scope.purpose == "review" and verdict.assessment.ready:

        def current():
            guard()
            with journal.repository.sessions() as session:
                journal._fence(actor, scope.workspace_id, request, session)

        transfer = NativeValidationTransfer(journal_service=journal, reader=journal.state_reader)
        document = _review_document(transfer, actor, scope, request, snapshot, verdict, guard)
        answer["review"] = _store_record(root, "review", document, current)
    return answer


def _finish_review(journal, scope, journal_id):
    """Pause after the protected review document has been sealed, never publish."""
    from app.agent_runtime.repository import RuntimeExecutionFence
    from app.development_agent import local_review
    from app.models.agent_runtime import RequestPauseCommand
    from app.self_build.commit_recovery_read import _ReviewHandoff
    from app.validation_journal.reducer import fold

    if scope.purpose != "review" or journal.manual_purpose != "review":
        refuse()
    runtime = journal.runtime
    actor = runtime.authenticate_actor(scope.source_actor_id)
    snapshot = journal._final_snapshot(actor, scope.workspace_id, journal_id)
    owner = snapshot.intent.owner
    if (
        owner.task_id != scope.task_id
        or owner.approval_id != scope.validation_approval_id
        or snapshot.intent.plan.execution_plan_hash != scope.execution_plan_hash
    ):
        refuse()
    with journal.repository.sessions() as session:
        _require_closed_stops(session, scope, snapshot, 2)
    proof = local_review._proof(journal, actor, snapshot, scope.queue_id)
    service = journal.app.state.development_executor
    leases = journal.repository.leases

    def read():
        return runtime.read_run_authorized(owner.runtime_run_id, actor)

    run = read()
    if run.state == "running":
        _, request = supervised_source(journal)

        def deliver():

            verdict = journal.read_verdict(actor, scope.workspace_id, journal_id)
            if (
                not verdict.assessment.ready
                or not journal.assess(
                    actor, scope.workspace_id, journal_id, now=datetime.now(UTC)
                ).ready
            ):
                refuse()
            _, check = journal.app.state.supervised_validation
            transfer = NativeValidationTransfer(
                journal_service=journal, reader=journal.state_reader
            )
            data = _review_document(transfer, actor, scope, request, snapshot, verdict, check)
            pin = sha256(
                json.dumps(
                    data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
                ).encode("ascii")
            ).hexdigest()
            with _pinned_registry_record(
                Path(os.environ[ROOT_ENV]), "review-" + pin + ".json", pin
            ):
                with journal.repository.sessions() as session:
                    row = journal.repository.lookup(session, scope.workspace_id)
                    command = journal.state_reader.source_command(actor, row, session)

                def settle(session):
                    check()
                    row, live, plan = journal._fence(
                        actor, scope.workspace_id, request, session, advancing=True
                    )
                    if (
                        plan != snapshot.intent.plan
                        or live.active_attempt_id != owner.attempt_id
                        or live.run_id != owner.runtime_run_id
                        or row.worker_id != owner.worker_id
                        or row.lease_fingerprint != owner.lease_fingerprint
                        or fold(journal._entries(session, owner.task_id, journal_id)) != snapshot
                        or journal._decode_verdict(
                            journal._verdict_event(
                                session, owner.task_id, scope.workspace_id, journal_id
                            ),
                            snapshot,
                        )
                        != verdict
                    ):
                        refuse()
                    _require_closed_stops(session, scope, snapshot, 2)
                    leases.pause_for_review_in_session(
                        session,
                        owner.task_id,
                        owner.worker_id,
                        request.lease_token,
                        "validation:" + journal_id,
                    )
                    leases._add_event(
                        session,
                        local_review.EVENT,
                        local_review.DETAIL,
                        task_id=owner.task_id,
                        worker_id=owner.worker_id,
                        actor_identity_id=actor.actor_id,
                        payload=proof,
                    )

                runtime.handle_authorized(
                    RequestPauseCommand(
                        command_id="local-review-" + scope.queue_id,
                        timestamp=datetime.now(UTC),
                        run_id=owner.runtime_run_id,
                        expected_run_version=run.version,
                        reason_code=local_review.REASON,
                        source_metadata=proof,
                        detail=local_review.DETAIL,
                    ),
                    actor,
                    require_execution_enabled=True,
                    execution_fence=RuntimeExecutionFence(
                        task_id=owner.task_id,
                        worker_id=owner.worker_id,
                        lease_token=request.lease_token,
                    ),
                    commit_guard=settle,
                )
                return _ReviewHandoff(scope.workspace_id, command.command_id, journal_id)

        result = journal.with_queued_source(actor, scope.workspace_id, request, deliver)
        if type(result) is not _ReviewHandoff:
            refuse()
        run = read()
    if run.state == "pause_requested":
        if not run.pause_reason or run.pause_reason.metadata != proof:
            refuse()
        local_review.confirm(
            service, actor, owner.worker_id, scope.workspace_id, run, journal=journal
        )
        run = read()
    if (
        run.state != "paused"
        or not run.pause_reason
        or run.pause_reason.code != local_review.REASON
        or run.pause_reason.metadata != proof
    ):
        refuse()
    task = journal.app.state.repository.get_task_durable(owner.task_id)
    if task.status != "under_review" or task.result != "validation:" + journal_id:
        refuse()
    return {
        "journal": journal_id,
        "task": owner.task_id,
        "state": task.status,
        "runtime": "paused",
        "published": False,
    }


def _finish(args):
    with pin_collector_sources(), _configured_profile(routine=True) as (root, profile):
        scope = _require_scope(profile)

        def current():
            if Path(os.environ.get(ROOT_ENV, "")) != root or _require_scope(profile) != scope:
                refuse()

        with _open_protected_journal(profile, authority_check=current) as journal:
            return _finish_review(journal, scope, args.journal)


def _stage(args):
    with (
        pin_collector_sources(),
        source_session() as (root, profile, journal, actor, request, guard),
    ):
        return journal.with_queued_source(
            actor,
            profile.supervised.workspace_id,
            request,
            lambda: _staged(args, root, profile, journal, actor, request, guard),
        )


def _staged(args, root, profile, journal, actor, request, guard):
    scope = profile.supervised
    enrolled = _public_record(
        root, "controller-enrollment-v1.json", scope.enrollment_sha256, OfflineVm
    )
    guest = _public_record(
        root,
        f"guest-profile-{scope.guest_profile_sha256}.json",
        scope.guest_profile_sha256,
        PublicationProfile,
    )
    if (
        guest.provisioning.execution_authorized
        or guest.provisioning.image_digest != scope.template_sha256
    ):
        refuse()
    binding = HyperVBinding(
        host_identity=f"windows-{enrolled.hostMachineGuid}",
        host_machine_guid=enrolled.hostMachineGuid,
        vm_id=enrolled.vmId,
        ownership_digest=enrolled.ownershipDigest,
        provisioning_digest=provisioning_digest(guest.provisioning),
        capsule_digest="0" * 64,  # Replaced by stage_native_source after freezing.
    )
    snapshot = _prepare(journal, actor, scope, request)
    if args.action == "verdict":
        return _review(root, journal, actor, profile, request, snapshot, guard)
    if (
        snapshot.state == "finalized"
        or snapshot.steps[-1].state != "started"
        or snapshot.steps[-1].gate == "repository_integrity"
    ):
        refuse()
    latest = require_fresh_gate(snapshot)
    journal_id = snapshot.intent.journal_id
    staged, intent = stage_native_source(
        NativeValidationTransfer(journal_service=journal, reader=journal.state_reader),
        actor,
        scope.workspace_id,
        request,
        journal_id,
        storage_root=root / "source-storage",
        registry_root=root,
        enrollment_digest=scope.enrollment_sha256,
        enrollment_id=enrolled.enrollmentId,
        binding=binding,
        authority_check=guard,
        resume_registration_digest=args.storage,
        expected_snapshot_digest=snapshot.digest,
    )
    delivery = staged_source_delivery(
        journal, actor, scope.workspace_id, request, journal_id, root, staged, guard
    )

    def exact():
        return delivery.preboot_bundle(
            intent,
            staged.capsule,
            profile=guest,
            enrollment_id=enrolled.enrollmentId,
            command_key_id=scope.command_key_id,
            observation_key_id=scope.observation_key_id,
            authority_check=guard,
            expected_snapshot_digest=snapshot.digest,
            unclaimed_only=True,
        )

    bundle = exact()
    pin = sha256(bundle).hexdigest()

    def recheck():
        require_fresh_gate(snapshot)
        if exact() != bundle:
            refuse()

    result = _summary(snapshot) | {
        "gateAdmissionBeforeMs": int(latest.timestamp() * 1000),
        "gateAdmissionBeforeUtc": latest.isoformat(),
        "storage": staged.registration_digest,
        "attachment": intent.effect_id,
        "enrollment": enrolled.enrollmentId,
        "bundle": pin,
        "source": staged.image_digest,
        "bytes": staged.image_byte_count,
    }
    if args.action == "stage":
        if _store_record(root, "guest-preboot", bundle, recheck) != pin:
            refuse()
        if not args.seal:
            return result
        # Retain the recovery pins even if creating the sealed copy is interrupted.
        # This is the same authorized preboot payload, still under the original
        # physical read locks and the live journal fence. No VM operation here.
        print(json.dumps({"staged": result}, sort_keys=True), flush=True)
    elif args.action != "seal" or args.bundle != pin:
        refuse()
    recheck()
    layout_pin, sealed = seal_template(root, scope, bundle, collector_provider(profile), recheck)
    record = result | {
        "partition": sealed.sha256,
        "partitionBytes": sealed.byte_count,
        "layout": layout_pin,
        "templateLayout": scope.template_layout_sha256,
        "installation": os.environ[PROFILE_ENV],
        "release": scope.release,
    }
    seal_pin = _store_record(root, "controller-seal", record, recheck)
    return record | {"seal": seal_pin}


def _summary(snapshot):
    return {
        "journal": snapshot.intent.journal_id,
        "digest": snapshot.digest,
        "state": snapshot.state,
        "steps": [
            {
                "gate": s.gate,
                "state": s.state,
                "outcome": s.receipt.measurement.outcome if s.receipt else None,
            }
            for s in snapshot.steps
        ],
    }


def _preflight(root, profile, context, args):
    fence, intent, capsule = context.open_prepared_gate(
        args.attachment, args.stop_approval, recover_attachment=args.recover_attachment
    )
    binding = intent.registration.binding

    def inspect_only(target, operation):
        context.authority_check()
        if target != binding or operation != "inspect":
            refuse()

    def approval():
        with context.containment.leases._write() as session:
            plan, history = context.containment._acknowledged(
                fence.actor, fence.request, fence.approval, session
            )
            context.containment.require_stop_window(
                session,
                profile.operator_id,
                fence.actor.actor_id,
                profile.supervised.task_id,
                fence.request.task_id,
                plan.deadline,
            )
            return (
                plan.source.registration == intent.registration
                and len(history) == 1
                and history[0].kind == "intent"
            )

    def source():
        with fence.delivery._started_scope(
            intent,
            capsule,
            preboot=True,
            recover_attachment=args.recover_attachment,
            unclaimed_only=not args.recover_attachment,
        ) as (session, snapshot, _, _):
            require_fresh_gate(snapshot)
            _require_gate_stop(session, profile.supervised, snapshot, fence.request.task_id)
            return capsule.capsule_digest == intent.capsule_digest

    report = evaluate_activation_preflight(
        registry_root=root,
        enrollment_digest=profile.enrollment_digest,
        activation_digest=profile.activation_digest,
        enrollment_id=profile.enrollment_id,
        binding=binding,
        start_script_digest=profile.supervised.start_script_sha256,
        storage_digest=profile.storage_digest,
        maintenance_profile_digest=os.environ[PROFILE_ENV],
        expected_registration_id=profile.registration_id,
        expected_journal_id=intent.validation_journal_id,
        vm_inspect=lambda: context.containment._adapter(inspect_only).inspect(binding),
        approval_probe=approval,
        source_probe=source,
        authority_check=context.authority_check,
    )
    if not report.ready:
        print(json.dumps(report.to_dict()))
        refuse()
    return fence, intent, capsule


def _start_maintenance(context, profile, task_id):
    """Use the previously enrolled stop actor for this exact task and gate."""
    from app.validation_journal import owner_run
    from app.validation_journal.reducer import fold

    scope = profile.supervised
    service = context.containment
    if not scope.maintenance_actor_id or not scope.maintenance_task_ids:
        refuse()
    actor = service.runtime.authenticate_actor(scope.maintenance_actor_id)
    with service.leases._write() as session:
        service.leases._require_execution_enabled(session)
        source, original, plan = service._source(session, context.registration_id)
        owner = source.registration.owner
        if (owner.task_id, owner.approval_id, owner.workspace_id, original, plan) != (
            scope.task_id,
            scope.validation_approval_id,
            scope.workspace_id,
            scope.source_actor_id,
            scope.execution_plan_hash,
        ):
            refuse()
        snapshot = fold(service.journal._entries(session, owner.task_id, source.journal_id))
        require_fresh_gate(snapshot)
        gate = snapshot.steps[-1].gate
        _require_gate_stop(session, scope, snapshot, task_id)
        service._permission(actor.actor_id, owner.task_id, session)
        service._permission(profile.operator_id, owner.task_id, session)
        service.require_stop_window(
            session,
            profile.operator_id,
            actor.actor_id,
            owner.task_id,
            task_id,
            datetime.now(UTC) + timedelta(seconds=300),
        )
    task = service.app.state.repository.get_task_durable(task_id)
    if task.request != owner_run.stop_request(scope.task_id, gate):
        refuse()
    context.authority_check()
    claimed = owner_run.claim(service.runtime, service.leases, actor, task, maintenance=True)
    owner_run.start(service.runtime, actor, claimed)
    print(json.dumps({"maintenanceRun": claimed.run_id, "task": task.id, "gate": gate}), flush=True)
    return claimed.run_id


def _arm(args):
    """The enrolled owner confirms a separate running maintenance actor's exact plan."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        refuse()
    from app.validation_journal.guest_launcher import prepare_supervised_monitor

    with open_protected_controller() as (root, profile, context):
        _require_scope(profile)
        if not args.run_attachment:
            return _approve_maintenance(args, root, profile, context)
        with prepare_supervised_monitor() as standby:

            def armed_run():
                standby.wait()
                return _approve_maintenance(args, root, profile, context)

            return with_supervised_source(context.containment.journal, armed_run)


def _approve_maintenance(args, root, profile, context):
    from app.db.models import AgentRuntimeRunRow, TaskLeaseRow
    from app.models.validation_cleanup import MaintenanceRequest

    scope = _require_scope(profile)
    service = context.containment
    run_id = args.maintenance_run
    if args.begin_task:
        run_id = _start_maintenance(context, profile, args.begin_task)
    with service.leases._write() as db:
        run = db.get(AgentRuntimeRunRow, run_id)
        if (
            run is None
            or run.agent_id in (scope.source_actor_id, profile.operator_id)
            or (
                scope.maintenance_actor_id
                and (
                    run.agent_id != scope.maintenance_actor_id
                    or run.task_id not in scope.maintenance_task_ids
                )
            )
        ):
            refuse()
        lease = db.get(TaskLeaseRow, run.task_id)
        if lease is None:
            refuse()
        request = MaintenanceRequest(
            task_id=run.task_id,
            run_id=run.run_id,
            worker_id=lease.worker_id,
            lease_token=lease.lease_token,
        )
        actor_id = run.agent_id
    actor = service.runtime.authenticate_actor(actor_id)
    plan = service.preview(actor, context.registration_id, request)
    owner = plan.source.registration.owner
    if (
        owner.task_id,
        owner.workspace_id,
        owner.approval_id,
        plan.execution_plan_hash,
        plan.source_actor_id,
    ) != (
        scope.task_id,
        scope.workspace_id,
        scope.validation_approval_id,
        scope.execution_plan_hash,
        scope.source_actor_id,
    ):
        refuse()
    with service.leases._write() as db:
        if scope.maintenance_actor_id is not None:
            from app.validation_journal.reducer import fold

            snapshot = fold(service.journal._entries(db, scope.task_id, plan.source.journal_id))
            require_fresh_gate(snapshot)
            _require_gate_stop(db, scope, snapshot, request.task_id)
        service.require_stop_window(
            db, profile.operator_id, actor_id, scope.task_id, request.task_id, plan.deadline
        )
    print(json.dumps(plan.model_dump(mode="json"), sort_keys=True, indent=2))
    if args.run_attachment:
        print(
            json.dumps(
                {
                    "operation": "run one supervised gate with mandatory stop",
                    "attachment": args.run_attachment,
                    "plan": scope.execution_plan_hash,
                    "maintenance": os.environ[PROFILE_ENV],
                }
            )
        )
        expected = "run " + plan.plan_hash
    else:
        expected = "stop " + plan.plan_hash
    if input(f"Confirm {expected} > ").strip() != expected:
        refuse()
    context.authority_check()
    operator = service.runtime.authenticate_actor(profile.operator_id)
    approved = service.approve(operator, actor, context.registration_id, request, plan.plan_hash)
    service.prepare(actor, request, approved.approval_id)
    armed = {"stopApproval": approved.approval_id, "deadline": plan.deadline.isoformat()}
    if not args.run_attachment:
        return armed
    print(json.dumps(armed), flush=True)
    return armed | _execute(
        argparse.Namespace(
            action="run",
            attachment=args.run_attachment,
            stop_approval=approved.approval_id,
            recover_attachment=False,
            recover_detachment=False,
        ),
        root,
        profile,
        context,
    )


def _settle(args, root, profile, context):
    fence, intent = context.open_settled_gate(args.attachment, args.stop_approval)
    measured = fence.recover_measurement(intent, allow_started_successor=True)
    if args.recover_detachment:
        _recover_detachment(context, fence, intent, measured)
    fence.delivery.require_detached(intent)
    _verify_settlement_off(fence, intent)
    last = measured.steps[-1]
    if last.state == "measured" and last.receipt.measurement.outcome != "passed":
        successor = measured
    else:
        successor = _advance_settled_gate(fence, intent, measured)
    # Only a verified, stopped, detached attempt can release this service disk.
    record = {
        "maintenance": os.environ[PROFILE_ENV],
        "activation": profile.activation_digest,
        "storage": profile.storage_digest,
        "attachment": intent.effect_id,
        "stopApproval": args.stop_approval,
        "journal": intent.validation_journal_id,
        "snapshot": successor.digest,
    }
    if profile.supervised.maintenance_actor_id:
        # On replay the journal may already hold the started successor.
        step = last if last.state == "measured" else measured.steps[-2]
        record.update(
            gate=step.gate,
            gateCommand=step.command_run_id,
            stopTask=fence.request.task_id,
            stopRun=fence.request.run_id,
        )
    pin = _store_record(root, "controller-settled", record, fence.guard)
    result = _summary(successor) | {"settlement": pin}
    if profile.supervised.maintenance_actor_id:
        print(json.dumps({"settlement": pin}), flush=True)
        result.update(_close_stop(root, profile, context, pin))
    return result


def _close_stop(root, profile, context, pin):
    from app.validation_journal.owner_run import finish_stop

    with _pinned_registry_record(root, "controller-settled-" + pin + ".json", pin) as raw:
        record = json.loads(raw, object_pairs_hook=_object)
        if (
            record["maintenance"] != os.environ[PROFILE_ENV]
            or record["activation"] != profile.activation_digest
            or record["storage"] != profile.storage_digest
        ):
            refuse()
        return {"completedStopTask": finish_stop(context, profile, record, pin)}


def _execute(args, root, profile, context):
    scope = _require_scope(profile)
    if args.action == "advance":
        return _settle(args, root, profile, context)
    fence, attachment, capsule = _preflight(root, profile, context, args)
    if args.action == "inspect":
        return {"preflight": "ready", "booted": False}
    run_enrolled_protected_gate(
        fence,
        context,
        attachment.registration,
        capsule,
        registry_root=root,
        enrollment_digest=profile.enrollment_digest,
        image_digest=attachment.image_digest,
        image_byte_count=attachment.image_byte_count,
        release=scope.release,
        command_key_id=scope.command_key_id,
        observation_key_id=scope.observation_key_id,
        start_script_digest=scope.start_script_sha256,
        boundary_check=None,
        collector_id=profile.collector_id,
        receipt_key_id=profile.receipt_key_id,
        receipt_key_provider=collector_provider(profile),
        attachment=attachment,
        recover_attachment=args.recover_attachment,
    )
    return _settle(args, root, profile, context)


def _confirm_launch(args, profile):
    """A stop approval by itself is never an instruction to boot."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        refuse()
    from app.development_validation.planner import digest

    action = {
        "operation": "run one supervised gate with mandatory stop",
        "maintenance": os.environ[PROFILE_ENV],
        "activation": profile.activation_digest,
        "plan": profile.supervised.execution_plan_hash,
        "attachment": args.attachment,
        "stopApproval": args.stop_approval,
        "recoverAttachment": args.recover_attachment,
    }
    print(json.dumps(action, sort_keys=True, indent=2))
    expected = "run " + digest(action)
    if input(f"Confirm {expected} > ").strip() != expected:
        refuse()


def _gate(args):
    if args.action == "arm":
        return _arm(args)
    with open_protected_controller() as (root, profile, context):
        _require_scope(profile)
        if args.action == "close-stop":
            return _close_stop(root, profile, context, args.settlement)
        if args.action == "run":
            _confirm_launch(args, profile)
        return with_supervised_source(
            context.containment.journal,
            lambda: _execute(args, root, profile, context),
        )


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    pin = TypeAdapter(Digest).validate_python
    identifier = TypeAdapter(Identifier).validate_python
    bind = modes.add_parser("bind")
    bind.add_argument("--profile", type=Path, required=True)
    bind.add_argument("--sha256", type=pin, required=True)
    stage = modes.add_parser("stage")
    stage.add_argument("--storage", type=pin)
    stage.add_argument(
        "--seal", action="store_true", help="Also prepare the protected offline partition."
    )
    seal = modes.add_parser("seal")
    for key in ("storage", "bundle"):
        seal.add_argument("--" + key, type=pin, required=True)
    modes.add_parser("verdict")
    modes.add_parser("close-stop").add_argument("--settlement", type=pin, required=True)
    modes.add_parser("finish").add_argument("--journal", type=identifier, required=True)
    arm = modes.add_parser("arm")
    planned = arm.add_mutually_exclusive_group(required=True)
    planned.add_argument("--maintenance-run", type=identifier)
    planned.add_argument("--begin-task", type=identifier)
    arm.add_argument("--run-attachment", type=identifier)
    for mode in ("inspect", "run", "advance"):
        gate = modes.add_parser(mode)
        gate.set_defaults(recover_attachment=False, recover_detachment=False)
        if mode in {"inspect", "run"}:
            gate.add_argument("--recover-attachment", action="store_true")
        if mode == "advance":
            gate.add_argument("--recover-detachment", action="store_true")
        gate.add_argument("--attachment", type=identifier, required=True)
        gate.add_argument("--stop-approval", type=identifier, required=True)
    return cli


def main():
    args = parser().parse_args()
    try:
        if os.name != "nt" or not sys.flags.isolated:
            refuse()
        if args.action == "bind":
            result = _bind(args)
        elif args.action == "finish":
            result = _finish(args)
        elif args.action in {"stage", "seal", "verdict"}:
            result = _stage(args)
        else:
            result = _gate(args)
        print(json.dumps(result, sort_keys=True))
        if "assessment" in result and not result["assessment"]["ready"]:
            return 2
        if any(step["outcome"] not in (None, "passed") for step in result.get("steps", ())):
            return 2
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "error": exc.code
                    if isinstance(exc, DomainError)
                    else "PROTECTED_OPERATION_FAILED"
                }
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
