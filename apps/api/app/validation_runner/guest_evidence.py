"""Authenticate native guest observations; enrollment/containment are host prerequisites.

No service, channel, key or executable runner is installed or configured here.
The host binding and live boundary guard must originate outside candidate authority.
"""

import hmac
import json
from hashlib import sha256

from app.core.errors import DomainError
from app.development_validation.evidence import verify_plan
from app.development_validation.planner import digest
from app.models.guest_observation import GuestCommandBinding, SignedGuestObservation
from app.models.validation_execution import (
    ExecutionMeasurement,
    ResourceMeasurements,
    SignedReceipt,
)
from app.validation_runner.catalog import describe_invocations
from app.validation_runner.isolation import verify_capsule

DOMAIN = b"jarvis-guest-observation-v1\0"


def refuse():
    raise DomainError(
        "GUEST_OBSERVATION_INVALID", "Protected guest evidence requires reconciliation.", 409
    ) from None


def _tag(domain, payload, key):
    if type(key) is not bytes or not 32 <= len(key) <= 64:
        refuse()
    return hmac.new(
        key, domain + json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(), sha256
    ).hexdigest()


def seal_observations(binding, observations, *, key_id, key_provider, authority_check):
    """Protected guest service only; never call with candidate JSON/stdout.

    The native executor supplies these observations after independent kernel and
    service-manager reads. A signature alone does not establish that provenance.
    """
    authority_check()
    value = SignedGuestObservation(
        key_id=key_id, binding=binding, observations=observations, authentication_tag="0" * 64
    )
    try:
        tag = _tag(
            DOMAIN, value.model_dump(mode="json", exclude={"authentication_tag"}), key_provider()
        )
    except Exception:
        refuse()
    authority_check()
    return value.model_copy(update={"authentication_tag": tag})


