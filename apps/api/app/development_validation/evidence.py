"""Fail-closed bridge from trusted collector receipts to the deterministic planner.

Keys must belong to an operator-controlled collector outside candidate workspaces.
Signing authenticates collector provenance, not sandboxing or collector correctness.
No API/model import, key generation, subprocess or runner is provided here.
"""

import hmac
import json
import os
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from itertools import islice
from threading import get_ident

from app.development_validation.planner import assess_validation, digest, plan_validation
from app.models.development_validation import ValidationAssessment, ValidationEvidence
from app.models.validation_execution import ExecutionPlan, SignedReceipt

# A change to either side of the protected receipt boundary invalidates prior
# dispatch and command approvals. The stop-only watchdog remains independent.
WORKER_VERIFICATION_SOURCES = (
    "main.py",
    "db/session.py",
    "repositories/sqlalchemy.py",
    "repositories/task_leases.py",
    "agent_runtime/authorization.py",
    "agent_runtime/service.py",
    "runtime_supervisor/supervisor.py",
    "runtime_supervisor/config.py",
    "runtime_supervisor/ownership.py",
    "runtime_supervisor/release_windows.py",
    "runtime_supervisor/startup_integrity.py",
    "runtime_supervisor/worker_task.py",
    "self_build/git_namespace_watch.py",
    "operating_runtime_grants.py",
    "autonomous_worker/__main__.py",
    "operating_worker.py",
    "operating_sponsor.py",
    "operational_authorization.py",
    "remote_control/access.py",
    "operating_source_validation.py",
    "operating_native_commit.py",
    "self_build/git_service.py",
    "self_build/git_observer.py",
    "self_build/git_image.py",
    "self_build/creation_admission.py",
    "models/workspace_creation.py",
    "self_build/creation_service.py",
    "self_build/checkout_driver.py",
    "self_build/change_verifier.py",
    "self_build/owned_process.py",
    "self_build/materialization.py",
    "self_build/workspace_namespace.py",
    "source_mutation/driver.py",
    "source_mutation/inspection.py",
    "models/source_change.py",
    "models/development_validation.py",
    "development_validation/planner.py",
    "self_build/commit_service.py",
    "self_build/commit_journal.py",
    "self_build/commit_recovery_read.py",
    "self_build/commit_runner.py",
    "self_build/commit_completion.py",
    "operating_cancellation.py",
    "operating_development.py",
    "operating_standing.py",
    "self_improvement/backlog_repository.py",
    # The installation and controller must agree on the signed role bindings
    # and on local or qualified cloud eligibility before accepting a receipt.
    "autonomous_worker/service.py",
    "autonomous_worker/repository.py",
    "model_providers/ollama.py",
    # Evaluate the same case catalog, role requirements, account status and
    # provider profile in the limited worker and the independent controller.
    "model_evaluation/cases.py",
    "model_evaluation/expectations.py",
    "model_qualification/roles.py",
    "model_qualification/scoring.py",
    "model_providers/free_capacity.py",
    "model_providers/free_endpoints.py",
    "models/ai_capacity.py",
    "models/provider_configuration.py",
    "models/screening_benchmark.py",
    "provider_configuration/service.py",
    "provider_configuration/repository.py",
    "provider_configuration/protection.py",
    "core/config.py",
    "model_qualification/metrics.py",
    "model_qualification/profile.py",
    "model_qualification/ranking.py",
    "self_build/service.py",
    "model_qualification/scheduled_routing.py",
    "provider_configuration/bootstrap.py",
    "provider_configuration/runtime.py",
    "provider_configuration/proofs.py",
    "repositories/process_slots.py",
    "models/groq_capacity.py",
    "models/model_tools.py",
    "provider_configuration/metadata.py",
    "provider_configuration/quota_account.py",
    "provider_configuration/quota_observations.py",
    "provider_configuration/groq_repository.py",
    "model_providers/subscription.py",
    "model_providers/codex_transport.py",
    "provider_configuration/cloudflare_onboarding.py",
    "model_providers/base.py",
    "model_providers/errors.py",
    "model_providers/chatgpt_auth.py",
    "model_providers/groq_rate_limits.py",
    "model_providers/contracts.py",
    "model_providers/policy.py",
    "model_providers/factory.py",
    "model_providers/security.py",
    "model_providers/registry.py",
    "model_providers/retry.py",
    "model_providers/http.py",
    "model_providers/budget.py",
    "model_providers/inference_capacity.py",
    "model_providers/tool_calls.py",
    "models/inference_capacity.py",
    "models/host_resources.py",
    "services/host_resources.py",
    "model_providers/openai_compatible.py",
    "model_providers/router.py",
    "provider_configuration/standing.py",
    "provider_configuration/owner_qualification.py",
    "model_qualification/policy.py",
    "models/operational_authorization.py",
    "models/development_dispatch.py",
    "development_agent/config.py",
    "development_agent/hosted.py",
    "development_agent/standing_start.py",
    "development_agent/native_queue.py",
    "development_agent/native_validation.py",
    "development_agent/local_review.py",
    "development_agent/dispatch.py",
    "development_agent/request.py",
    "development_agent/proposals.py",
    "development_agent/router.py",
    "development_agent/standing_worker.py",
    "development_agent/execution.py",
    "source_mutation/service.py",
    "validation_journal/service.py",
    "operating_installation.py",
    "installed_artifact_verifier.py",
    "validation_journal/maintenance_entry.py",
    "validation_journal/containment.py",
    "validation_journal/supervised.py",
    "validation_journal/owner_run.py",
    "development_agent/owner_trial.py",
    "validation_runner/guest_template.py",
    "validation_runner/guest_unit_generator.py",
    "development_agent/source_validation_approval.py",
    "models/source_validation_approval.py",
    "validation_runner/activation_preflight.py",
    "self_improvement/local_authority.py",
    "models/improvement_schedule.py",
    "self_improvement/backlog_service.py",
    "self_improvement/schedule.py",
    "self_improvement/scheduled_planning.py",
    "validation_journal/worker_service.py",
    "validation_journal/worker_verification.py",
    "validation_runner/worker_pipe.py",
)


