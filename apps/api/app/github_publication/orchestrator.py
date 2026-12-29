"""One bounded publication advancement under retained native source/metadata pins."""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from app.agent_runtime.authorization import ScopedRuntimeEvidenceActor
from app.core.errors import DomainError
from app.github_publication.branch_publication import publish_branch
from app.github_publication.git_https import GitHubPushHTTPS
from app.github_publication.journal import PublicationJournal
from app.github_publication.lifecycle import update_intent
from app.github_publication.publisher_api import GitHubPublisherAPI
from app.github_publication.publisher_app import publication_pass
from app.github_publication.service import PublicationService, fail
from app.github_publication.transport import GitHubRetry
from app.self_build.native_validation_state import state_from_recovery
from app.self_build.policy import digest


def metadata(plan, native_history, validation):
    """Claims come from protected source history and freshly assessed B receipts."""
    paths = [item.path for item in native_history.source_snapshot.changes]
    files = "\n".join("- " + path.replace("\x60", "\\x60") for path in paths)
    tests = []
    for step in validation.steps:
        if step.receipt is None or step.receipt.measurement.outcome != "passed":
            fail("GITHUB_VALIDATION_PENDING")
        measured = step.receipt.measurement
        tests.append(
            f"- {measured.command.gate}: passed; command {measured.command_run_id}; journal {plan.validation_journal_id}."
        )
    body = (
        "## Summary\n\n"
        + plan.task_summary
        + "\n\n## Implementation\n\n"
        + files
        + "\n\n## Validation\n\n"
        + "\n".join(tests)
        + "\n\n## Architecture\n\nExact source and native commit identities are retained in the development journal."
        + "\n\n## Security\n\nPublication uses the operator-approved task/repository/branch scope, runtime ownership and protected credentials."
        + "\n\n## Limitations\n\nIndependent CI and review readiness must be observed on this exact commit; this draft is not a merge approval."
        + "\n\n## Review guidance\n\nInspect the changed files and the linked source and validation evidence."
        + f"\n\n## Traceability\n\nTask {plan.task_id}; workspace {plan.workspace_id}; run {plan.runtime_run_id}; attempt {plan.attempt_id}; commit {plan.commit_sha}; native plan {plan.native_plan_hash}."
    )
    return plan.task_title, body


