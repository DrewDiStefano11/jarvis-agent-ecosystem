"""One interactive local acceptance exercise in a fresh, private disposable database.

Run only as the enrolled desktop user, without elevation. There is no listener,
worker loop, provider fallback, shell, guest launch, commit consumer or publisher.
"""

import argparse
import asyncio
import json
import os
import sys
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

from pydantic import Field, TypeAdapter

from app.agent_runtime.authorization import RUNTIME_PERMISSION_KEYS
from app.autonomous_worker.provisioning import _find_permission
from app.core.errors import DomainError
from app.development_agent.native_queue import enqueue, preview_commit
from app.development_agent.source_validation_approval import (
    approve_queued_source_validation,
    preview_queued_source_validation,
)
from app.goals.service import prepare_goal, save_goal
from app.models.development_agent import ContextSelection, DevelopmentProposal
from app.models.development_dispatch import DevelopmentLimits
from app.models.development_native import QueueDevelopmentCommit
from app.models.development_validation import Contract, Digest
from app.models.git_commit import CommitMetadata, CommitPerson
from app.models.git_commit_authorization import (
    ApproveCommitInspection,
    ApproveNativeCommitPreparation,
    CommitSelection,
    PrepareNativeCommitRequest,
    PreviewCommitPreparation,
)
from app.models.git_execution import (
    ApproveNativeCommitPlan,
    ExecuteNativeCommit,
    PreviewNativeCommit,
)
from app.models.git_inspection import ApproveRepositoryInspection, InspectRepositoryRequest
from app.models.goals import CreateGoalRequest
from app.models.identity import AssignPermissionRequest, CreateAgentRequest, CreatePermissionRequest
from app.models.self_build import ApproveWorkspaceRequest, ReserveWorkspaceRequest, WorkspaceIntent
from app.models.source_mutation import ApplySourceMutation, ApproveSourceMutation
from app.models.source_validation_approval import (
    ApproveQueuedSourceValidation,
    QueuedSourceValidation,
)
from app.models.workspace_creation import ApproveWorkspaceCreation, CreateWorkspaceRequest
from app.self_build.creation_admission import AdmittedWorkspaceCreationService
from app.self_build.policy import RepositoryPolicy, digest
from app.validation_journal import owner_run
from app.validation_journal.containment import MAINTENANCE_PERMISSION
from app.validation_journal.maintenance_entry import ProtectedRuntimeProfile, SupervisedValidation
from app.validation_runner.guest_channel import _object

SUBJECT = "apps/api/app/validation_runner/guest_image_slots.py"
TEST = "apps/api/tests/test_guest_slot_boundaries.py"
GOAL = (
    "Add one pytest regression for validate_slots. Prove the layout at 4096, 8192 and "
    "12288 is valid first. Then make only the last two offsets equal and verify rejection. "
    "Use a 16384-byte image for both calls. Preserve existing files."
)
CRITERIA = (
    "Add only apps/api/tests/test_guest_slot_boundaries.py with before_digest null.",
    "Copy this exact prefix including blank lines, indentation and the valid fixture:\n"
    "import pytest\n\n"
    "from app.validation_runner.guest_image_slots import validate_slots\n\n\n"
    "def test_distinct_credential_blocks():\n"
    '    offsets = {"boot.key": 4096, "command.key": 8192, "observation.key": 12288}\n',
    "Complete the function in four more lines. Call validate_slots on the valid fixture. "
    "Change only observation.key in place. Check the second call with pytest.raises(ValueError).",
    "End the text with a newline after the final statement. Use double quotes and Ruff "
    "formatting. No comments, docstrings or additional actions.",
)
GIT = Path("C:/Program Files/Git/mingw64/bin/git.exe")
REPO = "github.com/drewdistefano11/jarvis-agent-ecosystem"
MODEL = "qwen3.5:4b"
ENDPOINT = "http://127.0.0.1:11434"
WINDOW = 3600
SOURCE = {
    "self_build.workspace": "workspace",
    "self_build.git.inspect": "git_inspect",
    "self_build.workspace.materialize": "materialize",
    "self_build.workspace.source_edit": "source_edit",
    "self_build.git.commit.prepare": "commit_prepare",
    "self_build.git.commit.create": "commit_create",
}
RUNTIME = {key: key.split(".")[1] for key in sorted(set(RUNTIME_PERMISSION_KEYS.values()))}
MAINTENANCE = {MAINTENANCE_PERMISSION: "stop_owned_validation_vm"}


