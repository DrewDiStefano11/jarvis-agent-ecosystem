"""Compose saved configuration and durable observations without probing providers."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db.models import AuditEventRow, ModelExecutionRow
from app.model_evaluation.screening_history import ManualModelTestRunRow
from app.model_providers.errors import ErrorCategory
from app.models.model_pool import ModelActivity, ModelPool, ModelPoolEntry

_RATE_ERRORS = {ErrorCategory.TEMPORARY_RATE_LIMIT, ErrorCategory.HARD_QUOTA_EXHAUSTED}
_SETTLED_REJECTIONS = _RATE_ERRORS | {
    ErrorCategory.AUTHENTICATION_FAILURE,
    ErrorCategory.INVALID_MODEL_REQUEST,
    ErrorCategory.MODEL_UNAVAILABLE,
}


@dataclass(frozen=True)
class Observation:
    at: datetime
    settled_at: datetime | None = None
    succeeded: int = 0
    failed: int = 0
    unsettled: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    token_source: str | None = None
    latency_ms: float | None = None
    rate_limited: bool = False


def _utc(value):
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def activity(source, observations, now):
    windows = []
    for days in (1, 7):
        rows = [row for row in observations if now - timedelta(days=days) <= row.at <= now]
        succeeded = sum(row.succeeded for row in rows)
        failed = sum(row.failed for row in rows)
        unsettled = sum(row.unsettled for row in rows)
        latencies = [row.latency_ms for row in rows if row.latency_ms is not None]
        tokens = {}
        for provenance in ("reported", "estimated", "recorded"):
            for field in ("input_tokens", "output_tokens"):
                values = [
                    getattr(row, field)
                    for row in rows
                    if row.token_source == provenance and getattr(row, field) is not None
                ]
                tokens[f"{provenance}_{field}"] = sum(values) if values else None

        windows.append(
            ModelActivity(
                source=source,
                window_days=days,
                recorded=succeeded + failed + unsettled,
                succeeded=succeeded,
                failed=failed,
                unsettled=unsettled,
                mean_latency_ms=sum(latencies) / len(latencies) if latencies else None,
                latency_samples=len(latencies),
                last_success_at=max(
                    (row.settled_at for row in rows if row.succeeded and row.settled_at),
                    default=None,
                ),
                last_failure_at=max(
                    (row.settled_at for row in rows if row.failed and row.settled_at), default=None
                ),
                last_rate_limit_at=max(
                    (row.settled_at for row in rows if row.rate_limited and row.settled_at),
                    default=None,
                ),
                **tokens,
            )
        )
    return windows


def _native_observations(session, start, now):
    execution = ModelExecutionRow
    event = AuditEventRow
    payload = event.payload["payload"]
    recent = execution.updated_at.between(start, now)
    failures = defaultdict(lambda: defaultdict(set))
    for execution_id, slot, provider, model, category in session.execute(
        select(
            execution.execution_id,
            payload["requestCount"].as_integer(),
            payload["provider"].as_string(),
            payload["model"].as_string(),
            payload["failureCategory"].as_string(),
        )
        .join_from(execution, event, payload["executionId"].as_string() == execution.execution_id)
        .where(recent, event.event_type == "model.call.failed", event.timestamp <= now)
    ):
        if slot is not None:
            failures[execution_id][slot].add((provider, model, category))

    rows = session.execute(
        select(
            execution.execution_id,
            execution.provider,
            execution.model,
            execution.updated_at,
            execution.request_count,
            execution.result_hash,
            execution.input_tokens,
            execution.output_tokens,
            execution.latency_ms,
        ).where(recent, execution.request_count > 0)
    )
    models = defaultdict(list)
    unattributed = []
    for (
        execution_id,
        provider,
        model,
        updated,
        count,
        result_hash,
        inputs,
        outputs,
        latency,
    ) in rows:
        # Only the final result identifies its provider/model. Earlier attempts
        # may have fallen back elsewhere. Multi-call totals cannot be split.
        at = _utc(updated)
        settled = 0
        has_result = bool(result_hash and provider and model)
        if has_result:
            measured = count == 1
            models[(provider, model)].append(
                Observation(
                    at=at,
                    settled_at=at,
                    succeeded=1,
                    input_tokens=inputs if measured else None,
                    output_tokens=outputs if measured else None,
                    token_source="recorded",
                    latency_ms=float(latency) if measured and latency is not None else None,
                )
            )
            settled += 1
        for slot, evidence in failures.get(execution_id, {}).items():
            # Conflicting evidence and ambiguous transport failures leave this
            # slot unsettled. The final result takes precedence for its slot.
            if not 1 <= slot <= count - int(has_result) or len(evidence) != 1:
                continue
            failed_provider, failed_model, category = next(iter(evidence))
            if not failed_provider or not failed_model or category not in _SETTLED_REJECTIONS:
                continue
            models[(failed_provider, failed_model)].append(
                Observation(
                    at=at,
                    settled_at=at,
                    failed=1,
                    rate_limited=category in _RATE_ERRORS,
                )
            )
            settled += 1
        if count > settled:
            unattributed.append(Observation(at=at, unsettled=count - settled))
    return models, unattributed


def _manual_observations(history, session, actor, start, now):
    table = ManualModelTestRunRow
    rows = session.scalars(
        select(table).where(table.actor_id == actor.actor_id, table.started_at.between(start, now))
    )
    models = defaultdict(list)
    for row in rows:
        run = history._summary(row, now)
        measured = run.measurement
        quality = measured.usage_quality if measured else None
        provenance = {"exact": "reported", "estimated": "estimated"}.get(quality)
        models[(run.provider_name, run.integration, run.model)].append(
            Observation(
                at=run.started_at,
                settled_at=run.finished_at,
                succeeded=int(run.status == "completed"),
                failed=int(run.status == "failed"),
                unsettled=int(run.status in {"running", "interrupted"}),
                input_tokens=measured.input_tokens if provenance else None,
                output_tokens=measured.output_tokens if provenance else None,
                token_source=provenance,
                latency_ms=measured.latency_ms if run.status == "completed" and measured else None,
                rate_limited=bool(measured and measured.error_category in _RATE_ERRORS),
            )
        )
    return models


def _hosted_entries(profile, onboarding):
    if onboarding is not None and onboarding.profile_revision != profile.revision:
        onboarding = None
    catalog = onboarding.catalog if onboarding else None
    available = set(catalog.models) if catalog and catalog.state == "catalog_confirmed" else set()
    screening = onboarding.last_qualification if onboarding else None
    configured = {
        model for model in (profile.selected_model, *profile.model_assignments.values()) if model
    }
    models = configured | available
    if screening and screening.model:
        models.add(screening.model)
    for model in sorted(models):
        selected = model == profile.selected_model
        assigned = sorted(
            role
            for role, assigned_model in profile.model_assignments.items()
            if assigned_model == model
        )
        passed = (
            screening
            if screening and screening.model == model and screening.status == "passed"
            else None
        )
        catalog_available = True if model in available else None
        if selected and catalog and catalog.state == "catalog_confirmed":
            if catalog.exact_model_available is not None:
                catalog_available = catalog.exact_model_available
        if not profile.enabled and not profile.standing_route_active:
            route_state, reason = "excluded", "Profile disabled"
        elif profile.state in {
            "evidence_expired",
            "capacity_unavailable",
            "credential_evidence_mismatch",
        }:
            route_state, reason = "excluded", profile.state.replace("_", " ").capitalize()
        elif profile.state == "configured" and model in configured:
            route_state, reason = (
                "configured",
                "Saved route candidate. Request policy and capacity are checked at dispatch.",
            )
        elif profile.standing_route_active:
            route_state, reason = (
                "unknown",
                "Standing route reported for this profile. Exact model eligibility is checked at dispatch.",
            )
        else:
            route_state, reason = (
                "excluded",
                "Model has no active configuration"
                if model not in configured
                else profile.state.replace("_", " ").capitalize(),
            )
        yield ModelPoolEntry(
            provider=profile.provider_name,
            integration=profile.integration,
            model=model,
            kind="hosted",
            configured=model in configured,
            discovered=model in available,
            authenticated_catalog=catalog.credential_authenticated if catalog else None,
            catalog_state=catalog.state if catalog else None,
            catalog_checked_at=onboarding.last_checked_at if onboarding else None,
            catalog_available=catalog_available,
            profile_state=profile.state,
            enabled=profile.enabled,
            configured_capabilities=assigned,
            screened_roles=passed.screened_roles if passed else [],
            screening_passed_at=passed.finished_at if passed else None,
            screening_quality_percent=passed.quality_percent if passed else None,
            route_state=route_state,
            route_reason=reason,
        )


def project_model_pool(service, actor, profiles, onboarding, router, execution_mode):
    now = datetime.now(UTC)
    start = now - timedelta(days=7)
    entries = {
        (entry.provider, entry.integration, entry.model): entry
        for profile in profiles
        for entry in _hosted_entries(profile, onboarding.get(profile.provider_name))
    }
    # Runtime provider summaries are configuration data. Registry health and
    # discovery methods are deliberately absent from this projection.
    summaries = router.registry.summaries() if router is not None else []
    profile_names = {profile.provider_name for profile in profiles}
    for summary in summaries:
        if not summary.is_local and summary.name in profile_names:
            continue
        assignments = router.model_assignments.get(summary.name, {})
        for model in sorted({summary.default_model, *assignments.values()} - {""}):
            entry = ModelPoolEntry(
                provider=summary.name,
                integration=summary.provider_type,
                model=model,
                kind="local" if summary.is_local else "hosted",
                configured=True,
                configured_capabilities=sorted(
                    role for role, target in assignments.items() if role and target == model
                ),
                adapter_capabilities=summary.capabilities,
                route_state="excluded" if execution_mode == "disabled" else "registered",
                route_reason="Model execution disabled"
                if execution_mode == "disabled"
                else "Adapter registered. Model availability and task eligibility are checked at dispatch.",
            )
            entries[(entry.provider, entry.integration, entry.model)] = entry

    with service.repository.sessions() as session:
        service.authorize(actor, session)
        manual = _manual_observations(service.manual_test_history, session, actor, start, now)
        native, unattributed = (
            _native_observations(session, start, now) if router is not None else ({}, None)
        )
    live_benchmarks = service.live_screening_history.recent(actor)
    for summary in live_benchmarks:
        key = (summary.provider_name, summary.integration, summary.model)
        entry = entries.get(key)
        if entry is None:
            entry = entries[key] = ModelPoolEntry(
                provider=summary.provider_name,
                integration=summary.integration,
                model=summary.model,
                kind="hosted",
                route_reason="Historical benchmark. Current configuration unavailable.",
            )
        if entry.latest_live_benchmark is None:
            entry.latest_live_benchmark = summary
    for key, observations in manual.items():
        provider, integration, model = key
        entry = entries.get(key)
        if entry is None:
            entry = entries[key] = ModelPoolEntry(
                provider=provider,
                integration=integration,
                model=model,
                kind="hosted",
                route_reason="Historical test. Current configuration unavailable.",
            )
        entry.activity.extend(activity("manual_test", observations, now))
    for (provider, model), observations in native.items():
        # The native ledger has no credential or integration identity. Keep
        # unmatched history separate from saved hosted profiles.
        matches = [
            entry
            for entry in entries.values()
            if entry.kind == "local" and entry.provider == provider and entry.model == model
        ]
        if matches:
            entry = matches[0]
        else:
            key = (provider, None, model)
            entry = entries[key] = ModelPoolEntry(
                provider=provider,
                integration=None,
                model=model,
                kind="unknown",
                route_reason="Historical native result. Exact integration unavailable.",
            )
        entry.activity.extend(activity("native_execution", observations, now))
    return ModelPool(
        observed_at=now,
        entries=sorted(
            entries.values(),
            key=lambda entry: (entry.kind, entry.provider, entry.integration or "", entry.model),
        ),
        native_unattributed=activity("native_execution", unattributed, now)
        if unattributed is not None
        else None,
    )
