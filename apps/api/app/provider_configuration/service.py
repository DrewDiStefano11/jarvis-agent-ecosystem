"""Fenced operator writes; no model calls, activation or secret-bearing events."""

from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import select

from app.agent_runtime.authorization import IdentityRuntimeAuthorizer
from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.model_evaluation.screening_history import (
    LiveScreeningHistory,
    ManualModelTestHistory,
    ScreeningHistory,
)
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import require_allowance, require_nonbillable_account
from app.models.provider_configuration import (
    ManageProvider,
    OnboardProvider,
    ProviderProfileConfiguration,
    ProviderProfileView,
    SaveProviderProfile,
)
from app.provider_configuration.owner_qualification import EVENT as OWNER_QUALIFICATION
from app.provider_configuration.protection import protect, unprotect
from app.provider_configuration.repository import (
    CONFIGURED,
    ModelProviderProfileRow,
    ProviderConfigurationRepository,
    ProviderOnboardingRow,
    canonical_payload,
    private_digest,
)


class ProviderConfigurationService:
    def __init__(self, app, *, credential_vault=None):
        self.app = app
        self.identity = app.state.identity_service
        self.credential_vault = credential_vault
        self.repository = ProviderConfigurationRepository(app.state.repository.session_factory)
        self.screening = ScreeningHistory(self.repository.sessions, self.authorize)
        self.live_screening_history = LiveScreeningHistory(self.repository.sessions, self.authorize)
        self.manual_test_history = ManualModelTestHistory(self.repository.sessions, self.authorize)

    def open_credential(self, row, configuration):
        if self.credential_vault is None:
            return unprotect(row.encrypted_credential)
        return self.credential_vault.open(
            row.encrypted_credential, configuration.provider_name, configuration.integration
        )

    def readable_credential(self, row, configuration):
        """Return a saved credential when its wrapping key still permits comparison."""
        try:
            return self.open_credential(row, configuration)
        except DomainError as error:
            if error.code not in {
                "MODEL_CREDENTIAL_UNAVAILABLE",
                "MODEL_CREDENTIAL_PLATFORM_UNSUPPORTED",
            }:
                raise
            return None

    def authorize(self, actor, session):
        if IdentityRuntimeAuthorizer(self.identity).authenticate(actor.actor_id) != actor:
            raise DomainError(
                "MODEL_CONFIGURATION_PERMISSION_DENIED",
                "Model configuration is not authorized.",
                403,
            )

        decision = self.identity.check_permission_resource_access(
            actor.actor_id,
            "models.configure",
            "administrative_function",
            "model_configuration",
            session=session,
        )
        if not decision.allowed:
            raise DomainError(
                "MODEL_CONFIGURATION_PERMISSION_DENIED",
                "Model configuration is not authorized.",
                403,
            )

    def require_account_evidence(self, grant, model):
        if grant.integration == "groq":
            require_nonbillable_account(grant, model)
        else:
            require_allowance(grant, model)

    def view(self, row, configuration):
        matches = False
        credential_fingerprint = None
        if not row.encrypted_credential:
            state = "credential_required"
        else:
            try:
                key = self.open_credential(row, configuration)
            except DomainError:
                state = "credential_unavailable"
            else:
                credential_fingerprint = sha256(key.get_secret_value().encode()).hexdigest()
                grant = configuration.allowance
                if grant is None:
                    state = "evidence_required"
                else:
                    matches = (
                        sha256(key.get_secret_value().encode()).hexdigest()
                        == grant.credential_fingerprint
                    )
                    if not matches:
                        state = "credential_evidence_mismatch"
                    else:
                        try:
                            self.require_account_evidence(grant, configuration.selected_model)
                        except ModelProviderError:
                            state = "evidence_expired"
                        else:
                            state = (
                                "disabled"
                                if not configuration.enabled
                                else "configured"
                                if self.app.state.settings.verified_cloud_execution_allowed
                                else "activation_required"
                            )
                            if (
                                grant.integration == "groq"
                                and not self.app.state.groq_capacity.available(
                                    grant, configuration.selected_model, 1
                                )
                            ):
                                state = "capacity_unavailable"
        standing = getattr(self.app.state, "standing_routes", None)
        capabilities, planner = (
            standing.active_profile(row.provider_name, row.private_digest)
            if standing
            else ([], None)
        )
        return ProviderProfileView(
            **configuration.model_dump(exclude={"allowance"}),
            revision=row.revision,
            credential_configured=bool(row.encrypted_credential),
            credential_evidence_matches=matches,
            credential_fingerprint=credential_fingerprint,
            standing_route_active=bool(capabilities),
            standing_capabilities=capabilities,
            qualified_planner=planner,
            state="restart_required"
            if state == "configured"
            and not self.app.state.provider_configuration.current(row.provider_name)
            else state,
        )

    def list(self, actor):
        with self.repository.sessions() as session:
            self.authorize(actor, session)
            return [
                self.view(*self.repository.read(session, name))
                for name in self.repository.names(session)
            ]

    def _reject_credentials_in_metadata(self, configuration, supplied_key, saved):
        serialized = configuration.model_dump_json()

        def reject_match(key):
            if key is not None and key.get_secret_value() in serialized:
                raise DomainError(
                    "MODEL_CREDENTIAL_IN_METADATA",
                    "Enter the credential only in the API key field.",
                    422,
                )

        reject_match(supplied_key)
        for row, current in saved:
            if row.encrypted_credential:
                reject_match(self.readable_credential(row, current))

    def _current_revision(self, session, name, expected):
        existing = self.repository.read(session, name, lock=True)
        if expected != (existing[0].revision if existing else 0):
            raise DomainError(
                "MODEL_CONFIGURATION_CHANGED",
                "Refresh the current provider configuration before saving.",
                409,
            )
        return existing

    def onboard(self, actor, body: OnboardProvider, *, retest=False):
        from app.provider_configuration.onboarding import queue_discovery, resolve_change

        if body.api_key is not None or body.expected_revision == 0:
            return self.save(actor, body)
        name = body.provider_name or body.integration.value
        with self.app.state.task_leases._write() as session:
            self.authorize(actor, session)
            existing = self._current_revision(session, name, body.expected_revision)
            change = resolve_change(body, name, existing)
            row, configuration = existing
            if change.cloudflare_account_id != configuration.cloudflare_account_id:
                raise DomainError(
                    "MODEL_CLOUDFLARE_ACCOUNT_KEY_REQUIRED",
                    "Enter the API token to verify a different Cloudflare account.",
                    422,
                )
            job = session.get(ProviderOnboardingRow, name, with_for_update=True)
            if (
                job is None
                or job.revision != row.revision
                or job.status not in {"queued", "discovering"}
            ):
                queue_discovery(
                    self, session, row, actor.actor_id, datetime.now(UTC), retest=retest
                )
            result = self.view(row, configuration)
        self.app.state.repository.refresh_event_cursor()
        return result

    def save(
        self,
        actor,
        body: SaveProviderProfile | OnboardProvider | ManageProvider,
        *,
        name=None,
        catalog=None,
        confirmed_model=None,
    ):
        from app.provider_configuration.onboarding import queue_discovery, resolve_change

        onboarding = isinstance(body, OnboardProvider)
        provider_name = (
            name
            if isinstance(body, ManageProvider)
            else (body.provider_name or body.integration.value)
        )
        with self.app.state.task_leases._write() as session:
            self.authorize(actor, session)
            existing = self._current_revision(session, provider_name, body.expected_revision)
            row = existing[0] if existing else None
            if not isinstance(body, SaveProviderProfile):
                body = resolve_change(body, provider_name, existing)
            elif existing and existing[1].standing_route_disabled and not body.enabled:
                body = body.model_copy(update={"standing_route_disabled": True})
            body = SaveProviderProfile.model_validate(body.model_dump())
            configuration = ProviderProfileConfiguration.model_validate(
                body.model_dump(exclude={"api_key", "clear_credential", "expected_revision"})
            )
            if self.credential_vault is not None and (
                configuration.enabled or configuration.allowance or configuration.model_assignments
            ):
                raise DomainError(
                    "MODEL_REMOTE_DISABLED_PROFILES_ONLY",
                    "Remote Resources accepts disabled profiles with no routing assignments.",
                    403,
                )
            names = self.repository.names(session)
            saved = {
                name: existing if name == provider_name else self.repository.read(session, name)
                for name in names
            }
            self._reject_credentials_in_metadata(configuration, body.api_key, saved.values())
            if existing and existing[1].integration != body.integration:
                raise DomainError(
                    "MODEL_CONFIGURATION_INTEGRATION_CHANGED",
                    "Create a separate profile to use a different integration.",
                    409,
                )
            settings = self.app.state.settings
            legacy = settings.parsed_free_allowances()
            if body.provider_name in {
                settings.model_ollama_name,
                settings.model_openai_compatible_name,
            } or any(
                grant.provider == body.provider_name and grant.integration in {"codex", "chatgpt"}
                for grant in legacy
            ):
                raise DomainError(
                    "MODEL_CONFIGURATION_RESERVED_PROVIDER",
                    "This provider name is reserved for an existing integration.",
                    409,
                )
            effective = {
                grant.provider: grant
                for grant in legacy
                if grant.provider not in {*names, body.provider_name}
            }
            profiles = {body.provider_name: configuration}
            for name, (_, other) in saved.items():
                if name != body.provider_name:
                    profiles[name] = other
                    if other.enabled:
                        effective[name] = other.allowance
            if configuration.enabled:
                effective[body.provider_name] = configuration.allowance
            try:
                from app.provider_configuration.bootstrap import ProviderRuntimeControls
                from app.provider_configuration.runtime import configuration_settings

                configuration_settings(
                    self.app.state.provider_configuration.base_settings,
                    ProviderRuntimeControls(
                        _env_file=None,
                        JARVIS_MODEL_EXECUTION_MODE=settings.model_execution_mode,
                        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=False,
                        JARVIS_AUTONOMOUS_WORKER_ENABLED=False,
                    ),
                    list(effective.values()),
                    profiles,
                )
            except ValueError:
                raise DomainError(
                    "MODEL_CONFIGURATION_ACCOUNT_POLICY",
                    "Provider configuration conflicts with verified account policy.",
                    409,
                ) from None
            if row is None and len(names) >= 20:
                raise DomainError(
                    "MODEL_CONFIGURATION_LIMIT",
                    "At most twenty provider profiles are supported.",
                    409,
                )
            encrypted = row.encrypted_credential if row else None
            if body.clear_credential:
                encrypted = None
            elif body.api_key is not None:
                encrypted = (
                    protect(body.api_key)
                    if self.credential_vault is None
                    else self.credential_vault.seal(
                        body.api_key, configuration.provider_name, configuration.integration
                    )
                )
            if configuration.enabled:
                if not encrypted:
                    raise DomainError(
                        "MODEL_CREDENTIAL_UNAVAILABLE", "A protected credential is required.", 409
                    )
                grant = configuration.allowance
                key = unprotect(encrypted)
                if (
                    sha256(key.get_secret_value().encode()).hexdigest()
                    != grant.credential_fingerprint
                ):
                    raise DomainError(
                        "MODEL_ACCOUNT_EVIDENCE_MISMATCH",
                        "The credential does not match verified account evidence.",
                        409,
                    )
                try:
                    self.require_account_evidence(grant, configuration.selected_model)
                except ModelProviderError:
                    raise DomainError(
                        "MODEL_ACCOUNT_EVIDENCE_EXPIRED",
                        "Current nonbillable evidence is required.",
                        409,
                    ) from None
                if grant.integration == "groq" and not self.app.state.groq_capacity.available(
                    grant, configuration.selected_model, 1
                ):
                    raise DomainError(
                        "MODEL_GROQ_CAPACITY_UNAVAILABLE",
                        "Native verified Groq capacity is required before enabling this profile.",
                        409,
                    )
            payload = canonical_payload(configuration)
            revision = body.expected_revision + 1
            fingerprint = private_digest(payload, encrypted)
            self.app.state.task_leases._add_event(
                session,
                CONFIGURED,
                "Operator provider configuration changed",
                actor_identity_id=actor.actor_id,
                payload={
                    "providerName": body.provider_name,
                    "profileRevision": revision,
                    "configurationDigest": fingerprint,
                },
            )
            session.flush()
            state = session.get(SystemStateRow, 1)
            event = session.scalar(
                select(AuditEventRow).where(
                    AuditEventRow.event_session_id == state.event_session_id,
                    AuditEventRow.sequence_number == state.current_sequence_number,
                )
            )
            if row is None:
                row = ModelProviderProfileRow(provider_name=body.provider_name)
                session.add(row)
            row.revision, row.payload, row.encrypted_credential = revision, payload, encrypted
            row.private_digest, row.last_audit_id = fingerprint, event.id
            row.updated_at = datetime.now(UTC)
            session.flush()
            if onboarding:
                if confirmed_model:
                    if configuration.selected_model not in {"", confirmed_model}:
                        raise DomainError(
                            "MODEL_QUALIFICATION_SCOPE_MISMATCH", "Select the confirmed model.", 409
                        )
                    self.app.state.task_leases._add_event(
                        session,
                        OWNER_QUALIFICATION,
                        "Owner confirmed synthetic inference at zero cost",
                        actor_identity_id=actor.actor_id,
                        payload={
                            "providerName": row.provider_name,
                            "profileRevision": row.revision,
                            "profileDigest": row.private_digest,
                            "model": confirmed_model,
                            "paidCeilingUsd": 0,
                        },
                    )
                queue_discovery(
                    self,
                    session,
                    row,
                    actor.actor_id,
                    row.updated_at,
                    catalog=catalog,
                    qualify=(
                        self.credential_vault is None
                        and (body.api_key is not None or confirmed_model)
                    ),
                    confirm_groq_free=bool(confirmed_model and configuration.integration == "groq"),
                )
            else:
                pending = session.get(
                    ProviderOnboardingRow, body.provider_name, with_for_update=True
                )
                if pending is not None:
                    session.delete(pending)
            result = self.view(row, configuration)
        self.app.state.repository.refresh_event_cursor()
        return result