class Release(Contract):
    operator_sid: str = Field(pattern=r"^S-1-5-21-[0-9]+-[0-9]+-[0-9]+-[0-9]+$")
    release: str = Field(pattern=r"^release-[a-f0-9]{40}$")
    git_sha256: Digest
    guest_profile_sha256: Digest
    template_sha256: Digest
    template_layout_sha256: Digest
    collector_key_sha256: Digest
    enrollment_sha256: Digest
    start_script_sha256: Digest


def require(ok):
    if not ok:
        raise DomainError(
            "OWNER_TRIAL_REFUSED", "The owner exercise requires its original scope.", 409
        )


class ConfirmationDeclined(DomainError):
    def __init__(self):
        super().__init__("OWNER_TRIAL_REFUSED", "The operator declined the current operation.", 409)


def consent(operation, value, pin=None):
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    expected = pin or digest(value)
    text = json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2)
    require(sys.stdin.isatty() and sys.stdout.isatty() and '"lease_token"' not in text)
    print(text)
    approval = f"approve {expected}"
    while True:
        print(f"\nCurrent operation: {operation}\nApproval input: {approval}")
        try:
            response = input(f"Approve {operation}, or type decline > ").strip()
        except (EOFError, KeyboardInterrupt):
            raise ConfirmationDeclined() from None
        if response == approval:
            return
        if response == "decline":
            raise ConfirmationDeclined()
        if response:
            print(
                "Input did not match this operation. Copy its full approval line after the label."
            )
        else:
            print("No approval entered. The same operation is still waiting.")


def _identity(app, key, role, brief):
    service = app.state.identity_service
    row = service.create_agent(
        CreateAgentRequest(stable_key=key, display_name=brief, agent_type=role)
    )
    return service.transition(row.id, "active").id


def _grants(app, identity, entries, resource, until, owner, *, kind="task"):
    service = app.state.identity_service
    for name, action in entries.items():
        permission = _find_permission(service, name)
        if permission is None:
            permission = service.create_definition(
                "permission",
                CreatePermissionRequest(
                    stable_key=name, display_name=name, resource_type=kind, action=action
                ),
            )
        require(
            permission.action == action
            and permission.resource_type == kind
            and permission.is_enabled
        )
        service.assign_permission(
            identity,
            AssignPermissionRequest(
                permission_id=permission.id,
                resource_type=kind,
                resource_id=resource,
                effect="allow",
                expires_at=until,
                assigned_by=owner,
                reason="Interactive owner approval for a disposable validation exercise",
            ),
        )


async def enroll(app, release, repository, base, coding):
    """Only called for a new empty database in the desktop console."""
    until = datetime.now(UTC) + timedelta(seconds=WINDOW)
    goals = [prepare_goal(CreateGoalRequest(request=GOAL))]
    for gate in ("backend_ruff", "backend_tests"):
        goals.append(
            prepare_goal(CreateGoalRequest(request=owner_run.stop_request(goals[0][1].id, gate)))
        )
    scope = {
        "release": release.model_dump(mode="json"),
        "repository": repository.model_dump(mode="json"),
        "base": base,
        "model": MODEL,
        "profile": coding,
        "endpoint": ENDPOINT,
        "requests": 1,
        "tasks": {task.id: task.request for _, task in goals},
        "expires": until.isoformat(),
        "operator": {
            "source": ["runtime.read", "runtime.execute", *SOURCE, *MAINTENANCE],
            "administration": {
                "remote.control": "remote_control",
                "system.control": "system_control",
            },
        },
        "sourceWorker": {"task": goals[0][1].id, "rights": [*RUNTIME, *SOURCE]},
        "stopWorker": {
            "tasks": [task.id for _, task in goals[1:]],
            "runtime": list(RUNTIME),
            "sourceOnly": list(MAINTENANCE),
        },
        "output": "manual review only",
        "additionalSpendingCents": 0,
    }
    consent("enroll three isolated identities and submit these tasks", scope)
    require(datetime.now(UTC) < until)
    owner = _identity(
        app, "owner-review", "reviewer", "Interactive Windows owner " + release.operator_sid
    )
    source = _identity(app, "owner-source", "worker", "One local proposal")
    stop = _identity(app, "owner-stop", "monitor", "Bounded validation containment")
    task_id = goals[0][1].id
    for goal, task in goals:
        await save_goal(app.state.broker, goal, task, None, actor_id=owner)
    _grants(
        app,
        owner,
        {"remote.control": "control"},
        "remote_control",
        until,
        owner,
        kind="administrative_function",
    )
    _grants(
        app,
        owner,
        {"system.control": "system_control"},
        "system_control",
        until,
        owner,
        kind="administrative_function",
    )
    _grants(
        app,
        owner,
        {"runtime.read": "read", "runtime.execute": "execute", **SOURCE, **MAINTENANCE},
        task_id,
        until,
        owner,
    )
    _grants(app, source, RUNTIME | SOURCE, task_id, until, owner)
    _grants(app, stop, MAINTENANCE, task_id, until, owner)
    for _, task in goals[1:]:
        _grants(app, stop, RUNTIME, task.id, until, owner)
    return owner, source, stop, tuple(task.id for _, task in goals)


