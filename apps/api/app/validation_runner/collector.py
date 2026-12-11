"""Outside-candidate output capture and the fixed host-native integrity gate.

QuarantinedEvidenceCollector cannot assert an exit or produce passing evidence.
NativeIntegrityCollector checks only native source/metadata, never candidate code.
Neither class is a configured production isolated test-execution adapter.
"""

import hmac
import json
from hashlib import sha256
from itertools import islice

from app.core.errors import DomainError
from app.models.validation_execution import ExecutionMeasurement, SignedReceipt


def sign_measurement(measurement, *, collector_id, key_id, key_provider, authority_check):
    provisional = SignedReceipt(
        collector_id=collector_id,
        key_id=key_id,
        measurement=measurement,
        authentication_tag="0" * 64,
    )
    authority_check()
    try:
        key = key_provider()
        if type(key) is not bytes or not 32 <= len(key) <= 64:
            raise ValueError("invalid key")
    except Exception:
        raise DomainError(
            "COLLECTOR_KEY_UNAVAILABLE", "Collector credential unavailable.", 503
        ) from None
    payload = provisional.model_dump(mode="json", exclude={"authentication_tag"})
    tag = hmac.new(
        key,
        b"jarvis-validation-receipt-v1\0"
        + json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
        sha256,
    ).hexdigest()
    authority_check()
    return provisional.model_copy(update={"authentication_tag": tag})


class QuarantinedEvidenceCollector:
    def __init__(self, *, collector_id, key_id, key_provider, authority_check):
        # Operator-owned service configuration; never provided by candidate tools.
        self.collector_id = collector_id
        self.key_id = key_id
        self._key_provider = key_provider
        self._guard = authority_check

    def capture(
        self,
        *,
        plan,
        owner,
        command,
        command_run_id,
        started_at,
        finished_at,
        stdout,
        stderr,
        capsule,
        journal_digest,
        native_inventory_digest,
        sequence=1,
    ):
        from app.development_validation.evidence import verify_plan
        from app.models.validation_execution import ResourceMeasurements

        plan = verify_plan(plan)
        from app.validation_runner.isolation import verify_capsule

        verify_capsule(
            capsule,
            plan,
            owner=owner,
            journal_digest=journal_digest,
            native_inventory_digest=native_inventory_digest,
        )
        if command not in plan.commands:
            raise ValueError("COLLECTOR_COMMAND_MISMATCH")
        self._guard()
        retained, truncated = 0, False

        def output_hash(chunks):
            nonlocal retained, truncated
            result = sha256()
            for index, chunk in enumerate(islice(chunks, 4097)):
                self._guard()
                if index == 4096 or type(chunk) is not bytes or len(chunk) > 65536:
                    raise ValueError("COLLECTOR_CHUNK_LIMIT")
                take = min(len(chunk), command.output_limit_bytes - retained)
                result.update(chunk[:take])
                retained += take
                truncated |= take != len(chunk)
                if truncated:
                    break
            else:
                return result.hexdigest()
            return result.hexdigest()

        stdout_digest, stderr_digest = output_hash(stdout), output_hash(stderr)
        measurement = ExecutionMeasurement(
            execution_plan_hash=plan.execution_plan_hash,
            validation_plan_hash=plan.validation.plan_hash,
            repository_identity=plan.code_state.repository_identity,
            code_state_hash=plan.validation.code_state_hash,
            command=command,
            task_id=owner.task_id,
            runtime_run_id=owner.runtime_run_id,
            attempt_id=owner.attempt_id,
            command_run_id=command_run_id,
            sequence=sequence,
            started_at=started_at,
            finished_at=finished_at,
            outcome="unmeasured",
            resources=ResourceMeasurements(
                wall_time_ms=round((finished_at - started_at).total_seconds() * 1000)
            ),
            stdout_digest=stdout_digest,
            stderr_digest=stderr_digest,
            output_bytes=retained,
            output_truncated=truncated,
            diagnostic_codes=("output_truncated",) if truncated else ("unknown",),
        )
        return sign_measurement(
            measurement,
            collector_id=self.collector_id,
            key_id=self.key_id,
            key_provider=self._key_provider,
            authority_check=self._guard,
        )


