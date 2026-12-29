"""Assembled native/SQLite/provider integration; fixture authority is not B evidence."""

from contextlib import contextmanager, nullcontext
from datetime import timedelta
from types import SimpleNamespace as NS

import httpx
import pytest

from app.agent_runtime.authorization import RuntimeActorContext
from app.core.errors import DomainError
from app.development_validation.evidence import build_execution_plan
from app.github_publication import orchestrator
from app.github_publication.git_https import GitHubPushHTTPS
from app.github_publication.journal import PublicationJournal
from app.github_publication.publisher_api import GitHubPublisherAPI
from app.github_publication.service import PublicationService
from app.github_publication.transport import RepositoryTarget
from app.github_publication.validation_consumer import PublicationValidationConsumer
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.publication_lifecycle import PublicationRequest
from app.self_build.native_validation_state import NativeValidationStateReader
from app.self_build.policy import digest
from tests.test_github_git_https import Broker
from tests.test_github_git_protocol import packet, synthetic_advertisement

pytest_plugins = ["tests.test_git_commit_completion"]


@pytest.mark.parametrize("retry_due", [False, True])
def test_blocked_known_pr_advances_only_when_retry_is_due(monkeypatch, retry_due):
    from app.github_publication.lifecycle import fold
    from app.self_build import commit_recovery_read
    from tests.test_publication_lifecycle import entry, history

    entries = history()
    clock = entries[-1].timestamp + timedelta(minutes=2)
    retry_at = clock + timedelta(seconds=-60 if retry_due else 60)
    entries.append(
        entry(
            "blocked",
            entries[-1],
            error_code="GITHUB_RETRY_REQUIRED",
            retry_not_before=retry_at.isoformat().replace("+00:00", "Z"),
        )
    )
    blocked = fold(entries)
    plan = blocked.plan
    seen = []

    class Journal:
        def read(self, *args):
            return fold(entries)

        def acknowledge(self, actor, request, snapshot, guard):
            return snapshot

        def checkpoint(self, *args):
            return ("checkpoint",)

        def append(self, actor, request, operation_id, expected_plan, kind, guard, *, expected):
            assert expected == fold(entries)
            assert expected_plan == plan and kind == "resumed"
            entries.append(
                entry(
                    kind,
                    entries[-1],
                    timestamp=clock.isoformat().replace("+00:00", "Z"),
                )
            )
            return fold(entries)

    class Provider:
        async def base_head(self):
            seen.append("base")
            return plan.approved_base_sha

    @contextmanager
    def hold(scope):
        assert scope == digest({"repository": plan.repository_id, "branch": plan.branch})
        seen.append("admit")
        yield

    def inspect(*args, finalize, **kwargs):
        current = NS(
            state="checkpointed",
            plan=NS(plan_hash=plan.native_plan_hash, snapshot_digest=plan.source_snapshot_digest),
        )
        return finalize(None, NS(current=current), NS(commit_sha=plan.commit_sha), lambda: None)

    monkeypatch.setattr(commit_recovery_read, "inspect_recovery", inspect)
    monkeypatch.setattr(orchestrator, "PublicationJournal", lambda _: Journal())
    monkeypatch.setattr(orchestrator, "datetime", NS(now=lambda zone: clock))
    monkeypatch.setattr(orchestrator, "GitHubPublisherAPI", lambda *args, **kw: Provider())
    monkeypatch.setattr(orchestrator, "GitHubPushHTTPS", lambda *args, **kw: object())
    service = NS(
        native=NS(repository=NS(sessions=lambda: nullcontext(None))),
        slots=NS(hold=hold),
        target=None,
        broker=None,
        publisher_ids=plan.publisher_ids,
        live=lambda *args: None,
        require_effect=lambda *args: None,
    )
    recovered = orchestrator.advance_publication(
        service, object(), NS(command_id="test"), plan, before_effect=lambda: seen.append("debit")
    )
    if retry_due:
        assert recovered.state == "review_pending" and recovered.pr_number == blocked.pr_number
        assert recovered.sequence == blocked.sequence + 1 and recovered.retry_not_before is None
        assert seen == ["admit", "debit", "base"]
    else:
        assert recovered == blocked
        assert not seen