def workspace(app, actor, operator, run, base):
    runtime = app.state.agent_runtime_service
    service = app.state.self_build_workspace_service
    intent = WorkspaceIntent(repository_id="jarvis", runtime_run_id=run.run_id, base_sha=base)
    plan = service.preview(actor, intent)
    consent("reserve the disposable workspace", plan, plan.plan_hash)
    approved = service.approve(
        operator,
        ApproveWorkspaceRequest(
            **intent.model_dump(), expected_plan_hash=plan.plan_hash, valid_for_seconds=WINDOW
        ),
    )
    reservation = service.reserve(
        actor,
        ReserveWorkspaceRequest(
            **intent.model_dump(),
            expected_plan_hash=plan.plan_hash,
            approval_id=approved.approval_id,
            **run.proof(),
        ),
    )
    workspace_id = reservation.workspace_id
    git = app.state.self_build_git_service
    plan = git.preview(actor, workspace_id)
    consent("inspect registered Git metadata", plan, plan.plan_hash)
    approved = git.approve(
        operator,
        ApproveRepositoryInspection(
            workspace_id=workspace_id, expected_plan_hash=plan.plan_hash, valid_for_seconds=WINDOW
        ),
    )
    result = git.inspect(
        actor,
        workspace_id,
        InspectRepositoryRequest(
            expected_plan_hash=plan.plan_hash, approval_id=approved.approval_id, **run.proof()
        ),
    )
    require(
        result.observation.base_matches_origin_tracking_ref and result.observation.base_sha == base
    )
    owner_run.start(runtime, actor, run)
    service = AdmittedWorkspaceCreationService(app, checkpoint_interval="group_32")
    plan = service.preview(actor, workspace_id, result.inspection_id)
    consent("materialize the exact source tree", plan, plan.plan_hash)
    approved = service.approve(
        operator,
        ApproveWorkspaceCreation(
            workspace_id=workspace_id,
            inspection_id=result.inspection_id,
            expected_plan_hash=plan.plan_hash,
            valid_for_seconds=WINDOW,
        ),
    )
    authority = CreateWorkspaceRequest(
        inspection_id=result.inspection_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=approved.approval_id,
        **run.proof(),
    )
    service.create(actor, workspace_id, authority)
    return workspace_id, authority