def advance_publication(
    service, actor, request, plan, *, additional_guard=None, before_effect=None
):
    from app.self_build.commit_recovery_read import inspect_recovery

    if isinstance(service, PublicationService):
        actor = service.execution_actor(actor, request, plan)
    journal = PublicationJournal(service)
    operation_id = "publication-" + digest(
        dict(task=plan.task_id, workspace=plan.workspace_id, command=request.command_id)
    )

    def extra_authority():
        if additional_guard is not None:
            from app.github_publication.validation_consumer import require_guard

            require_guard(additional_guard, "GITHUB_ADDITIONAL_AUTHORITY_LOST")

    def pinned(preview, history, program, source_guard):
        extra_authority()
        if (
            history.current.state != "checkpointed"
            or history.current.plan.plan_hash != plan.native_plan_hash
            or history.current.plan.snapshot_digest != plan.source_snapshot_digest
            or program.commit_sha != plan.commit_sha
        ):
            fail("GITHUB_NATIVE_COMMIT_CHANGED")
        with service.native.repository.sessions() as session:
            service.live(actor, request, plan, session)

        def protected_state_reader(row, session):
            if (row.id, row.runtime_run_id, row.task_id) != (
                plan.workspace_id,
                plan.runtime_run_id,
                plan.task_id,
            ):
                fail("GITHUB_VALIDATION_SCOPE_CHANGED")
            # This assessment runs while the exact committed tree is pinned.
            # Recheck policy and ownership inside the validation read.
            service.live(actor, request, plan, session)
            source_guard(check_authority=False)
            return state_from_recovery(preview, history, program)

        validation_options = (
            {"protected_state_reader": protected_state_reader}
            if isinstance(actor, ScopedRuntimeEvidenceActor)
            else {}
        )

        def read_current():
            try:
                current = journal.read(actor, plan.workspace_id, operation_id)
            except DomainError as error:
                if error.code != "GITHUB_PUBLICATION_NOT_FOUND":
                    raise
                return None
            if current.plan != plan:
                fail("GITHUB_PUBLICATION_PLAN_CHANGED")
            return current

        snapshot = read_current()

        def transition(kind, **evidence):
            nonlocal snapshot
            snapshot = journal.append(
                actor,
                request,
                operation_id,
                plan,
                kind,
                source_guard,
                expected=snapshot,
                **evidence,
            )
            snapshot = journal.acknowledge(actor, request, snapshot, source_guard)

        def require():
            extra_authority()
            source_guard()
            service.require_effect(actor, request, plan, **validation_options)
            extra_authority()
            if (
                journal.read(actor, plan.workspace_id, operation_id) != snapshot
                or journal.checkpoint(actor, snapshot)[0] is None
            ):
                fail("GITHUB_PUBLICATION_PROGRESS_CONFLICT")

        def replay_without_io():
            nonlocal snapshot
            if snapshot is None or not (
                snapshot.state == "completed"
                or (snapshot.pr_number is not None and snapshot.state != "blocked")
                or (
                    snapshot.state == "blocked"
                    and snapshot.retry_not_before is not None
                    and datetime.now(UTC) < snapshot.retry_not_before
                )
            ):
                return False
            snapshot = journal.acknowledge(actor, request, snapshot, source_guard)
            if snapshot.state != "completed":
                require()
            return True

        class Fence:
            create_digest = None

            def confirm_draft(self, value):
                # The listing is needed to resolve a previous update. Require the
                # actual receipt to reconstruct its exact journaled destination.
                if self.create_digest is None or snapshot.pr_request_digest is None:
                    fail("GITHUB_PR_INTENT_REQUIRED")
                if (snapshot.pr_identity_digest or snapshot.pr_request_digest) != update_intent(
                    self.create_digest, value["number"], value["user"]["id"]
                ):
                    fail("GITHUB_PR_INTENT_CHANGED")

            def check(self, operation, request_digest):
                require()
                if operation == "branch_push":
                    if request_digest != snapshot.push_request_digest:
                        fail("GITHUB_PUSH_INTENT_CHANGED")
                elif operation == "pr_reconcile":
                    if request_digest is None or self.create_digest not in (None, request_digest):
                        fail("GITHUB_PR_INTENT_CHANGED")
                    self.create_digest = request_digest
                elif operation == "pr_write":
                    # The one-shot claim is durable before sending POST/PATCH.
                    # A prior uncertain outcome permits only exact readback.
                    if snapshot.pr_request_digest is not None:
                        fail("GITHUB_PR_WRITE_UNCONFIRMED")
                    transition("pr_intent", request_digest=request_digest)
                elif operation == "pr_identify":
                    if self.create_digest is None or snapshot.pr_request_digest is None:
                        fail("GITHUB_PR_INTENT_REQUIRED")
                    if (
                        snapshot.pr_request_digest == self.create_digest
                        and snapshot.pr_identity_digest is None
                    ):
                        transition("pr_identified", request_digest=request_digest)
                    elif (
                        snapshot.pr_identity_digest or snapshot.pr_request_digest
                    ) != request_digest:
                        fail("GITHUB_PR_INTENT_CHANGED")
                elif (
                    operation not in {"git_advertisement", "branch_observation", "base_observation"}
                    or request_digest is not None
                ):
                    fail("GITHUB_PUBLICATION_EFFECT_SCOPE_INVALID")

        class Intent:
            def require(self):
                require()

            def record_request(self, value):
                value_digest = sha256(value.body).hexdigest()
                if snapshot.push_request_digest is None:
                    transition("push_intent", request_digest=value_digest)
                else:
                    fail("GITHUB_PUSH_UNCONFIRMED")

            def require_reconciliation(self):
                require()
                if snapshot.push_request_digest is None:
                    fail("GITHUB_PUSH_INTENT_REQUIRED")

        async def work(broker):
            if snapshot.state == "blocked":
                require()
                if (
                    snapshot.retry_not_before is not None
                    and datetime.now(UTC) < snapshot.retry_not_before
                ):
                    return
                transition("resumed")
            require()
            fence = Fence()
            api = GitHubPublisherAPI(
                service.target, broker, fence, publisher_ids=service.publisher_ids
            )
            git = GitHubPushHTTPS(
                service.target, broker, fence, publisher_ids=service.publisher_ids
            )
            if await api.base_head() != plan.approved_base_sha:
                fail("GITHUB_BASE_ADVANCED")
            if not snapshot.branch_published:
                await publish_branch(
                    api,
                    git,
                    branch=plan.branch,
                    parent_sha=plan.parent_sha,
                    commit_sha=plan.commit_sha,
                    expected_remote_sha=plan.expected_remote_sha,
                    objects=program.objects,
                    intent=Intent(),
                    reconcile_only=snapshot.push_request_digest is not None,
                )
                transition("pushed")
            if snapshot.pr_number is None:
                verified = service.validation.require(actor, plan, **validation_options)
                title, body = metadata(plan, history, verified)
                marker = digest(
                    dict(
                        repository=plan.repository_id,
                        task=plan.task_id,
                        workspace=plan.workspace_id,
                        branch=plan.branch,
                    )
                )
                value = await api.ensure_draft(
                    plan.branch,
                    plan.commit_sha,
                    marker,
                    title,
                    body,
                    approved_base=plan.approved_base_sha,
                )
                fence.confirm_draft(value)
                return value["number"], value["html_url"]

        if replay_without_io():
            return snapshot
        scope = digest(dict(repository=plan.repository_id, branch=plan.branch))
        with service.slots.hold(scope):
            # Another process may have completed the same scope while the
            # original snapshot was being inspected.
            snapshot = read_current()
            if replay_without_io():
                return snapshot
            extra_authority()
            source_guard()
            service.require_effect(actor, request, plan, **validation_options)
            extra_authority()
            if before_effect is not None:
                before_effect()
            if snapshot is None:
                snapshot = journal.append(
                    actor, request, operation_id, plan, "prepared", source_guard
                )
            snapshot = journal.acknowledge(actor, request, snapshot, source_guard)
            try:
                receipt = None
                with publication_pass(service.broker, require) as broker:
                    receipt = asyncio.run(work(broker))
                # A confirmed draft alone must not release the queue. A failed
                # close or a crash leaves only an intent for reconciliation.
                if receipt is not None:
                    require()
                    transition("pr_created", pr_number=receipt[0], pr_url=receipt[1])
            except DomainError as error:
                if snapshot.state not in {"blocked", "completed"}:
                    deadline = (
                        (datetime.now(UTC) + timedelta(seconds=error.retry_after_seconds))
                        .isoformat()
                        .replace("+00:00", "Z")
                        if isinstance(error, GitHubRetry)
                        else None
                    )
                    transition("blocked", error_code=error.code, retry_not_before=deadline)
        return snapshot

    return inspect_recovery(
        service.native,
        actor,
        plan.workspace_id,
        plan.native_command_id,
        finalize=pinned,
        request=request,
    )