def authorize_fixture_draft(c, service, plan):
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.db.models import AgentPermissionAssignmentRow, IdentityPermissionRow
    from app.development_agent.native_queue import original_state
    from app.models.operational_authorization import (
        ApproveOperatingDraft,
        OperatingDraftLimits,
        RuntimeGrantIntent,
        RuntimeGrantLimits,
        RuntimeGrantRequest,
        SourceValidationLimits,
    )
    from tests.test_operational_authorization import policy_fixture, policy_request, signed_readback

    app = c.app
    with c.native.repository.sessions() as session:
        row = c.native.repository.lookup(session, plan.workspace_id)
        reservation_plan = c.native.repository.contract(row).plan
    fixture = policy_fixture(app, c.actor, c.native.preparation.workspace, None, reservation_plan)
    source = build_execution_plan(original_state(c.record.plan), boundary="publication")
    policy = fixture.policy.model_copy(
        update={
            "runtime_grants": RuntimeGrantLimits(lifetime_seconds=300, maximum_renewals=8),
            "source_validation": SourceValidationLimits(
                allowed_paths=tuple(change.path for change in source.code_state.changes),
                allowed_gates=tuple(gate.gate for gate in source.validation.gates),
                validation_policy_sha256=source.validation.policy_digest,
                lifetime_seconds=300,
            ),
            "native_commit_lifetime_seconds": 300,
            "draft_publication": OperatingDraftLimits(
                repository_id=plan.repository_id,
                base_branch=plan.base_branch,
                branch_prefix="codex/",
                publisher_policy_sha256=service.policy_digest,
                lifetime_seconds=1200,
            ),
        }
    )
    approved = fixture.authorization.approve(fixture.operator, policy_request(policy))
    receipt = fixture.authorization.accept_readback(
        fixture.operator, signed_readback(fixture, approved)
    )
    intent = RuntimeGrantIntent(
        policy_id=approved.policy_id,
        receipt_id=receipt.receipt_id,
        repository_id=reservation_plan.repository_id,
        runtime_run_id=plan.runtime_run_id,
        base_sha=reservation_plan.base_sha,
        expected_plan_hash=reservation_plan.plan_hash,
        worker_id=c.request.worker_id,
        lease_token=c.request.lease_token,
    )
    with app.state.task_leases._write() as session:
        assignments = session.scalars(
            select(AgentPermissionAssignmentRow)
            .join(IdentityPermissionRow)
            .where(
                AgentPermissionAssignmentRow.agent_id == c.actor.actor_id,
                IdentityPermissionRow.stable_key.in_(("runtime.read", "runtime.execute")),
            )
        ).all()
        assert len(assignments) == 2
        for assignment in assignments:
            assignment.revoked_at = datetime.now(UTC)
    grants = app.state.operating_runtime_grants
    grant = grants.issue(
        c.actor,
        RuntimeGrantRequest(
            **intent.model_dump(),
            expected_grant_plan_sha256=grants.preview(c.actor, intent).plan_sha256,
        ),
    )
    app.state.github_publication_service = service
    request = ApproveOperatingDraft(
        **intent.model_dump(),
        grant_id=grant.grant_id,
        command_id="publication-proof",
        native_command_id=plan.native_command_id,
        validation_journal_id=plan.validation_journal_id,
        expected_publication_plan_hash=plan.plan_hash,
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/self-build/workspaces/{plan.workspace_id}/publication/operating-policy",
            json=request.model_dump(mode="json"),
            headers={"x-jarvis-actor-id": c.actor.actor_id},
        )
    assert response.status_code == 200, response.text
    publication = PublicationRequest(
        command_id=request.command_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=response.json()["data"]["approval_id"],
        worker_id=request.worker_id,
        lease_token=request.lease_token,
    )

    return publication, maintain_fixture_grant(grants, c.actor, intent, grant)