async def propose(app, actor, operator, workspace_id, authority, coding):
    from app.self_improvement.schedule import resources_available

    service = app.state.development_executor
    selection = ContextSelection(paths=(SUBJECT, TEST))
    limits = DevelopmentLimits(
        provider="ollama",
        model=MODEL,
        local_endpoint=ENDPOINT,
        coding_profile_sha256=coding,
        completion_criteria=CRITERIA,
        final_lf_for_new_file=TEST,
        queued_for_worker=True,
        maximum_dispatches=1,
        maximum_reserved_output_tokens=1024,
        output_tokens_per_dispatch=1024,
        maximum_seconds=WINDOW,
    )
    args = (actor, workspace_id, authority, selection, limits)
    plan = service.dispatches.preview(*args)
    consent("admit one loopback request", plan, plan.plan_hash)
    require(resources_available(app.state.settings.data_directory))
    service.dispatches.admit(operator, *args, plan.plan_hash)
    result = await service.execute(*args[:-1], "owner-validation-trial")
    require(result.state == "awaiting_source_approval")
    record, editing = service.dispatches.editing(actor, workspace_id, authority, result.dispatch_id)
    proposal = DevelopmentProposal.model_validate_json(record.response.content)
    require(
        len(proposal.files) == 1
        and proposal.files[0].path == TEST
        and proposal.files[0].operation == "add"
        and 0 < len(proposal.files[0].text.encode()) <= 16384
    )
    (change,) = editing.plan.source_plan.changes
    require(
        change.path == TEST
        and change.operation == "add"
        and change.after.byte_count <= 16384
        and change.after.text.endswith("\n")
        and change.after.text in (proposal.files[0].text, proposal.files[0].text + "\n")
    )
    mutation_plan = service.mutations.preview(actor, result.editing_record_id)
    consent(
        "apply only the reviewed test to the disposable workspace",
        {
            "untrustedProposal": proposal.model_dump(mode="json"),
            "exactSourceForApproval": change.model_dump(mode="json"),
            "edit": editing.plan.plan_hash,
            "nativeMutation": mutation_plan.model_dump(mode="json"),
        },
        mutation_plan.plan_hash,
    )
    approved = service.mutations.approve(
        operator,
        ApproveSourceMutation(
            editing_record_id=result.editing_record_id,
            expected_plan_hash=mutation_plan.plan_hash,
            valid_for_seconds=WINDOW,
        ),
    )
    request = ApplySourceMutation(
        editing_record_id=result.editing_record_id,
        expected_plan_hash=mutation_plan.plan_hash,
        approval_id=approved.approval_id,
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
    )
    service.apply_approved(actor, workspace_id, authority, result.dispatch_id, request)
    return result, request


def review(app, actor, operator, workspace_id, authority, result, mutation):
    service = app.state.development_executor
    prep = app.state.self_build_commit_service
    person = CommitPerson(
        name="Local validation owner",
        email="owner@example.invalid",
        timestamp=int(datetime.now(UTC).timestamp()),
        timezone="+0000",
    )
    selection = CommitSelection(
        source_edit_record_id=result.editing_record_id,
        selection=(TEST,),
        metadata=CommitMetadata(
            author=person, committer=person, message="Test guest credential slot boundaries\n"
        ),
    )
    plan = prep.inspection_plan(actor, workspace_id, selection)
    consent("inspect the exact test change", plan, plan.plan_hash)
    inspection = prep.approve_inspection(
        operator,
        ApproveCommitInspection(
            **selection.model_dump(),
            workspace_id=workspace_id,
            expected_plan_hash=plan.plan_hash,
            valid_for_seconds=WINDOW,
        ),
    )
    preview = PreviewCommitPreparation(
        **selection.model_dump(),
        inspection_approval_id=inspection.approval_id,
        expected_inspection_plan_hash=plan.plan_hash,
    )
    plan = prep.preview(actor, workspace_id, preview)
    consent("prepare the local candidate", plan, plan.plan_hash)
    approved = prep.approve(
        operator,
        ApproveNativeCommitPreparation(
            **preview.model_dump(),
            workspace_id=workspace_id,
            expected_plan_hash=plan.plan_hash,
            valid_for_seconds=WINDOW,
        ),
    )
    proof = dict(worker_id=authority.worker_id, lease_token=authority.lease_token)
    request = PrepareNativeCommitRequest(
        **preview.model_dump(),
        command_id="trial-prepare",
        expected_plan_hash=plan.plan_hash,
        approval_id=approved.approval_id,
        **proof,
    )
    service.prepare_commit(actor, workspace_id, authority, result.dispatch_id, mutation, request)
    native = app.state.self_build_native_commit_service
    intent = PreviewNativeCommit(
        preparation_command_id=request.command_id,
        inspection_approval_id=request.inspection_approval_id,
        expected_inspection_plan_hash=request.expected_inspection_plan_hash,
    )
    plan = native.preview(actor, workspace_id, intent)
    consent(
        "approve local commit intent subject to full publication validation", plan, plan.plan_hash
    )
    approved = native.approve(
        operator,
        ApproveNativeCommitPlan(
            **intent.model_dump(),
            expected_plan_hash=plan.plan_hash,
            workspace_id=workspace_id,
            valid_for_seconds=WINDOW,
        ),
    )
    execution = ExecuteNativeCommit(
        **intent.model_dump(),
        command_id="trial-candidate",
        expected_plan_hash=plan.plan_hash,
        approval_id=approved.approval_id,
        **proof,
    )
    selected = preview_commit(
        service, actor, workspace_id, authority, result.dispatch_id, execution
    )
    body = QueueDevelopmentCommit(
        authority=authority,
        execution_actor_id=actor.actor_id,
        execution=execution,
        validation_journal_id=selected.journal_id,
        validation_execution_plan_hash=selected.validation.execution_plan_hash,
    )
    consent(
        "persist this queue selection without consuming it",
        {
            "approval": approved.approval_id,
            "workspace": workspace_id,
            "dispatch": result.dispatch_id,
            "nativePlan": plan.plan_hash,
            "fullValidation": selected.validation.execution_plan_hash,
        },
    )
    queued = enqueue(
        service, operator, actor, workspace_id, result.dispatch_id, body, kind="commit"
    )
    choice = QueuedSourceValidation(queue_id=queued.queue_id, purpose="review")
    args = app, operator, workspace_id, result.dispatch_id
    plan = preview_queued_source_validation(*args, choice)
    consent(
        "authorize the two guest gates and integrity review only", plan, plan.execution_plan_hash
    )
    approval = approve_queued_source_validation(
        *args,
        ApproveQueuedSourceValidation(
            **choice.model_dump(),
            expected_execution_plan_hash=plan.execution_plan_hash,
            valid_for_seconds=WINDOW,
        ),
    )
    return queued, approval


