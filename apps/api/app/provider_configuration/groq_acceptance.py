"""One exact operator-approved Groq call; never normal activation or automatic retry."""

import asyncio
import json
from datetime import UTC, timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
from sqlalchemy import or_, select

from app.autonomous_worker.provisioning import _find_permission
from app.core.errors import DomainError
from app.db.models import AgentPermissionAssignmentRow, IdentityAgentRow, SystemStateRow
from app.model_providers.groq_rate_limits import (
    RateBlocked,
    _at,
    apply_limits,
    bootstrap_state,
    complete,
    parse_headers,
    rejected,
    reserve,
    uncertain,
)
from app.models.ai_capacity import GROQ_ONBOARDING_ACCOUNT
from app.models.groq_acceptance import (
    GroqAcceptancePlan,
    GroqAcceptanceView,
    GroqSmokeMeasurement,
)
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.model_benchmark import GroqSmokeResult
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL
from app.provider_configuration.groq_repository import (
    GroqAcceptanceRow,
    GroqRateStateRow,
    GroqRepository,
    rate_scope,
)
from app.provider_configuration.owner_qualification import billing_blocked
from app.self_build.policy import digest


def policy_digest():
    root = Path(__file__).resolve().parents[1]
    # This rare operator action pins the full application closure, including
    # authorization, transactions and configuration; it never runs while idle.
    return digest(
        {
            path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*.py"))
        }
    )


def request_body(model):
    return {
        "model": model,
        "messages": [{"role": "user", "content": 'Return exactly the JSON object {"ok":true}.'}],
        "stream": False,
        "temperature": 0,
        "reasoning_effort": "low",
        "max_completion_tokens": 512,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "jarvis_acceptance",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"ok": {"type": "boolean"}},
                    "required": ["ok"],
                    "additionalProperties": False,
                },
            },
        },
    }