def verify_plan(plan):
    # Structural reconstruction is not approval of candidate derivation inputs.
    plan = ExecutionPlan.model_validate(plan.model_dump(mode="json"))
    expected = plan_validation(
        plan.code_state,
        boundary=plan.validation.boundary,
        **plan.validation.derivation.model_dump(),
    )
    if plan.validation != expected:
        raise ValueError("execution plan does not match deterministic policy")
    if tuple(c.gate for c in plan.commands) != tuple(g.gate for g in expected.gates):
        raise ValueError("execution commands must exactly cover ordered validation gates")
    if (
        digest(plan.model_dump(mode="json", exclude={"execution_plan_hash"}))
        != plan.execution_plan_hash
    ):
        raise ValueError("execution plan digest mismatch")
    if plan != build_execution_plan(
        plan.code_state,
        boundary=plan.validation.boundary,
        **plan.validation.derivation.model_dump(),
    ):
        raise ValueError("execution commands differ from packaged policy")
    return plan


class ReceiptVerifier:
    """Inject trusted (collector_id, key_id) keys; never accept keys with evidence.

    A configured collector must independently capture state and measurements. The
    caller owns key distribution/revocation. There is deliberately no default key.
    """

    def __init__(self, keys: Mapping[tuple[str, str], bytes]):
        if any(type(key) is not bytes or len(key) < 32 for key in keys.values()):
            raise ValueError("collector keys require at least 256 bits")
        self._keys = dict(keys)

    def verify(self, receipt):
        # Revalidation rejects mutated model_copy payloads before authentication.
        receipt = SignedReceipt.model_validate(receipt.model_dump(mode="json"))
        key = self._keys.get((receipt.collector_id, receipt.key_id))
        if key is None:
            raise ValueError("untrusted validation collector")
        payload = receipt.model_dump(mode="json", exclude={"authentication_tag"})
        tag = hmac.new(
            key,
            b"jarvis-validation-receipt-v1\0"
            + json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
            sha256,
        ).hexdigest()
        if not hmac.compare_digest(tag, receipt.authentication_tag):
            raise ValueError("unauthenticated validation receipt")
        return receipt.measurement