@contextmanager
def application(directory, repository, release, coding, *, owner=None):
    """The console runs in a new process without a dotenv file or inherited activation."""
    from app.main import create_app

    path = directory / "data" / "trial.db"
    require(
        Path.cwd() == directory
        and not (directory / ".env").exists()
        and not any(k.upper().startswith("JARVIS_") for k in os.environ)
    )
    settings = {
        "DATA_DIRECTORY": str(path.parent),
        "AUTO_MIGRATE": "true" if owner is None else "false",
        "SELF_BUILD_ENABLED": "true",
        "SELF_BUILD_REPOSITORIES_JSON": json.dumps({"jarvis": repository.model_dump(mode="json")}),
        "SELF_BUILD_GIT_EXECUTABLE": str(GIT),
        "SELF_BUILD_GIT_SHA256": release.git_sha256,
        "MODEL_EXECUTION_MODE": "disabled",
        "MODEL_VERIFIED_CLOUD_ENABLED": "false",
        "AUTONOMOUS_WORKER_ENABLED": "false",
    }
    if owner:
        settings.update(
            REMOTE_CONTROL_ENABLED="true",
            REMOTE_ORIGIN="https://localhost",
            REMOTE_OPERATOR_ID=owner,
            REMOTE_OPERATOR_TOKEN=token_urlsafe(48),
            MODEL_EXECUTION_MODE="local_only",
            MODEL_OLLAMA_ENABLED="true",
            MODEL_OLLAMA_BASE_URL=ENDPOINT,
            MODEL_OLLAMA_MODEL=MODEL,
            MODEL_OLLAMA_TIMEOUT_SECONDS="270",
            MODEL_OLLAMA_CAPABILITIES="chat,code_generation,structured_output",
            DEVELOPMENT_ENABLED="true",
            DEVELOPMENT_PROVIDER="local",
            DEVELOPMENT_MODEL=MODEL,
            DEVELOPMENT_WORKER_ENABLED="false",
            DEVELOPMENT_TIMEOUT_SECONDS="270",
            DEVELOPMENT_CODING_PROFILE_POOL=json.dumps([coding]),
        )
    env = {"JARVIS_" + k: v for k, v in settings.items()}
    os.environ.update(env)
    try:
        app = create_app(
            database_url="sqlite:///" + path.as_posix(), recover_interrupted_workflow=False
        )
    finally:
        for k in env:
            os.environ.pop(k, None)
    try:
        require(
            Path(app.state.engine.url.database) == path
            and not app.state.settings.model_verified_cloud_enabled
            and not app.state.settings.autonomous_worker_enabled
            and not app.state.development_provider_settings.worker_enabled
        )
        yield app
    finally:
        app.state.engine.dispose()