class GroqAcceptanceService:
    def __init__(self, app, *, activation=None):
        self.app = app
        self.activation = activation
        self.repository = GroqRepository(app)
        self.configuration = app.state.provider_configuration_service
        self.loaded_policy_digest = policy_digest()

    def _fence(self, session, actor, plan, approved=False):
        self.configuration.authorize(actor, session)
        now = self.repository.now()
        evidence = plan.evidence
        if evidence.account_id == GROQ_ONBOARDING_ACCOUNT:
            raise DomainError(
                "GROQ_ACCEPTANCE_APPROVAL_REQUIRED",
                "Independently verified Groq account evidence is required.",
                403,
            )
        if (
            self.app.state.settings.verified_cloud_execution_allowed
            or session.get(SystemStateRow, 1).emergency_stop
        ):
            raise DomainError(
                "GROQ_ACCEPTANCE_DISABLED",
                "Acceptance requires emergency stop off and ongoing inference disabled.",
                409,
            )
        existing = self.configuration.repository.read(session, plan.provider_name)
        if (
            not existing
            or existing[0].revision != plan.profile_revision
            or existing[0].private_digest != plan.profile_digest
            or existing[1].enabled
        ):
            raise DomainError(
                "GROQ_ACCEPTANCE_BINDING_CHANGED",
                "The approved provider configuration changed.",
                409,
            )
        row, configuration = existing
        if (
            configuration.integration != "groq"
            or configuration.removed
            or configuration.standing_route_disabled
            or billing_blocked(session, row)
            or (
                configuration.selected_model != evidence.model
                and not (
                    not configuration.selected_model
                    and evidence.model == GROQ_REASONING_DIAGNOSTIC_MODEL
                )
            )
            or not row.encrypted_credential
        ):
            raise DomainError(
                "GROQ_ACCEPTANCE_BINDING_CHANGED",
                "The Groq credential or model binding is unavailable.",
                409,
            )
        if not evidence.verified_at <= now < min(
            evidence.valid_until, plan.expires_at
        ) or now - evidence.verified_at > timedelta(minutes=15):
            raise DomainError(
                "GROQ_ACCEPTANCE_EXPIRED",
                "Current independently verified Free-account evidence is required.",
                409,
            )
        if (
            plan.policy_digest != self.loaded_policy_digest
            or self.loaded_policy_digest != policy_digest()
            or plan.request_body != request_body(evidence.model)
        ):
            raise DomainError(
                "GROQ_ACCEPTANCE_BINDING_CHANGED",
                "Acceptance policy or exact request changed.",
                409,
            )
        key = self.configuration.open_credential(row, configuration)
        if (
            self.configuration.credential_vault is not None
            and key.get_secret_value() in plan.model_dump_json()
        ):
            raise DomainError(
                "MODEL_CREDENTIAL_IN_METADATA", "Keep credentials out of account evidence.", 422
            )
        if sha256(key.get_secret_value().encode()).hexdigest() != evidence.credential_fingerprint:
            raise DomainError(
                "GROQ_ACCEPTANCE_BINDING_CHANGED",
                "Credential fingerprint differs from verified evidence.",
                409,
            )
        if approved:
            decision = self.app.state.identity_service.check_permission_resource_access(
                actor.actor_id, "models.accept_once", "model_acceptance", plan.id, session=session
            )
            if not decision.allowed:
                raise DomainError(
                    "GROQ_ACCEPTANCE_PERMISSION_DENIED",
                    "Exact-request acceptance permission is required.",
                    403,
                )
        return key

    def _retain_acceptance(self, session, prior, profile, now):
        # Unresolved outcomes stay terminal. A current success stays suppressed.
        # An expired or unbound success may be replaced without clearing the ledger.
        if prior.status in {"dispatch_started", "uncertain", "failed"}:
            return True
        if prior.status in {"prepared", "approved"}:
            return now < prior.plan.expires_at
        if prior.status != "succeeded":
            return True
        evidence = prior.plan.evidence
        if not (
            now < prior.plan.expires_at
            and evidence.verified_at <= now < evidence.valid_until
            and prior.plan.profile_revision == profile.revision
            and prior.plan.profile_digest == profile.private_digest
        ):
            return False
        current = self.configuration.repository.read(session, prior.plan.provider_name)
        if current is None or not current[0].encrypted_credential:
            return False
        key = self.configuration.open_credential(current[0], current[1])
        return (
            sha256(key.get_secret_value().encode()).hexdigest() == evidence.credential_fingerprint
        )

    def prepare(self, actor, body):
        now = self.repository.now()
        with self.app.state.task_leases._write() as session:
            self.configuration.authorize(actor, session)
            if self.loaded_policy_digest != policy_digest():
                raise DomainError(
                    "GROQ_ACCEPTANCE_BINDING_CHANGED",
                    "Restart the service after runtime policy changes.",
                    409,
                )
            existing = self.configuration.repository.read(session, body.provider_name)
            if not existing or existing[0].revision != body.expected_revision:
                raise DomainError(
                    "GROQ_ACCEPTANCE_BINDING_CHANGED", "Refresh the provider configuration.", 409
                )
            scope = rate_scope(body.account_evidence.account_id, body.account_evidence.model)
            row = session.scalar(
                select(GroqAcceptanceRow).where(GroqAcceptanceRow.scope_key == scope)
            )
            if row is not None:
                _, prior = self.repository.acceptance(session, row.id)
                if self._retain_acceptance(session, prior, existing[0], now):
                    return prior
            identifier = row.id if row is not None else "groq-accept-" + uuid4().hex
            plan = GroqAcceptancePlan(
                id=identifier,
                provider_name=body.provider_name,
                profile_revision=existing[0].revision,
                profile_digest=existing[0].private_digest,
                evidence=body.account_evidence,
                created_at=now,
                expires_at=min(now + timedelta(minutes=5), body.account_evidence.valid_until),
                token_reservation=min(
                    body.account_evidence.limits.tpm, body.account_evidence.limits.tpd
                ),
                request_body=request_body(body.account_evidence.model),
                policy_digest=self.loaded_policy_digest,
            )
            self._fence(session, actor, plan)
            if plan.token_reservation < 1024:
                raise DomainError(
                    "GROQ_ACCEPTANCE_TOKEN_BOUND",
                    "Verified capacity cannot bound the fixed acceptance request.",
                    409,
                )
            view = GroqAcceptanceView(
                id=identifier,
                plan=plan,
                plan_hash=digest(plan.model_dump(mode="json")),
                status="prepared",
            )
            if row is None:
                row = GroqAcceptanceRow(id=identifier, scope_key=scope)
            self.repository.write(session, row, view, "acceptance", actor.actor_id)
        self.app.state.repository.refresh_event_cursor()
        return view

    def get(self, actor, identifier):
        with self.repository.sessions() as session:
            self.configuration.authorize(actor, session)
            return self.repository.acceptance(session, identifier)[1]

    def benchmark_history(self, actor) -> list[GroqSmokeResult]:
        with self.repository.sessions() as session:
            self.configuration.authorize(actor, session)
            runs = []
            for identifier in self.repository.recent_acceptance_ids(session, limit=50):
                _, run = self.repository.acceptance(session, identifier)
                model = run.plan.evidence.model
                if run.plan.request_body != request_body(model):
                    continue
                measurement = run.smoke_measurement if run.status == "succeeded" else None
                runs.append(
                    GroqSmokeResult(
                        id=identifier,
                        model=model,
                        created_at=run.plan.created_at,
                        plan_hash=run.plan_hash,
                        policy_digest=run.plan.policy_digest,
                        status=run.status,
                        result_code=run.result_code,
                        score=1 if measurement is not None else None,
                        measurement=measurement,
                        quota_observation=run.quota_observation,
                    )
                )
            return runs

    def approve(self, actor, identifier, expected_hash):
        with self.repository.sessions() as session:
            _, view = self.repository.acceptance(session, identifier)
            self._fence(session, actor, view.plan)
            if expected_hash != view.plan_hash:
                raise DomainError(
                    "GROQ_ACCEPTANCE_HASH_MISMATCH", "Approve the current exact request hash.", 409
                )
            if view.status != "prepared":
                return view
        identity = self.app.state.identity_service
        permission = _find_permission(identity, "models.accept_once")
        if permission is None:
            permission = identity.create_definition(
                "permission",
                CreatePermissionRequest(
                    stable_key="models.accept_once",
                    display_name="Approve one exact Groq request",
                    resource_type="model_acceptance",
                    action="accept_once",
                ),
            )
        if (
            not permission.is_enabled
            or permission.resource_type != "model_acceptance"
            or permission.action != "accept_once"
        ):
            raise DomainError(
                "PERMISSION_SCOPE_MISMATCH",
                "Acceptance permission definition is incompatible.",
                409,
            )
        issued = None
        try:
            issued = identity.assign_permission(
                actor.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="model_acceptance",
                    resource_id=identifier,
                    expires_at=view.plan.expires_at,
                    assigned_by=actor.actor_id,
                    reason="Explicit approval of exact one-request plan " + expected_hash,
                ),
            )
        except DomainError as error:
            if error.code != "DUPLICATE_ASSIGNMENT":
                raise
        with self.app.state.task_leases._write() as session:
            row, current = self.repository.acceptance(session, identifier)
            self._fence(session, actor, current.plan, approved=True)
            if current.plan_hash != expected_hash or current.status != "prepared":
                raise DomainError(
                    "GROQ_ACCEPTANCE_BINDING_CHANGED",
                    "Acceptance changed before approval committed.",
                    409,
                )
            now = self.repository.now()
            if issued is not None:
                grant = session.get(AgentPermissionAssignmentRow, issued.id)
            else:
                grant = session.scalar(
                    select(AgentPermissionAssignmentRow)
                    .where(
                        AgentPermissionAssignmentRow.agent_id == actor.actor_id,
                        AgentPermissionAssignmentRow.permission_id == permission.id,
                        AgentPermissionAssignmentRow.resource_type == "model_acceptance",
                        AgentPermissionAssignmentRow.resource_id == identifier,
                        AgentPermissionAssignmentRow.revoked_at.is_(None),
                        AgentPermissionAssignmentRow.effect == "allow",
                        AgentPermissionAssignmentRow.starts_at <= now,
                        or_(
                            AgentPermissionAssignmentRow.expires_at.is_(None),
                            AgentPermissionAssignmentRow.expires_at > now,
                        ),
                    )
                    .order_by(AgentPermissionAssignmentRow.starts_at.desc())
                )
            expires_at = grant.expires_at if grant is not None else None
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if (
                grant is None
                or grant.revoked_at is not None
                or (expires_at is not None and expires_at <= now)
            ):
                raise DomainError(
                    "GROQ_ACCEPTANCE_PERMISSION_DENIED",
                    "The exact approval grant is no longer active.",
                    403,
                )
            approved = current.model_copy(
                update={
                    "status": "approved",
                    "approved_actor_id": actor.actor_id,
                    "approved_actor_version": session.get(IdentityAgentRow, actor.actor_id).version,
                    "approval_grant_id": grant.id,
                }
            )
            self.repository.write(session, row, approved, "acceptance", actor.actor_id)
        self.app.state.repository.refresh_event_cursor()
        return approved

    def _approved_fence(self, session, actor, view):
        activation = (
            self.app.state.provider_runtime_controls
            if self.configuration.credential_vault is None
            else self.activation
        )
        if activation is None or not activation.verified_cloud_requested:
            raise DomainError(
                "GROQ_ACCEPTANCE_DISABLED",
                "Host activation is required for the Groq acceptance request.",
                409,
            )
        if (
            view.approved_actor_id != actor.actor_id
            or session.get(IdentityAgentRow, actor.actor_id).version != view.approved_actor_version
        ):
            raise DomainError("GROQ_ACCEPTANCE_BINDING_CHANGED", "Approving identity changed.", 409)
        key = self._fence(session, actor, view.plan, approved=True)
        decision = self.app.state.identity_service.check_permission_resource_access(
            actor.actor_id, "models.accept_once", "model_acceptance", view.id, session=session
        )
        if f"direct:{view.approval_grant_id}" not in decision.matched_grants:
            raise DomainError(
                "GROQ_ACCEPTANCE_PERMISSION_DENIED",
                "The exact approval grant is no longer active.",
                403,
            )
        return key

    async def execute(self, actor, identifier, expected_hash, *, client=None):
        with self.app.state.task_leases._write() as session:
            self.configuration.authorize(actor, session)
            row, view = self.repository.acceptance(session, identifier)
            if view.plan_hash != expected_hash:
                raise DomainError(
                    "GROQ_ACCEPTANCE_HASH_MISMATCH", "Exact request hash differs.", 409
                )
            if view.status in {"dispatch_started", "succeeded", "failed", "uncertain"}:
                return view
            if view.status != "approved":
                raise DomainError(
                    "GROQ_ACCEPTANCE_APPROVAL_REQUIRED",
                    "Explicit exact-request approval is required.",
                    403,
                )
            key = self._approved_fence(session, actor, view)
            started = view.model_copy(update={"status": "dispatch_started"})
            now = self.repository.now()
            existing_rate = session.get(GroqRateStateRow, row.scope_key)
            if existing_rate is None:
                reservation_id = identifier
                state = bootstrap_state(
                    view.plan.evidence.limits,
                    identifier,
                    now,
                    view.plan.token_reservation,
                )
                rate = GroqRateStateRow(scope_key=row.scope_key, acceptance_id=identifier)
            else:
                # Renewal keeps the existing ledger and accounts for pending reservations.
                rate, state = self.repository.rate(session, row.scope_key)
                reservation_id = view.plan_hash
                try:
                    # Apply elapsed resets before bounding the renewal reservation.
                    # Pending reservations stay reserved and still consume restored capacity.
                    state = apply_limits(_at(state, now), view.plan.evidence.limits)
                    token_bound = view.plan.token_reservation
                    if state.remote_tpm_remaining is not None:
                        token_bound = min(token_bound, state.remote_tpm_remaining)
                    if token_bound < 1024:
                        raise RateBlocked(["provider_tpm"])
                    state = reserve(state, reservation_id, now, token_bound)
                except RateBlocked as error:
                    raise DomainError(
                        "GROQ_ACCEPTANCE_QUOTA",
                        "Current Groq capacity cannot reserve the renewal request.",
                        409,
                    ) from error
                rate.acceptance_id = identifier
            self.repository.write(session, rate, state, "rate", actor.actor_id)
            self.repository.write(session, row, started, "acceptance", actor.actor_id)
        self.app.state.repository.refresh_event_cursor()
        owned = client is None
        if owned:
            client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=20)
        outcome = "uncertain"
        code = "outcome_unknown"
        initialized = False
        quota_observation = None
        measurement = None
        settlement = ("uncertain", None, None)
        try:
            async with asyncio.timeout(30):
                with self.repository.sessions() as session:
                    self._approved_fence(session, actor, started)
                request_started = perf_counter()
                async with client.stream(
                    "POST",
                    view.plan.endpoint,
                    json=view.plan.request_body,
                    headers={
                        "Authorization": "Bearer " + key.get_secret_value(),
                        "Accept-Encoding": "identity",
                    },
                    follow_redirects=False,
                    timeout=20,
                ) as response:
                    observed = self.repository.now()
                    raw = bytearray()
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > 262144:
                            raise ValueError
                        raw.extend(chunk)
                    latency_ms = round((perf_counter() - request_started) * 1000)
                    if response.status_code == 429:
                        settlement = ("rejected", observed, dict(response.headers))
                        outcome, code = "failed", "provider_429"
                    elif response.status_code != 200:
                        settlement = None
                        outcome, code = "failed", "provider_rejected"
                    else:
                        body = json.loads(raw)
                        if key.get_secret_value() in json.dumps(body):
                            raise ValueError
                        usage = body["usage"]
                        numbers = [
                            usage[name]
                            for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                        ]
                        if (
                            any(type(number) is not int or number < 0 for number in numbers)
                            or numbers[2] != sum(numbers[:2])
                            or numbers[2] > view.plan.token_reservation
                            or numbers[1] > view.plan.request_body["max_completion_tokens"]
                        ):
                            raise ValueError
                        if (
                            body["model"] != view.plan.evidence.model
                            or len(body["choices"]) != 1
                            or body["choices"][0]["finish_reason"] != "stop"
                        ):
                            raise ValueError
                        answer = json.loads(
                            body["choices"][0]["message"]["content"],
                            object_pairs_hook=tuple,
                        )
                        if (
                            not isinstance(answer, tuple)
                            or len(answer) != 1
                            or answer[0][0] != "ok"
                            or answer[0][1] is not True
                        ):
                            raise ValueError
                        try:
                            headers = parse_headers(response.headers, observed)
                            quota_observation = headers
                        except ValueError:
                            headers = None
                        settlement = ("complete", observed, (numbers[2], headers))
                        measurement = GroqSmokeMeasurement(
                            observed_at=observed,
                            latency_ms=latency_ms,
                            input_tokens=numbers[0],
                            output_tokens=numbers[1],
                            response={"ok": answer[0][1]},
                        )
                        outcome, code = "succeeded", "acceptance_ok"
        except DomainError:
            settlement = None
            outcome, code = "failed", "authority_revoked_before_send"
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            settlement = None
            outcome, code = "failed", "provider_response_invalid"
        except (httpx.HTTPError, TimeoutError, OSError):
            settlement = ("uncertain", None, None)
            outcome, code = "uncertain", "outcome_unknown"
        finally:
            if owned:
                await client.aclose()
        with self.app.state.task_leases._write() as session:
            row, current = self.repository.acceptance(session, identifier)
            if current.status != "dispatch_started" or current.plan_hash != expected_hash:
                raise DomainError(
                    "GROQ_ACCEPTANCE_BINDING_CHANGED",
                    "Acceptance outcome cannot replace different authority.",
                    409,
                )
            # Reload so a concurrent settlement is not replaced by the pre-HTTP snapshot.
            rate, state = self.repository.rate(session, row.scope_key)
            now = self.repository.now()
            try:
                if settlement is not None and settlement[0] == "complete":
                    actual_tokens, headers = settlement[2]
                    state = complete(
                        state,
                        reservation_id,
                        now,
                        actual_tokens,
                        headers,
                        observed_at=settlement[1],
                    )
                    initialized = not state.unknown_provider_capacity
                    if not initialized:
                        code = "quota_headers_missing_or_invalid"
                elif settlement is not None and settlement[0] == "rejected":
                    # Advance the ledger at settlement time; keep Retry-After on the response time.
                    state = rejected(
                        state,
                        reservation_id,
                        now,
                        settlement[2],
                        observed_at=settlement[1],
                    )
                elif settlement is not None and settlement[0] == "uncertain":
                    state = uncertain(state, reservation_id, now)
            except (RateBlocked, ValueError, KeyError):
                rate, state = self.repository.rate(session, row.scope_key)
                initialized = False
                if outcome == "succeeded":
                    outcome, code = "failed", "provider_response_invalid"
            result = started.model_copy(
                update={
                    "status": outcome,
                    "result_code": code,
                    "initialized_capacity": initialized,
                    "quota_observation": quota_observation,
                    "smoke_measurement": measurement,
                }
            )
            self.repository.write(session, rate, state, "rate", actor.actor_id)
            self.repository.write(session, row, result, "acceptance", actor.actor_id)
            if initialized and self.configuration.credential_vault is None:
                self._resume_saved_qualification(session, actor, view.plan)
        self.app.state.repository.refresh_event_cursor()
        return result

    def _resume_saved_qualification(self, session, actor, plan):
        from app.provider_configuration.onboarding import queue_discovery
        from app.provider_configuration.repository import ProviderOnboardingRow

        if plan.evidence.model != GROQ_REASONING_DIAGNOSTIC_MODEL:
            return
        current = self.configuration.repository.read(session, plan.provider_name)
        job = session.get(ProviderOnboardingRow, plan.provider_name, with_for_update=True)
        if (
            current is None
            or current[0].revision != plan.profile_revision
            or current[0].private_digest != plan.profile_digest
            or job is None
            or job.revision != plan.profile_revision
            or job.actor_id != actor.actor_id
            or job.claim_token is not None
            or not job.live_test
            or job.live_test.get("reason") != "groq_free_account_evidence_required"
        ):
            return
        queue_discovery(
            self.configuration,
            session,
            current[0],
            actor.actor_id,
            self.repository.now(),
            qualify=True,
        )