class GuestEvidenceCollector:
    def __init__(
        self, *, collector_id, key_id, key_provider, guest_keys, boundary_check, authority_check
    ):
        self.collector_id, self.key_id = collector_id, key_id
        self.key_provider, self.keys = key_provider, dict(guest_keys)
        self.boundary_check, self.guard = boundary_check, authority_check
        if any(type(key) is not bytes or not 32 <= len(key) <= 64 for key in self.keys.values()):
            refuse()

    def authenticate(self, raw, *, binding, plan, capsule):
        self.guard()
        try:
            expected = GuestCommandBinding.model_validate(
                binding.model_dump(mode="json")
                if isinstance(binding, GuestCommandBinding)
                else binding
            )
            value = SignedGuestObservation.model_validate(
                raw.model_dump(mode="json") if isinstance(raw, SignedGuestObservation) else raw
            )
            key = self.keys.get((expected.enrollment_id, value.key_id))
            payload = value.model_dump(mode="json", exclude={"authentication_tag"})
            if value.binding != expected or not hmac.compare_digest(
                _tag(DOMAIN, payload, key), value.authentication_tag
            ):
                refuse()
            plan = verify_plan(plan)
            verify_capsule(
                capsule,
                plan,
                owner=expected.owner,
                journal_digest=capsule.journal_digest,
                native_inventory_digest=capsule.inventory_digest,
            )
            selected = next(
                item for item in describe_invocations(plan) if item.gate == expected.gate
            )
            if (
                selected.gate == "repository_integrity"
                or expected.execution_plan_hash != plan.execution_plan_hash
                or expected.capsule_digest != capsule.capsule_digest
                or expected.invocation_digest != selected.invocation_digest
                or len(value.observations) != len(selected.invocations)
                or len({item.invocation_id for item in value.observations})
                != len(value.observations)
            ):
                refuse()
            for index, observed in enumerate(value.observations):
                unit = (
                    "jarvis-validation-"
                    + digest(
                        [
                            expected.owner.model_dump(mode="json"),
                            expected.command_run_id,
                            selected.invocation_digest,
                            index,
                        ]
                    )[:32]
                    + ".service"
                )
                if observed.unit != unit or observed.populated != 0:
                    refuse()
            if (
                sum(item.output_bytes for item in value.observations)
                > selected.command.output_limit_bytes
            ):
                refuse()
        except (ValueError, TypeError, StopIteration, AttributeError):
            refuse()
        # The operator-owned guard must verify current enrollment/boot, original
        # native creation records, protected channel and accepted isolation.
        self.boundary_check(expected)
        self.guard()
        return value, selected

    def measure(self, raw, *, binding, plan, capsule, started_at, finished_at):
        value, selected = self.authenticate(raw, binding=binding, plan=plan, capsule=capsule)
        observed = value.observations
        wall = round((finished_at - started_at).total_seconds() * 1000)
        peak = max(item.peak_memory_bytes for item in observed)
        cpu = sum(item.cpu_time_ms for item in observed)
        if cpu > 360000000:
            refuse()
        overrun = (
            wall > selected.command.timeout_seconds * 1000
            or peak > selected.command.memory_limit_bytes
        )
        normal = all(
            item.exit_code == 0
            and item.native_result == "success"
            and item.oom_kill == 0
            and item.process_limit_events == 0
            for item in observed
        )
        failed = next(
            (item.exit_code for item in observed if item.exit_code not in {None, 0}), None
        )
        if normal and not overrun:
            outcome, exit_code, failure_kind = "passed", 0, None
        elif failed is not None or overrun:
            outcome, exit_code, failure_kind = (
                "failed",
                failed
                if failed is not None
                else (0 if all(item.exit_code == 0 for item in observed) else None),
                "unknown",
            )
        else:
            outcome, exit_code, failure_kind = "unmeasured", None, None
        owner = value.binding.owner
        measurement = ExecutionMeasurement(
            execution_plan_hash=plan.execution_plan_hash,
            validation_plan_hash=plan.validation.plan_hash,
            repository_identity=plan.code_state.repository_identity,
            code_state_hash=plan.validation.code_state_hash,
            command=selected.command,
            task_id=owner.task_id,
            runtime_run_id=owner.runtime_run_id,
            attempt_id=owner.attempt_id,
            command_run_id=value.binding.command_run_id,
            sequence=1,
            started_at=started_at,
            finished_at=finished_at,
            outcome=outcome,
            exit_code=exit_code,
            failure_kind=failure_kind,
            resources=ResourceMeasurements(
                wall_time_ms=wall, cpu_time_ms=cpu, peak_memory_bytes=peak
            ),
            stdout_digest=digest(
                ["guest-output-digests-v1", "stdout", [item.stdout_digest for item in observed]]
            ),
            stderr_digest=digest(
                ["guest-output-digests-v1", "stderr", [item.stderr_digest for item in observed]]
            ),
            output_bytes=sum(item.output_bytes for item in observed),
            output_truncated=False,
            diagnostic_codes=() if outcome == "passed" else ("unknown",),
            guest_binding_digest=digest(value.binding.model_dump(mode="json")),
            native_observation_digest=digest(
                value.model_dump(mode="json", exclude={"authentication_tag"})
            ),
        )
        return measurement

    def capture(self, raw, *, binding, plan, capsule, started_at, finished_at):
        measurement = self.measure(
            raw,
            binding=binding,
            plan=plan,
            capsule=capsule,
            started_at=started_at,
            finished_at=finished_at,
        )
        receipt = SignedReceipt(
            collector_id=self.collector_id,
            key_id=self.key_id,
            measurement=measurement,
            authentication_tag="0" * 64,
        )
        self.guard()
        self.boundary_check(GuestCommandBinding.model_validate(binding))
        try:
            tag = _tag(
                b"jarvis-validation-receipt-v1\0",
                receipt.model_dump(mode="json", exclude={"authentication_tag"}),
                self.key_provider(),
            )
        except Exception:
            refuse()
        self.guard()
        self.boundary_check(GuestCommandBinding.model_validate(binding))
        return receipt.model_copy(update={"authentication_tag": tag})