async def exercise(directory, release, base, coding, persist_scope):
    repository = RepositoryPolicy(
        repository_identity=REPO,
        primary_root=str(directory / "source"),
        worktree_root=str(directory / "trees"),
    )
    repository.checked()
    with application(directory, repository, release, coding) as app:
        owner, source, stop, tasks = await enroll(app, release, repository, base, coding)
    print(
        json.dumps(
            {
                "emergencyStop": [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "app.development_agent.owner_trial",
                    "--stop",
                    owner,
                ],
                "workingDirectory": str(directory),
            }
        ),
        flush=True,
    )
    with application(directory, repository, release, coding, owner=owner) as app:
        runtime = app.state.agent_runtime_service
        operator = runtime.authenticate_actor(owner)
        app.state.remote_control_service.access.authorize(operator, "control")
        actor = runtime.authenticate_actor(source)
        task = app.state.repository.get_task_durable(tasks[0])
        leases = app.state.task_leases
        acquired = None

        def record_acquisition(claimed):
            nonlocal acquired
            acquired = claimed

        try:
            run = owner_run.claim(
                runtime,
                leases,
                actor,
                task,
                maintenance=False,
                on_lease_prepared=record_acquisition,
            )
            workspace_id, authority = workspace(app, actor, operator, run, base)
            result, mutation = await propose(app, actor, operator, workspace_id, authority, coding)
            queued, approval = review(
                app, actor, operator, workspace_id, authority, result, mutation
            )
            scope = SupervisedValidation(
                **release.model_dump(exclude={"git_sha256"}),
                task_id=tasks[0],
                source_actor_id=source,
                workspace_id=workspace_id,
                queue_id=queued.queue_id,
                purpose="review",
                validation_approval_id=approval.approval_id,
                execution_plan_hash=approval.plan.execution_plan_hash,
                maintenance_actor_id=stop,
                maintenance_task_ids=tasks[1:],
                command_key_id="owner-command",
                observation_key_id="owner-observation",
            )
            profile = ProtectedRuntimeProfile(
                database=directory / "data" / "trial.db",
                database_owner=release.operator_sid,
                operator_id=owner,
                repositories={"jarvis": repository},
                git_executable=GIT,
                git_sha256=release.git_sha256,
                collector_id="owner-validator",
                receipt_key_id="owner-collector",
                supervised=scope,
            )
            return profile, persist_scope(profile)
        except (Exception, asyncio.CancelledError):
            # Until scope delivery, this console holds the original source proof.
            try:
                await app.state.remote_control_service.system_control(
                    operator, app.state.simulator, stop=True
                )
            except Exception:
                print("Could not record the trial emergency stop.", file=sys.stderr)
            if acquired is not None:
                try:
                    try:
                        leases.release_lease(task.id, **acquired.proof())
                    except DomainError as exc:
                        if exc.code != "TASK_LEASE_LOST":
                            raise
                        leases.recover_expired_leases(task_id=task.id)
                except Exception:
                    print("Could not reconcile the trial source lease.", file=sys.stderr)
            raise


