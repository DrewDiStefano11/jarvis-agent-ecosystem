"""Durable catalog and qualification work for the saved provider revision and operator."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.agent_runtime.authorization import IdentityRuntimeAuthorizer
from app.agent_runtime.errors import AgentRuntimeError
from app.core.errors import DomainError
from app.db.models import AuditEventRow
from app.models.provider_configuration import (
    ManageProvider,
    ProviderLiveTestView,
    ProviderMetadataView,
    ProviderOnboardingView,
    SaveProviderProfile,
)
from app.provider_configuration.active_planning import test_active_planning_route
from app.provider_configuration.groq_repository import rate_scope
from app.provider_configuration.metadata import (
    check_profile_metadata,
    probe_catalog,
    supports_catalog,
    supports_credential_test,
)
from app.provider_configuration.native_qualification import WINDOW, qualify_saved_provider
from app.provider_configuration.owner_qualification import MODELS
from app.provider_configuration.qualification_history import (
    latest_inference,
    latest_qualification,
    rescore_archived_screening,
)
from app.provider_configuration.quota_observations import (
    latest_observations,
    observation_model,
    record_observations,
)
from app.provider_configuration.repository import ProviderOnboardingRow

_CLAIM_TTL = timedelta(seconds=90)
_REFRESH_INTERVAL = timedelta(days=1)
_RATE_LIMIT_INTERVAL = timedelta(hours=1)
_QUEUED = "model.provider.discovery_queued"
_VERIFIED = "model.provider.connection_verified"
_LIVE_STARTED = "model.provider.live_test_started"


def resolve_change(body, name, existing):
    if existing is None:
        require_catalog(body.integration)
        if body.api_key is None:
            _credential_required()
        return SaveProviderProfile(
            provider_name=name,
            integration=body.integration,
            selected_model="",
            cloudflare_account_id=body.cloudflare_account_id,
            api_key=body.api_key,
            expected_revision=0,
        )

    row, configuration = existing
    fields = configuration.model_dump()
    if isinstance(body, ManageProvider):
        fields["enabled"] = False
        fields["standing_route_disabled"] = True
        clear = configuration.removed or body.action != "disable"
        if clear:
            fields["allowance"] = None
        if body.action == "remove":
            fields.update(removed=True, selected_model="", model_assignments={})
        return SaveProviderProfile(
            **fields, clear_credential=clear, expected_revision=body.expected_revision
        )

    if configuration.integration != body.integration:
        raise DomainError(
            "MODEL_CONFIGURATION_INTEGRATION_CHANGED", "Use the profile's saved integration.", 409
        )
    require_catalog(body.integration)
    if body.api_key is None and (configuration.removed or not row.encrypted_credential):
        _credential_required()
    if body.api_key is not None:
        fields.update(enabled=False, allowance=None, removed=False)
        if configuration.removed:
            fields["standing_route_disabled"] = False
    if body.cloudflare_account_id and body.integration == "cloudflare":
        fields["cloudflare_account_id"] = body.cloudflare_account_id
        if body.cloudflare_account_id != configuration.cloudflare_account_id:
            fields.update(enabled=False, allowance=None)
    return SaveProviderProfile(
        **fields, api_key=body.api_key, expected_revision=body.expected_revision
    )


def require_catalog(integration):
    if not supports_catalog(integration):
        raise DomainError(
            "MODEL_METADATA_UNSUPPORTED", "Use advanced settings for this integration.", 409
        )


def _credential_required():
    raise DomainError(
        "MODEL_CREDENTIAL_UNAVAILABLE", "Enter an API key to save this provider.", 422
    )


async def test_and_save_provider(service, actor, body):
    confirmed_model = body.confirm_free_model or (
        MODELS["groq"] if body.confirm_groq_free else None
    )
    if confirmed_model and (
        confirmed_model != MODELS.get(body.integration)
        or service.credential_vault is not None
        or (body.confirm_groq_free and body.integration != "groq")
    ):
        raise DomainError(
            "MODEL_QUALIFICATION_CONFIRMATION_UNSUPPORTED",
            "Select the supported exact free model for this provider.",
            422,
        )
    if body.cloudflare_account_id and body.integration != "cloudflare":
        raise DomainError(
            "MODEL_CLOUDFLARE_ACCOUNT_UNEXPECTED", "Account ID is only used for Cloudflare.", 422
        )
    if body.api_key is None and not body.expected_revision:
        _credential_required()
    if body.api_key is None and not confirmed_model:
        return service.onboard(actor, body)
    name = body.provider_name or body.integration.value
    if not supports_catalog(body.integration):
        raise DomainError(
            "MODEL_METADATA_UNSUPPORTED", "This integration requires advanced setup.", 409
        )

    def recheck():
        with service.repository.sessions() as session:
            service.authorize(actor, session)
            existing = service._current_revision(session, name, body.expected_revision)
            resolve_change(body, name, existing)

    key = body.api_key
    account = body.cloudflare_account_id
    if key is None:
        with service.repository.sessions() as session:
            service.authorize(actor, session)
            row, profile = service._current_revision(session, name, body.expected_revision)
            resolve_change(body, name, (row, profile))
            if profile.enabled:
                raise DomainError(
                    "MODEL_QUALIFICATION_PROFILE_ACTIVE",
                    "Select an inactive provider profile.",
                    409,
                )
            key = service.open_credential(row, profile)
            account = account or profile.cloudflare_account_id
    if body.integration == "cloudflare":
        result = await probe_catalog(
            body.integration,
            key,
            "",
            recheck,
            credential_test=True,
            cloudflare_account_id=account,
        )
    else:
        result = await probe_catalog(body.integration, key, "", recheck, credential_test=True)
    if result["state"] != "catalog_confirmed" or (
        supports_credential_test(body.integration)
        and result.get("credential_authenticated") is not True
    ):
        with service.app.state.task_leases._write() as session:
            service.authorize(actor, session)
            service.app.state.task_leases._add_event(
                session,
                "model.provider.connection_rejected",
                "Provider connection test failed",
                actor_identity_id=actor.actor_id,
                payload={
                    "integration": body.integration.value,
                    "status": result["state"],
                    "diagnostic": result.get("diagnostic"),
                },
            )
        service.app.state.repository.refresh_event_cursor()
        code, message = {
            "cloudflare_account_required": (
                "MODEL_CLOUDFLARE_ACCOUNT_REQUIRED",
                "Enter the Workers AI Account ID.",
            ),
            "cloudflare_account_ambiguous": (
                "MODEL_CLOUDFLARE_ACCOUNT_AMBIGUOUS",
                "Select the account by entering its Workers AI Account ID.",
            ),
            "cloudflare_workers_ai_access": (
                "MODEL_CLOUDFLARE_WORKERS_AI_ACCESS",
                "Check this Account ID and grant the API token Workers AI read access for it.",
            ),
            "authentication_failed": (
                "MODEL_TEST_AUTHENTICATION_FAILED",
                "The provider rejected the API key.",
            ),
            "provider_forbidden": (
                "MODEL_TEST_PROVIDER_FORBIDDEN",
                "The provider returned HTTP 403. Verify the key's account API access.",
            ),
            "rate_limited": (
                "MODEL_TEST_RATE_LIMITED",
                "The provider rate-limited the test. Try again later.",
            ),
            "invalid_catalog": (
                "MODEL_TEST_INVALID_RESPONSE",
                "The provider returned an invalid model catalog.",
            ),
        }.get(
            result.get("diagnostic")
            if (result.get("diagnostic") or "").startswith("cloudflare_")
            else result["state"],
            ("MODEL_TEST_UNAVAILABLE", "The provider could not be reached or verified."),
        )
        raise DomainError(code, message, 409)
    catalog = ProviderMetadataView(
        provider_name=name, profile_revision=body.expected_revision + 1, **result
    )
    if catalog.cloudflare_account_id:
        body = body.model_copy(update={"cloudflare_account_id": catalog.cloudflare_account_id})
    return service.save(actor, body, catalog=catalog, confirmed_model=confirmed_model)


def queue_discovery(
    service,
    session,
    profile,
    actor_id,
    now,
    *,
    catalog=None,
    retest=False,
    qualify=False,
    confirm_groq_free=False,
):
    request_inference = retest or qualify
    row = session.get(ProviderOnboardingRow, profile.provider_name, with_for_update=True)
    if row is None:
        row = ProviderOnboardingRow(provider_name=profile.provider_name)
        session.add(row)
    same_revision = row.revision == profile.revision
    row.actor_id = actor_id
    row.revision = profile.revision
    row.status = "queued"
    row.claim_token = None
    row.next_check_at = now
    if not same_revision:
        row.last_checked_at = None
        row.catalog = None
        row.blocker = None
        row.live_test = None
    if request_inference or catalog is not None:
        if row.live_test and row.live_test.get("measured_responses"):
            current = service.repository.read(session, profile.provider_name)
            if current and latest_inference(session, *current) is None:
                service.app.state.task_leases._add_event(
                    session,
                    "model.provider.inference_preserved",
                    "Preserved stored provider measurements before retest",
                    actor_identity_id=actor_id,
                    payload={
                        "providerName": profile.provider_name,
                        "profileDigest": current[0].private_digest,
                        "inferenceResult": ProviderLiveTestView.model_validate(
                            row.live_test
                        ).model_dump(mode="json"),
                    },
                )
        previous_success = row.live_test.get("last_successful_at") if row.live_test else None
        row.live_test = {
            "test_id": uuid4().hex,
            "requested_at": now.isoformat(),
            "status": "queued" if request_inference else "blocked",
            "last_successful_at": previous_success,
            **({} if request_inference else {"reason": "verified_route_required"}),
        }
    if catalog is not None:
        row.last_checked_at = now
        row.catalog = catalog.model_dump(mode="json")
        if catalog.quota_observations:
            configured = service.repository.read(session, profile.provider_name)
            if configured:
                view = service.view(*configured)
                record_observations(
                    service.app,
                    session,
                    view.provider_name,
                    view.integration,
                    view.credential_fingerprint,
                    None,
                    catalog.quota_observations,
                    account_id=catalog.cloudflare_account_id,
                )
        if not request_inference:
            row.status = "checked"
            row.next_check_at = now + _REFRESH_INTERVAL
        row.blocker = "verified_evidence_required"
        service.app.state.task_leases._add_event(
            session,
            _VERIFIED,
            "Provider catalog tested before save",
            actor_identity_id=actor_id,
            payload={
                "providerName": profile.provider_name,
                "profileRevision": profile.revision,
                "status": catalog.state,
                "latencyMs": catalog.latency_ms,
            },
        )
    service.app.state.task_leases._add_event(
        session,
        _QUEUED,
        "Operator scheduled provider catalog discovery",
        actor_identity_id=actor_id,
        payload={
            "providerName": profile.provider_name,
            "profileRevision": profile.revision,
            **({"liveTestId": row.live_test["test_id"]} if request_inference else {}),
            **({"confirmGroqFree": True} if confirm_groq_free else {}),
        },
    )


def _utc(value):
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def onboarding_status(service, actor, profiles):
    revisions = {profile.provider_name: profile.revision for profile in profiles}
    if not revisions:
        return {}
    groq_profiles = {
        profile.provider_name: profile for profile in profiles if profile.integration == "groq"
    }
    with service.repository.sessions() as session:
        service.authorize(actor, session)
        payload = AuditEventRow.payload["payload"]
        recent = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type.in_((_VERIFIED, "model.provider.metadata_completed")),
                payload["providerName"].as_string().in_(revisions),
            )
            .order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc())
            .limit(100)
        )
        history = {name: [] for name in revisions}
        for event in recent:
            result = event.payload["payload"]
            entries = history[result["providerName"]]
            if len(entries) < 5:
                entries.append(
                    {
                        "tested_at": _utc(event.timestamp),
                        "state": result["status"],
                        "latency_ms": result.get("latencyMs"),
                    }
                )
        rows = {
            row.provider_name: row
            for row in session.scalars(
                select(ProviderOnboardingRow).where(
                    ProviderOnboardingRow.provider_name.in_(revisions)
                )
            )
            if row.revision == revisions[row.provider_name]
        }

        def groq_quota(name, qualification):
            profile = groq_profiles.get(name)
            if profile is None or not profile.credential_fingerprint or qualification is None:
                return None
            model = qualification.model
            if model is None:
                return None
            repo = service.app.state.groq_capacity.repository
            try:
                receipt = repo.qualification_receipt(
                    session, name, model, profile.credential_fingerprint
                )
                if receipt is None:
                    return None
                _, ledger = repo.rate(session, rate_scope(receipt.plan.evidence.account_id, model))
            except DomainError:
                return None
            if ledger.remote_rpd_limit is None or ledger.remote_rpd_remaining is None:
                return None
            return {
                "limit": ledger.remote_rpd_limit,
                "remaining": ledger.remote_rpd_remaining,
                "observed_at": ledger.last_seen,
            }

        result = {}
        for profile in profiles:
            name = profile.provider_name
            row = rows.get(name)
            current = service.repository.read(session, name)
            qualification = latest_qualification(session, *current) if current else None
            latest = row.live_test if row else None
            measured = latest_inference(session, *current) if current else None
            archived = latest if (latest or {}).get("measured_responses") else measured
            replay = rescore_archived_screening(session, *current, archived) if current else None
            if qualification is None and replay is not None and replay.status == "passed":
                qualification = replay
            quotas = latest_observations(service, session, profile, row, qualification, current)
            if row is None and qualification is None and not quotas:
                continue
            result[name] = ProviderOnboardingView(
                profile_revision=profile.revision,
                status=row.status if row else "checked",
                catalog=row.catalog if row else None,
                live_test=replay if replay is not None and archived is latest else latest,
                last_inference=replay if replay is not None else archived,
                last_qualification=qualification,
                groq_daily_quota=groq_quota(name, qualification),
                quota_model=observation_model(profile, row, qualification),
                quota_observations=quotas,
                last_checked_at=_utc(row.last_checked_at) if row else None,
                next_check_at=_utc(row.next_check_at) if row and not row.claim_token else None,
                blocker=row.blocker if row else None,
                recent_tests=history[name],
            )
        return result


def _claim(service):
    now = datetime.now(UTC)
    with service.app.state.task_leases._write() as session:
        row = session.scalar(
            select(ProviderOnboardingRow)
            .where(ProviderOnboardingRow.next_check_at <= now)
            .order_by(ProviderOnboardingRow.next_check_at, ProviderOnboardingRow.provider_name)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        row.claim_token = uuid4().hex
        row.next_check_at = now + _CLAIM_TTL
        row.status = "discovering"
        return row.provider_name, row.revision, row.actor_id, row.claim_token


async def tick_provider_onboarding(service, *, client=None):
    claimed = _claim(service)
    if claimed is None:
        return
    name, revision, actor_id, token = claimed

    def fence(session, *, lock=False):
        row = session.get(ProviderOnboardingRow, name, with_for_update=lock or None)
        if (
            row is None
            or row.revision != revision
            or row.claim_token != token
            or row.next_check_at is None
            or _utc(row.next_check_at) <= datetime.now(UTC)
        ):
            raise DomainError("MODEL_DISCOVERY_CLAIM_LOST", "Catalog work was superseded.", 409)
        return row

    def authorize_request(session, *, live_test_id=None):
        row = fence(session)
        payload = AuditEventRow.payload["payload"]
        query = select(AuditEventRow).where(
            AuditEventRow.event_type == _QUEUED,
            AuditEventRow.actor == actor_id,
            payload["providerName"].as_string() == name,
            payload["profileRevision"].as_integer() == revision,
        )
        if live_test_id is not None:
            query = query.where(payload["liveTestId"].as_string() == live_test_id)
        proof = session.scalar(query.limit(1))
        if proof is None or (
            live_test_id is not None
            and (
                row.live_test is None
                or row.live_test["test_id"] != live_test_id
                or _utc(proof.timestamp) + WINDOW <= datetime.now(UTC)
            )
        ):
            raise DomainError(
                "MODEL_CONFIGURATION_PERMISSION_DENIED", "Provider discovery is unauthorized.", 403
            )
        return proof.payload["payload"]

    catalog = blocker = None
    try:
        actor = IdentityRuntimeAuthorizer(service.identity).authenticate(actor_id)
        catalog = await check_profile_metadata(
            service,
            actor,
            name,
            revision,
            client=client,
            catalog_only=True,
            fence=authorize_request,
        )
    except AgentRuntimeError:
        blocker = "permission_revoked"
    except DomainError as error:
        if error.code in {"MODEL_CONFIGURATION_CHANGED", "MODEL_DISCOVERY_CLAIM_LOST"}:
            return
        if error.code == "MODEL_CONFIGURATION_PERMISSION_DENIED":
            blocker = "permission_revoked"
        elif error.code in {
            "MODEL_CREDENTIAL_UNAVAILABLE",
            "MODEL_CREDENTIAL_PLATFORM_UNSUPPORTED",
        }:
            blocker = "credential_unavailable"
        else:
            raise

    live_result = None
    try:
        with service.app.state.task_leases._write() as session:
            row = fence(session, lock=True)
            intent = row.live_test
            if intent and intent["status"] == "running":
                live_result = {"status": "interrupted", "reason": "previous_dispatch_uncertain"}
            elif intent and intent["status"] == "queued":
                if datetime.fromisoformat(intent["requested_at"]) + WINDOW <= datetime.now(UTC):
                    live_result = {"status": "blocked", "reason": "test_request_expired"}
                elif catalog is None:
                    live_result = {"status": "blocked", "reason": blocker or "catalog_unavailable"}
                else:
                    authorize_request(session, live_test_id=intent["test_id"])
                    started = session.scalar(
                        select(AuditEventRow.id)
                        .where(
                            AuditEventRow.event_type == _LIVE_STARTED,
                            AuditEventRow.payload["payload"]["liveTestId"].as_string()
                            == intent["test_id"],
                        )
                        .limit(1)
                    )
                    if started is not None:
                        live_result = {
                            "status": "interrupted",
                            "reason": "previous_dispatch_uncertain",
                        }
                    else:
                        service.app.state.task_leases._add_event(
                            session,
                            _LIVE_STARTED,
                            "Scoped provider inference test admission claimed",
                            actor_identity_id=actor_id,
                            payload={
                                "providerName": name,
                                "profileRevision": revision,
                                "liveTestId": intent["test_id"],
                            },
                        )
                        row.live_test = {**intent, "status": "running"}
        if intent and intent["status"] == "queued" and live_result is None:

            def authorize_live(session):
                return authorize_request(session, live_test_id=intent["test_id"])

            args = (service, actor, name, revision, catalog, intent, authorize_live)
            live_result = await qualify_saved_provider(*args, client=client)
            if live_result is None:
                live_result = await test_active_planning_route(*args)
    except DomainError as error:
        if error.code == "MODEL_DISCOVERY_CLAIM_LOST":
            return
        if error.code == "MODEL_CONFIGURATION_PERMISSION_DENIED":
            live_result = {"status": "blocked", "reason": "permission_revoked"}
        else:
            raise

    now = datetime.now(UTC)
    try:
        with service.app.state.task_leases._write() as session:
            row = fence(session, lock=True)
            row.claim_token = None
            row.last_checked_at = now
            row.status = "checked" if catalog else "blocked"
            row.catalog = catalog.model_dump(mode="json") if catalog else None
            row.blocker = blocker
            if live_result is not None and row.live_test:
                row.live_test = {**row.live_test, **live_result, "finished_at": now.isoformat()}
                saved = service.repository.read(session, name)
                qualified = live_result["status"] == "passed" and live_result.get("screened_role")
                service.app.state.task_leases._add_event(
                    session,
                    "model.provider.live_test_completed",
                    "Provider inference test ended",
                    actor_identity_id=actor_id,
                    payload={
                        "providerName": name,
                        "profileRevision": revision,
                        "liveTestId": row.live_test["test_id"],
                        "status": live_result["status"],
                        "reason": live_result.get("reason"),
                        **({"profileDigest": saved[0].private_digest} if saved else {}),
                        **(
                            {
                                "inferenceResult": ProviderLiveTestView.model_validate(
                                    row.live_test
                                ).model_dump(mode="json"),
                            }
                            if saved and live_result.get("measured_responses")
                            else {}
                        ),
                        **(
                            {
                                "qualificationResult": ProviderLiveTestView.model_validate(
                                    row.live_test
                                ).model_dump(mode="json"),
                            }
                            if qualified and saved
                            else {}
                        ),
                        **(
                            {"screenedRole": live_result["screened_role"]}
                            if live_result.get("screened_role")
                            else {}
                        ),
                        **(
                            {
                                "profileDigest": live_result["profile_digest"],
                                "routeAuthority": live_result["route_authority"],
                            }
                            if live_result.get("route_authority")
                            else {}
                        ),
                    },
                )
            row.next_check_at = None
            if catalog and catalog.state == "catalog_confirmed":
                row.next_check_at = now + _REFRESH_INTERVAL
                row.blocker = (
                    None
                    if row.live_test and row.live_test["status"] == "passed"
                    else "verified_evidence_required"
                )
            elif catalog and catalog.state in {"rate_limited", "unavailable", "invalid_catalog"}:
                interval = (
                    _RATE_LIMIT_INTERVAL if catalog.state == "rate_limited" else _REFRESH_INTERVAL
                )
                row.next_check_at = now + interval
    except DomainError as error:
        if error.code != "MODEL_DISCOVERY_CLAIM_LOST":
            raise
    service.app.state.repository.refresh_event_cursor()