class NativeIntegrityCollector:
    """The fixed host-native gate; never executes repository tests or scripts."""

    def __init__(self, *, reader, collector_id, key_id, key_provider, authority_check):
        from app.self_build.native_validation_state import NativeValidationStateReader

        if type(reader) is not NativeValidationStateReader:
            raise ValueError("native integrity requires the existing protected state reader")
        self.reader, self.collector_id, self.key_id = reader, collector_id, key_id
        self.key_provider, self.guard = key_provider, authority_check

    def capture(self, actor, workspace_id, *, plan, owner, command_run_id, started_at):
        from datetime import UTC, datetime

        from app.development_validation.evidence import verify_plan
        from app.development_validation.planner import digest
        from app.models.validation_execution import ResourceMeasurements
        from app.models.validation_journal import JournalOwner

        self.guard()
        plan = verify_plan(plan)
        owner = JournalOwner.model_validate(owner.model_dump(mode="json"))
        command = next(
            (item for item in plan.commands if item.gate == "repository_integrity"), None
        )
        repository = self.reader.service.repository
        with repository.sessions() as session:
            row = repository.lookup(session, workspace_id)
            if (
                row is None
                or command is None
                or (
                    row.id,
                    row.task_id,
                    row.runtime_run_id,
                    row.worker_id,
                    row.lease_fingerprint,
                    row.actor_id,
                )
                != (
                    owner.workspace_id,
                    owner.task_id,
                    owner.runtime_run_id,
                    owner.worker_id,
                    owner.lease_fingerprint,
                    actor.actor_id,
                )
            ):
                raise DomainError(
                    "NATIVE_INTEGRITY_OWNER_CHANGED", "Original native owner is required.", 409
                )
            native_command = self.reader.command_for_workspace(row, session)

        def measured(state, history, preview, native_guard):
            lineage = history.current.plan.preparation.plan.proposal.lineage
            if state != plan.code_state or (
                lineage.actor_id,
                lineage.runtime_run_id,
                lineage.attempt_id,
                lineage.worker_id,
            ) != (actor.actor_id, owner.runtime_run_id, owner.attempt_id, owner.worker_id):
                raise DomainError(
                    "NATIVE_INTEGRITY_STATE_CHANGED",
                    "Exact native source and attempt are required.",
                    409,
                )

            def guard():
                self.guard()
                native_guard()

            guard()
            finished_at = datetime.now(UTC)
            measurement = ExecutionMeasurement(
                execution_plan_hash=plan.execution_plan_hash,
                validation_plan_hash=plan.validation.plan_hash,
                repository_identity=state.repository_identity,
                code_state_hash=plan.validation.code_state_hash,
                command=command,
                task_id=owner.task_id,
                runtime_run_id=owner.runtime_run_id,
                attempt_id=owner.attempt_id,
                command_run_id=command_run_id,
                sequence=1,
                started_at=started_at,
                finished_at=finished_at,
                outcome="passed",
                exit_code=0,
                resources=ResourceMeasurements(
                    wall_time_ms=round((finished_at - started_at).total_seconds() * 1000)
                ),
                stdout_digest=sha256(b"").hexdigest(),
                stderr_digest=sha256(b"").hexdigest(),
                output_bytes=0,
                output_truncated=False,
                native_observation_digest=digest(
                    {
                        "source": history.source_snapshot.model_dump(mode="json"),
                        "native_commit": history.current.model_dump(mode="json"),
                        "native_recovery": preview.model_dump(mode="json"),
                        "code_state": state.model_dump(mode="json"),
                    }
                ),
            )
            return sign_measurement(
                measurement,
                collector_id=self.collector_id,
                key_id=self.key_id,
                key_provider=self.key_provider,
                authority_check=guard,
            )

        return self.reader.capture(actor, workspace_id, native_command, finalize=measured)