def assess_receipts(
    state, plan, receipts, verifier, *, now, expected_execution_plan_hash, max_age_seconds=3600
):
    """Exact-state assessment only; invalid provenance fails the entire assessment.

    Caller supplies a separately trusted host/operator-approved plan hash, clock
    and collector configuration. Never copy the expected hash from candidate
    evidence or model text. Structural plan validation alone grants no authority.
    Expired receipts
    project as unmeasured; interruption/cancellation never become a successful exit.
    Replay and conflicting command identities are rejected before planner selection.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("assessment requires a trusted aware clock")
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 86400:
        raise ValueError("invalid evidence lifetime")
    plan = verify_plan(plan)
    if plan.execution_plan_hash != expected_execution_plan_hash:
        raise ValueError("receipts require the independently approved execution plan")
    receipts = tuple(islice(receipts, 513))
    if len(receipts) > 512:
        raise ValueError("validation receipt bound exceeded")
    projected, seen, sequences, latest = [], set(), set(), {}
    expired_gates, fresh_gates = set(), set()
    commands = {c.gate: c for c in plan.commands}
    requirements = {g.gate: g for g in plan.validation.gates}
    for receipt in receipts:
        m = verifier.verify(receipt)
        identity = (m.runtime_run_id, m.attempt_id, m.command_run_id)
        sequence = (m.runtime_run_id, m.attempt_id, m.command.gate, m.sequence)
        if identity in seen or sequence in sequences:
            raise ValueError("duplicate execution receipt identity or sequence")
        seen.add(identity)
        sequences.add(sequence)
        if (
            m.execution_plan_hash != plan.execution_plan_hash
            or m.validation_plan_hash != plan.validation.plan_hash
            or m.repository_identity != plan.code_state.repository_identity
            or m.code_state_hash != plan.validation.code_state_hash
            or m.command != commands.get(m.command.gate)
        ):
            raise ValueError("receipt does not belong to approved execution plan")
        age = (now - m.finished_at).total_seconds()
        if age < 0:
            raise ValueError("receipt timestamp is in the future")
        # Authenticate and validate every receipt before selection. Within a
        # run/attempt/gate, collector sequence owns order even if the clock
        # regresses; expiration must never revive an earlier passing receipt.
        lineage = (m.runtime_run_id, m.attempt_id, m.command.gate)
        previous = latest.get(lineage)
        if previous is None or m.sequence > previous.sequence:
            latest[lineage] = m
    for m in latest.values():
        age = (now - m.finished_at).total_seconds()
        outcome = m.outcome if m.outcome in {"passed", "failed", "cancelled"} else "unmeasured"
        if age > max_age_seconds:
            expired_gates.add(m.command.gate)
            outcome = "unmeasured"
        else:
            fresh_gates.add(m.command.gate)
        gate = requirements[m.command.gate]
        projected.append(
            ValidationEvidence(
                command_run_id=m.command_run_id,
                gate=gate.gate,
                policy_digest=plan.validation.policy_digest,
                code_state_hash=m.code_state_hash,
                scope_fingerprint=gate.scope_fingerprint,
                targets=gate.targets,
                outcome=outcome,
                finished_at=m.finished_at,
                failure_kind=m.failure_kind if outcome == "failed" else None,
            )
        )
    # A changed source state must first obtain a new immutable execution plan.
    assessment = assess_validation(
        state, plan.validation, projected, **plan.validation.derivation.model_dump()
    )
    expired = expired_gates - fresh_gates
    return ValidationAssessment(
        ready=assessment.ready,
        missing=tuple(g for g in assessment.missing if g not in expired),
        failed=assessment.failed,
        stale=tuple(g.gate for g in plan.validation.gates if g.gate in expired),
        blocked_paths=assessment.blocked_paths,
    )


_pinned_policy = ContextVar("supervised_collector_policy", default=None)


def _collector_sources():
    from pathlib import Path

    from app.models import validation_execution, validation_runner
    from app.validation_runner import catalog

    root = Path(__file__).resolve().parents[1]
    return (
        Path(__file__),
        Path(validation_execution.__file__),
        Path(catalog.__file__),
        Path(validation_runner.__file__),
        *(
            root / name
            for name in (
                "models/guest_observation.py",
                "models/validation_execution.py",
                "validation_runner/guest_evidence.py",
                "validation_runner/guest_channel.py",
                "validation_runner/guest_command.py",
                "validation_runner/guest_systemd.py",
                "validation_runner/guest_service.py",
                "validation_runner/guest_backend.py",
                "validation_runner/guest_boot_proof.py",
                "validation_runner/guest_registry.py",
                "validation_runner/guest_image_slots.py",
                "validation_runner/guest_partition.py",
                "validation_runner/hyper_v.py",
                "validation_runner/cleanup.py",
                "validation_journal/guest_evidence.py",
                "validation_journal/guest_command.py",
                "validation_journal/native_delivery.py",
                "validation_journal/guest_boot.py",
                "validation_journal/guest_cutoff.py",
                "validation_journal/guest_interlock.py",
                "validation_journal/guest_launcher.py",
                "validation_journal/maintenance_watch.py",
                *WORKER_VERIFICATION_SOURCES,
                "validation_runner/collector.py",
                "validation_runner/windows_credential_store.py",
                "self_build/native_validation_state.py",
                "models/development_native.py",
                "models/validation_journal.py",
                "validation_runner/source_transfer.py",
                "validation_runner/source_storage.py",
                "validation_runner/media.py",
                "validation_runner/isolation.py",
                "models/validation_isolation.py",
                "tool_execution/filesystem.py",
            )
        ),
    )


def _collector_policy(paths):
    implementation = sha256()
    for path in paths:
        implementation.update(path.read_text(encoding="utf-8").encode())
    return digest(
        {
            "version": "jarvis-validation-collector-v1",
            "implementation": implementation.hexdigest(),
        }
    )


@contextmanager
def pin_collector_sources():
    """Reuse a policy digest only under live Windows deny-write and deny-delete handles."""
    if os.name != "nt":
        raise ValueError("A supervised controller requires Windows file custody")
    from app.models.development_validation import reuse_path_checks
    from app.self_build.git_observer import pinned_metadata_file
    from app.tool_execution.filesystem import open_directory

    with ExitStack() as stack:
        paths = _collector_sources()
        parents = set()
        for path in dict.fromkeys(paths):
            for parent in reversed(path.parents):
                if parent not in parents:
                    open_directory(stack, parent, internal=True)
                    parents.add(parent)
            stack.enter_context(pinned_metadata_file(path))
        policy = _collector_policy(paths)
        active = True
        owner = get_ident()

        def current():
            if not active or get_ident() != owner:
                raise ValueError("Collector source pins have expired")
            return policy

        token = _pinned_policy.set(current)
        try:
            with reuse_path_checks():
                yield
        finally:
            active = False
            _pinned_policy.reset(token)


def build_execution_plan(state, **derivation):
    """Bind the trusted adapter identities, policy and budgets to the current state."""
    from app.models.validation_execution import CommandDefinition

    validation = plan_validation(state, **derivation)
    pinned = _pinned_policy.get()
    policy = _collector_policy(_collector_sources()) if pinned is None else pinned()
    commands = tuple(
        CommandDefinition(
            gate=g.gate,
            adapter=g.gate + ":v1",
            suite_digest=digest({"gate": g.gate, "targets": g.targets, "policy": policy}),
            policy_fingerprint=policy,
            timeout_seconds=3600 if g.gate == "backend_tests" else 900,
            output_limit_bytes=65536,
            memory_limit_bytes=2147483648,
        )
        for g in validation.gates
    )
    payload = dict(
        schema_version="1.0",
        code_state=state.model_dump(mode="json"),
        validation=validation.model_dump(mode="json"),
        commands=[c.model_dump(mode="json") for c in commands],
    )
    return ExecutionPlan(**payload, execution_plan_hash=digest(payload))