@contextmanager
def maintain_fixture_grant(grants, actor, intent, original):
    """Use the finite native renewal chain across real Git and lost-ack recovery."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic

    from app.models.operational_authorization import RuntimeGrantRequest

    stop = Event()

    def renew(previous):
        deadline = monotonic() + 60
        request = RuntimeGrantRequest(
            **intent.model_dump(),
            expected_grant_plan_sha256=original.record.plan_sha256,
            previous_grant_id=previous.grant_id,
        )
        current = grants.issue(
            actor, request, retry_begin=lambda: monotonic() < deadline and not stop.wait(0.25)
        )
        assert current.record.plan == original.record.plan
        assert current.record.previous_grant_id == previous.grant_id
        assert current.record.renewal_number == previous.record.renewal_number + 1
        return current

    def monitor(current):
        while current.record.renewal_number < original.record.plan.maximum_renewals:
            if stop.wait(original.record.plan.lifetime_seconds / 2):
                return
            current = renew(current)

    # Always exercise the first rotation, including on fast runners. No
    # worker lease, policy, draft decision or validation deadline is renewed.
    with ThreadPoolExecutor(max_workers=1) as pool:
        watcher = pool.submit(monitor, renew(original))
        try:
            yield
        finally:
            stop.set()
            watcher.result()


# Real Git checkpoint and restart can exceed the default during setup alone.
@pytest.mark.timeout(1350)
@pytest.mark.parametrize("workspace", ["delegated_runtime"], indirect=True)
@pytest.mark.parametrize("native_test_source_path", ["docs/example.md"], indirect=True)
@pytest.mark.parametrize("delegated", [False, True])
def test_actual_native_checkpoint_and_ledger_resume_lost_pr_ack(context, monkeypatch, delegated):
    c = context

    class FixtureCommitGate:
        # Exercises C composition only; produces no receipt or isolation proof.
        def require_commit(self, *args):
            return None

    finished = c.native.execute(
        c.actor, c.record.workspace_id, c.request, validation_gate=FixtureCommitGate()
    )
    assert finished.state == "checkpointed"
    state = NativeValidationStateReader(c.native, lambda row, session: c.record.command_id).capture(
        c.actor, c.record.workspace_id, c.record.command_id
    )
    execution = build_execution_plan(state, boundary="publication")
    fixture_snapshot = NS(
        state="finalized",
        digest=digest({"fixture": "not-real-evidence"}),
        intent=NS(
            plan=execution,
            owner=NS(
                workspace_id=c.record.workspace_id,
                task_id="task-demo",
                runtime_run_id=finished.plan.preparation.plan.proposal.lineage.runtime_run_id,
                attempt_id=finished.plan.preparation.plan.proposal.lineage.attempt_id,
            ),
        ),
        steps=(),
    )

    class FixtureB:
        def read(self, *args):
            return fixture_snapshot

        def assess(self, *args, **kwargs):
            return NS(ready=True)  # Producer-interface fixture, never deployment configuration.

    consumer = PublicationValidationConsumer(
        service=FixtureB(), verified_boundary_guard=lambda: None
    )
    target = RepositoryTarget(123, "example", "jarvis", "main", "codex/")
    service = PublicationService(
        c.native,
        target=target,
        publisher_ids=(42,),
        validation=consumer,
        broker=Broker(),
        hosted_ci_guard=lambda: None,
    )
    permission = c.app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.github.publish",
            display_name="Publish fixture",
            resource_type="task",
            action="publish",
        ),
    )
    operator = RuntimeActorContext(
        actor_id=c.app.state.remote_control_service.access.actor_id, stable_key="persisted-operator"
    )
    for principal in (c.actor, operator):
        c.app.state.identity_service.assign_permission(
            principal.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                resource_type="task",
                resource_id="task-demo",
                effect="allow",
            ),
        )
    plan = service.preview(
        c.actor, c.record.workspace_id, c.record.command_id, "fixture-validation"
    )
    if delegated:
        request, monitor = authorize_fixture_draft(c, service, plan)
    else:
        monitor = nullcontext()
        approved = service.approve(operator, plan, expected_plan_hash=plan.plan_hash)
        request = PublicationRequest(
            command_id="publication-proof",
            expected_plan_hash=plan.plan_hash,
            approval_id=approved["approval_id"],
            worker_id=c.request.worker_id,
            lease_token=c.request.lease_token,
        )
    branch, remote, prs, posts = plan.branch, [None], [], {"git": 0, "pr": 0}
    calls, attempts = [], []

    def provider(request):
        path = request.url.path
        calls.append(path)
        if path == "/repos/example/jarvis":
            return httpx.Response(200, json={"id": 123, "full_name": "example/jarvis"})
        if path == "/user":
            return httpx.Response(200, json={"id": 42})
        if path == "/repos/example/jarvis/branches/main":
            return httpx.Response(
                200, json={"name": "main", "commit": {"sha": plan.approved_base_sha}}
            )
        if path.startswith("/repos/example/jarvis/git/ref/heads/"):
            if remote[0] is None:
                return httpx.Response(404, json={})
            return httpx.Response(
                200,
                json={
                    "ref": "refs/heads/" + branch,
                    "object": {"sha": remote[0], "type": "commit"},
                },
            )
        if path.endswith("/info/refs"):
            return httpx.Response(
                200,
                content=synthetic_advertisement(refs={"refs/heads/main": plan.parent_sha}),
                headers={"content-type": "application/x-git-receive-pack-advertisement"},
            )
        if path.endswith("/git-receive-pack"):
            assert service.slots.occupied(service.slots.clock()) == 1
            posts["git"] += 1
            remote[0] = plan.commit_sha
            return httpx.Response(
                200,
                content=packet(b"unpack ok\n")
                + packet(("ok refs/heads/" + branch + "\n").encode())
                + b"0000",
                headers={"content-type": "application/x-git-receive-pack-result"},
            )
        if path == "/repos/example/jarvis/pulls" and request.method == "GET":
            return httpx.Response(200, json=prs)
        if path == "/repos/example/jarvis/pulls" and request.method == "POST":
            import json

            assert service.slots.occupied(service.slots.clock()) == 1
            posts["pr"] += 1
            body = json.loads(request.content)
            prs.append(
                dict(
                    number=7,
                    state="open",
                    draft=True,
                    merged_at=None,
                    title=body["title"],
                    body=body["body"],
                    user={"id": 42},
                    head={"ref": branch, "sha": plan.commit_sha, "repo": {"id": 123}},
                    base={"ref": "main", "sha": plan.approved_base_sha, "repo": {"id": 123}},
                    html_url="https://github.com/example/jarvis/pull/7",
                )
            )
            raise httpx.ReadError("lost creation response", request=request)
        if path == "/repos/example/jarvis/pulls/7":
            return httpx.Response(200, json=prs[0])
        raise AssertionError("unexpected fixed provider endpoint")

    transport = httpx.MockTransport(provider)
    monkeypatch.setattr(
        orchestrator,
        "GitHubPushHTTPS",
        lambda *args, **kwargs: GitHubPushHTTPS(*args, **kwargs, transport=transport),
    )
    monkeypatch.setattr(
        orchestrator,
        "GitHubPublisherAPI",
        lambda *args, **kwargs: GitHubPublisherAPI(*args, **kwargs, transport=transport),
    )
    # No fixture measurement is rendered as a genuine passing test claim.
    monkeypatch.setattr(
        orchestrator,
        "metadata",
        lambda *args: ("Fixture publication", "No real validation evidence."),
    )

    def advance():
        return orchestrator.advance_publication(
            service, c.actor, request, plan, before_effect=lambda: attempts.append(True)
        )

    with monitor:
        with service.slots.hold("b" * 64):
            with pytest.raises(DomainError) as busy:
                advance()
            assert busy.value.code == "GITHUB_PUBLICATION_CAPACITY_BUSY"
        assert not attempts and not calls
        operation_id = "publication-" + digest(
            dict(task=plan.task_id, workspace=plan.workspace_id, command=request.command_id)
        )
        with pytest.raises(DomainError) as missing:
            PublicationJournal(service).read(
                service.execution_actor(c.actor, request, plan), plan.workspace_id, operation_id
            )
        assert missing.value.code == "GITHUB_PUBLICATION_NOT_FOUND"

        uncertain = advance()
        assert uncertain.state == "blocked"
        assert uncertain.error_code == "GITHUB_TRANSPORT_UNAVAILABLE"
        assert posts == {"git": 1, "pr": 1}

        recovered = advance()
        assert recovered.state == "pr_created"
        assert recovered.pr_number == 7
        assert posts == {"git": 1, "pr": 1}
        assert attempts == [True, True]

        with service.slots.hold("b" * 64):
            previous_calls = calls.copy()
            assert advance() == recovered
            assert calls == previous_calls and attempts == [True, True]

    if delegated:
        return

    # A consumes a protected historical reference, never caller-supplied source.
    from app.github_publication.source_link import read_source_link
    from app.self_build.commit_recovery_read import inspect_recovery
    from tests.test_github_publication_readiness import observation

    measured = observation(
        repository_id=123,
        pr_number=7,
        head_sha=plan.commit_sha,
        head_sha_after_collection=plan.commit_sha,
        base_sha=plan.approved_base_sha,
        approved_base_sha=plan.approved_base_sha,
        draft=True,
        reviews=[],
        checks=[
            dict(
                evidence_id="fixture-check",
                context="backend",
                app_id=42,
                head_sha=plan.commit_sha,
                state="failed",
            )
        ],
    )
    journal = PublicationJournal(service)

    def observed(preview, history, program, guard):
        captured = journal.append(
            c.actor,
            request,
            recovered.operation_id,
            plan,
            "observation",
            guard,
            expected=recovered,
            observation=measured.model_dump(mode="json"),
        )
        return journal.acknowledge(c.actor, request, captured, guard)

    observed_snapshot = inspect_recovery(
        c.native,
        c.actor,
        plan.workspace_id,
        plan.native_command_id,
        finalize=observed,
        request=request,
    )
    linked = read_source_link(
        service,
        c.actor,
        plan.workspace_id,
        observed_snapshot.operation_id,
        plan.commit_sha,
        digest(measured.model_dump(mode="json")),
    )
    assert linked.commit_sha == plan.commit_sha
    assert linked.original_code_state.head_sha == plan.parent_sha
    assert linked.original_code_state.changes == state.changes
    assert linked.native_checkpoint_id == finished.checkpoint_id
    assert linked.mutation_checkpoint_id == finished.plan.applied_source.mutation_checkpoint_id
    assert linked.source_edit_plan_hash == finished.plan.applied_source.editing_plan_hash
    assert linked.historical_only is True
    assert linked.mutation_authority is linked.validation_authority is False

    # Reopen the journals via the trusted deployment boundary with no credential broker.
    from app.github_publication.deployment import configure
    from app.models.development_publication import PublicationSourceReference

    configure(c.app, target=target, publisher_ids=(42,))
    reference = PublicationSourceReference(
        publication_operation_id=observed_snapshot.operation_id,
        expected_head_sha=plan.commit_sha,
        observation_digest=linked.observation_digest,
    )
    reader = c.app.state.development_publication_source_reader
    anchor = reader.read(c.actor, plan.workspace_id, reference)
    assert anchor.link_hash == linked.link_hash
    parent_state = state.model_copy(update={"head_sha": plan.parent_sha})
    assert anchor.parent_code_state_hash == digest(parent_state.model_dump(mode="json"))
    assert anchor.native_checkpoint_integrity == linked.native_checkpoint_integrity.removeprefix(
        "sha256:"
    )
    assert (
        anchor.historical_only and not anchor.mutation_authority and not anchor.validation_authority
    )
    with pytest.raises(DomainError):
        reader.read(operator, plan.workspace_id, reference)
    assert posts == {"git": 1, "pr": 1}