async def stop_trial(directory, owner, sid):
    """Use the original trial's native operator authority. No resume action."""
    from app.main import create_app
    from app.validation_journal.maintenance_entry import _ProtectedSettings

    db = directory / "data" / "trial.db"
    settings = _ProtectedSettings(
        JARVIS_DATABASE_URL=f"sqlite:///{db.as_uri()}?mode=rw&uri=true",
        JARVIS_DATA_DIRECTORY=db.parent,
        JARVIS_AUTO_MIGRATE=False,
        JARVIS_MODEL_EXECUTION_MODE="disabled",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=False,
        JARVIS_AUTONOMOUS_WORKER_ENABLED=False,
        JARVIS_REMOTE_CONTROL_ENABLED=True,
        JARVIS_REMOTE_OPERATOR_ID=owner,
        JARVIS_REMOTE_OPERATOR_TOKEN=token_urlsafe(48),
        JARVIS_REMOTE_ORIGIN="https://localhost",
    )
    app = create_app(recover_interrupted_workflow=False, protected_settings=settings)
    try:
        identity = app.state.identity_service.get_agent(owner)
        require(
            identity.stable_key == "owner-review"
            and identity.display_name == "Interactive Windows owner " + sid
        )
        actor = app.state.agent_runtime_service.authenticate_actor(owner)
        result = await app.state.remote_control_service.system_control(
            actor, app.state.simulator, stop=True
        )
        require(result.emergencyStop)
    finally:
        app.state.engine.dispose()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    pin = TypeAdapter(Digest).validate_python
    cli.add_argument("--release-sha256", type=pin)
    cli.add_argument("--coding-sha256", type=pin)
    cli.add_argument("--base")
    cli.add_argument("--stop", metavar="ENROLLED_OWNER_ID")
    args = cli.parse_args()
    try:
        import re

        from app.development_validation.evidence import pin_collector_sources
        from app.self_build.git_image import pinned_image
        from app.tool_execution.filesystem import (
            open_directory,
            open_file,
            read_bytes,
            windows_directory,
        )
        from app.validation_runner.cleanup import private_acl, private_windows_acl
        from app.validation_runner.source_storage import _private_creation, _write_new
        from app.validation_runner.worker_pipe import limited_worker_sid

        directory = Path.cwd()
        require(
            os.name == "nt"
            and sys.flags.isolated
            and sys.stdin.isatty()
            and sys.stdout.isatty()
            and directory.parent == Path("C:/Jarvis")
            and re.fullmatch("Trial-[a-f0-9]{32}", directory.name)
            and (
                (args.stop and not any((args.base, args.release_sha256, args.coding_sha256)))
                or (
                    not args.stop
                    and args.release_sha256
                    and args.coding_sha256
                    and re.fullmatch("[a-f0-9]{40}", args.base or "")
                )
            )
        )
        sid = limited_worker_sid()
        with ExitStack() as stack:
            for path in (
                *reversed(directory.parents),
                directory,
                directory / "data",
            ):
                handle = stack.enter_context(windows_directory(path, internal=True))
                if path == directory or path.parent == directory:
                    private_windows_acl(handle, sid)
            if args.stop:
                data = open_directory(stack, directory / "data", internal=True)
                with open_file(data, "trial.db", os.O_RDONLY, internal=True) as fd:
                    private_acl(fd, sid)
                    asyncio.run(stop_trial(directory, args.stop, sid))
                print(json.dumps({"emergencyStop": True, "directory": str(directory)}))
                return 0
            for path in (directory / "trees", directory / "source"):
                private_windows_acl(
                    stack.enter_context(windows_directory(path, internal=True)), sid
                )
            root = open_directory(stack, directory, internal=True)
            with open_file(root, "release.json", os.O_RDONLY, internal=True) as fd:
                raw = read_bytes(fd, 8192)
            require(sha256(raw).hexdigest() == args.release_sha256)
            release = Release.model_validate(
                json.loads(raw.decode("ascii"), object_pairs_hook=_object)
            )
            require(release.operator_sid == sid and not any((directory / "trees").iterdir()))
            stack.enter_context(pinned_image(GIT, release.git_sha256))
            stack.enter_context(pin_collector_sources())
            approved = directory / "data" / "model-qualification" / "approved" / "coding"
            stack.enter_context(
                pinned_image(approved / (args.coding_sha256 + ".json"), args.coding_sha256)
            )
            db = directory / "data" / "trial.db"
            require(not db.exists() and not any((directory / "data").glob("trial.db*")))

            def guard():
                require(limited_worker_sid() == sid and Path.cwd() == directory)

            with _private_creation(sid) as (_, create, security, kernel):
                _write_new(db, b"", sha256(b"").hexdigest(), sid, create, security, kernel, guard)

                def persist_scope(profile):
                    raw = profile.model_dump_json().encode("utf-8")
                    scope_pin = sha256(raw).hexdigest()
                    _write_new(
                        directory / "review-scope.json",
                        raw,
                        scope_pin,
                        sid,
                        create,
                        security,
                        kernel,
                        guard,
                    )
                    return scope_pin

                profile, pin = asyncio.run(
                    exercise(directory, release, args.base, args.coding_sha256, persist_scope)
                )
        print(
            json.dumps(
                {
                    "stage": "awaiting_protected_validation",
                    "scope": pin,
                    "task": profile.supervised.task_id,
                    "workspace": profile.supervised.workspace_id,
                    "maintenanceTasks": profile.supervised.maintenance_task_ids,
                    "committed": False,
                }
            )
        )
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {"error": exc.code if isinstance(exc, DomainError) else "OWNER_TRIAL_FAILED"}
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
