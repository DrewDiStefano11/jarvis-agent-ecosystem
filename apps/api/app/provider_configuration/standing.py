"""Host-owner authorization for bounded text workloads on screened routes."""

from hashlib import sha256
from typing import NamedTuple

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.model_providers.contracts import ModelCapability
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import FreeCapacityRepository
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
from app.models.ai_capacity import (
    CLOUDFLARE_NATIVE_SCREENING_MODEL,
    AIHubMixManualAllowance,
    AionLabsManualAllowance,
    CloudflareQualificationAllowance,
    CohereManualAllowance,
    FreeAllowance,
    KiloManualAllowance,
    SambaNovaManualAllowance,
    TyphoonManualAllowance,
)
from app.models.provider_configuration import ProviderLiveTestView, QualifiedPlannerView
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL
from app.provider_configuration.owner_qualification import billing_blocked
from app.self_build.policy import digest

SUPPORTED = {"groq", "gemini", "openrouter", "cloudflare"}
_TEXT_CAPABILITIES = {"chat", "text_generation"}
_ROLE_CAPABILITIES = {
    "coding": "code_generation",
    "reviewing": "code_editing",
    "reasoning": "reasoning",
    "structured_output": "structured_output",
}
_GRANT_CAPABILITIES = _TEXT_CAPABILITIES.union(_ROLE_CAPABILITIES.values())
# Autonomous planning and coding need structured JSON plus the matching screen.
# A chat pass, isolated benchmark or manual allowance cannot satisfy these gates.
AUTONOMOUS_ROLE_GRANTS = {
    "conversation": frozenset({"chat", "structured_output"}),
    "planning": frozenset({"chat", "structured_output"}),
    "coding": frozenset({"code_generation", "structured_output"}),
}
AUTONOMOUS_ROLE_SCREENS = {
    "conversation": frozenset({"conversation", "planning", "structured_output", "trust_boundary"}),
    "planning": frozenset({"planning", "structured_output", "trust_boundary"}),
    "coding": frozenset({"coding", "structured_output"}),
}
QUALIFICATION_SUPPORTED = SUPPORTED | {
    "aihubmix",
    "aionlabs",
    "cohere",
    "kilo",
    "sambanova",
    "typhoon",
}
QualificationAllowance = (
    FreeAllowance
    | AionLabsManualAllowance
    | CloudflareQualificationAllowance
    | AIHubMixManualAllowance
    | CohereManualAllowance
    | KiloManualAllowance
    | SambaNovaManualAllowance
    | TyphoonManualAllowance
)


def names(settings):
    return {
        name.strip() for name in settings.model_auto_qualified_providers.split(",") if name.strip()
    }


def approved_grants(settings):
    selected = names(settings)
    return {
        grant.provider: grant
        for grant in settings.parsed_free_allowances()
        if grant.provider in selected
        and grant.integration in SUPPORTED
        and len(grant.models) == 1
        and "chat" in grant.capabilities
        and grant.capabilities <= _GRANT_CAPABILITIES
        and (grant.integration != "groq" or grant.models == {GROQ_REASONING_DIAGNOSTIC_MODEL})
        and (grant.integration != "openrouter" or settings.model_qualified_openrouter_byok_disabled)
        and (
            grant.integration != "cloudflare"
            or grant.models == {CLOUDFLARE_NATIVE_SCREENING_MODEL}
            and grant.remaining_requests is not None
            and grant.remaining_requests <= 6
        )
    }


def qualification_grants(settings):
    try:
        grants = TypeAdapter(list[QualificationAllowance]).validate_json(
            settings.model_qualification_allowances_json
        )
    except ValueError:
        raise ValueError("invalid native qualification allowance configuration") from None
    if len(grants) > 20 or len({item.provider for item in grants}) != len(grants):
        raise ValueError("qualification allowances require at most 20 unique provider names")
    return approved_grants(settings) | {
        grant.provider: grant
        for grant in grants
        if grant.integration in QUALIFICATION_SUPPORTED - {"groq"}
        and (
            grant.integration != "cloudflare" or isinstance(grant, CloudflareQualificationAllowance)
        )
        and len(grant.models) == 1
        and "chat" in grant.capabilities
        and grant.capabilities <= {"chat", "text_generation"}
        and (grant.integration != "openrouter" or settings.model_qualified_openrouter_byok_disabled)
    }


def fingerprint(grant):
    return digest(
        {
            **grant.model_dump(mode="json"),
            "models": sorted(grant.models),
            "capabilities": sorted(grant.capabilities),
        }
    )


def measured_capabilities(outcome):
    capabilities = set(_TEXT_CAPABILITIES)
    for role in outcome.screened_roles:
        mapped = _ROLE_CAPABILITIES.get(role)
        if mapped is not None:
            capabilities.add(mapped)
        if role == "planning":
            capabilities.add("chat")
    return capabilities


def role_binding_digest(role, grant, binding):
    """Non-secret identifier for one exact autonomous remote role qualification."""
    return digest(
        {
            "role": role,
            "provider": grant.provider,
            "integration": grant.integration,
            "account_id": grant.account_id,
            "model": binding.model,
            "route_authority": fingerprint(grant),
            "profile_revision": binding.revision,
            "profile_digest": binding.profile_digest,
            "qualification_event_id": binding.event_id,
            "screened_roles": sorted(binding.screened_roles),
            "capabilities": sorted(grant.capabilities),
        }
    )


def autonomous_role_ready(role, grant, binding):
    required_grant = AUTONOMOUS_ROLE_GRANTS.get(role)
    required_screens = AUTONOMOUS_ROLE_SCREENS.get(role)
    if required_grant is None or required_screens is None or binding is None:
        return False
    advertised = frozenset(
        item.value if hasattr(item, "value") else item for item in binding.capabilities
    )
    return (
        required_grant <= grant.capabilities
        and required_screens <= binding.screened_roles
        and required_grant <= advertised
        and grant.nonbillable is True
        and grant.billing_enabled is False
        and grant.automatic_recharge is False
        and grant.credit_consumption is False
    )


def make_adapter(state, grant, key, guard, *, screening=False, timeout=None, capabilities=None):
    resolved_timeout = (
        (8 if screening else getattr(state.settings, "model_openai_compatible_timeout_seconds", 30))
        if timeout is None
        else timeout
    )
    return OpenAICompatibleProvider(
        name=grant.provider,
        base_url=compatible_endpoint(grant),
        api_key=key,
        default_model=next(iter(grant.models)),
        timeout_seconds=resolved_timeout,
        capabilities=frozenset(
            ModelCapability(item)
            for item in (grant.capabilities if capabilities is None else capabilities)
        ),
        execution_mode=(
            state.provider_runtime_controls.execution_mode
            if screening
            else state.settings.model_execution_mode
        ),
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        free_allowance=grant,
        free_capacity=FreeCapacityRepository(state.repository.session_factory),
        groq_capacity=state.groq_capacity,
        configuration_guard=guard,
        strict_screening=screening,
        groq_low_reasoning=grant.integration == "groq"
        and grant.models == {GROQ_REASONING_DIAGNOSTIC_MODEL},
        screening_json_object=screening and grant.integration in {"gemini", "cohere"},
        quota_observer=getattr(state, "provider_quota_observer", None),
    )


class StandingBinding(NamedTuple):
    profile_digest: str
    key: object
    capabilities: frozenset
    screened_roles: frozenset
    revision: int
    event_id: str
    model: str


class StandingRoutes:
    def __init__(self, service):
        self.service = service
        self.state = service.app.state
        snapshot = self.state.provider_configuration
        self.grants = approved_grants(snapshot.base_settings)
        self.qualification_grants = qualification_grants(snapshot.base_settings)

    def _bound(self, session, grant):
        if (
            not self.state.settings.verified_cloud_execution_allowed
            or not self.state.provider_runtime_controls.verified_cloud_requested
            or self.grants.get(grant.provider) != grant
        ):
            return None
        current = self.service.repository.read(session, grant.provider)
        control = session.get(SystemStateRow, 1)
        if current is None or control is None or control.emergency_stop:
            return None
        row, profile = current
        model = next(iter(grant.models))
        if (
            profile.removed
            or profile.standing_route_disabled
            or not row.encrypted_credential
            or profile.integration != grant.integration
            or profile.selected_model not in {"", model}
            or billing_blocked(session, row)
            or (
                grant.integration == "cloudflare"
                and (profile.cloudflare_account_id or "").lower() != grant.account_id.lower()
            )
        ):
            return None
        payload = AuditEventRow.payload["payload"]
        authority = payload["routeAuthority"].as_string() == fingerprint(grant)
        event = session.scalar(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == "model.provider.live_test_completed",
                payload["providerName"].as_string() == grant.provider,
                payload["profileRevision"].as_integer() == row.revision,
                payload["profileDigest"].as_string() == row.private_digest,
                authority,
                or_(
                    payload["qualificationResult"]["model"].as_string() == model,
                    payload["inferenceResult"]["model"].as_string() == model,
                ),
            )
            .order_by(AuditEventRow.timestamp.desc(), AuditEventRow.id.desc())
            .limit(1)
        )
        if event is None:
            return None
        evidence = event.payload["payload"]
        if (
            evidence.get("status") != "passed"
            or evidence.get("screenedRole") != "bounded_text_planning"
        ):
            return None
        outcome = ProviderLiveTestView.model_validate(evidence.get("qualificationResult"))
        capabilities = measured_capabilities(outcome)
        self.service.require_account_evidence(grant, model)
        key = self.service.open_credential(row, profile)
        if sha256(key.get_secret_value().encode()).hexdigest() != grant.credential_fingerprint:
            return None
        return StandingBinding(
            profile_digest=row.private_digest,
            key=key,
            capabilities=frozenset(grant.capabilities & capabilities),
            screened_roles=frozenset(outcome.screened_roles),
            revision=row.revision,
            event_id=event.id,
            model=model,
        )

    def route(self, name, profile_digest=None):
        resolved = self._resolve(name, profile_digest)
        return resolved[0] if resolved is not None else None

    def _resolve(self, name, profile_digest):
        grant = self.grants.get(name)
        if grant is None or self.service.credential_vault is not None:
            return None
        try:
            with self.service.repository.sessions() as session:
                binding = self._bound(session, grant)
            if binding is None or (
                profile_digest is not None and binding.profile_digest != profile_digest
            ):
                return None
            route = make_adapter(
                self.state,
                grant,
                binding.key,
                lambda: self._current(grant, binding),
                capabilities=binding.capabilities,
            )
            return route, grant, binding
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return None

    def _role_bound(self, session, grant, role):
        binding = self._bound(session, grant)
        if role != "conversation" or binding is None:
            return binding
        from app.conversation.screen import confirmed

        # The diagnostic screen alone never qualifies plain-text Home chat.
        if (
            self.state.settings.home_qualified_chat_provider != grant.provider
            or not autonomous_role_ready("planning", grant, binding)
            or not confirmed(self.state, session, grant, binding)
        ):
            return None
        return binding._replace(screened_roles=binding.screened_roles | {"conversation"})

    def role_binding(self, name, role, profile_digest=None):
        grant = self.grants.get(name)
        if grant is None or self.service.credential_vault is not None:
            return None
        try:
            with self.service.repository.sessions() as session:
                binding = self._role_bound(session, grant, role)
            if (
                binding is None
                or (profile_digest is not None and binding.profile_digest != profile_digest)
                or not autonomous_role_ready(role, grant, binding)
            ):
                return None
            return grant, binding, role_binding_digest(role, grant, binding)
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return None

    def role_route(self, name, role, profile_digest=None):
        selected = self.role_binding(name, role, profile_digest)
        if selected is None:
            return None
        grant, binding, _ = selected
        required = AUTONOMOUS_ROLE_GRANTS[role]
        coding_timeout = (
            getattr(
                getattr(self.state, "development_provider_settings", None), "timeout_seconds", None
            )
            if role == "coding"
            else None
        )
        try:
            return make_adapter(
                self.state,
                grant,
                binding.key,
                lambda: self._role_current(grant, binding, role),
                timeout=coding_timeout,
                capabilities=binding.capabilities & required | (binding.capabilities & {"chat"}),
            )
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return None

    def _role_current(self, grant, binding, role):
        try:
            with self.service.repository.sessions() as session:
                current = self._role_bound(session, grant, role)
            return current == binding and autonomous_role_ready(role, grant, current)
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return False

    def _current(self, grant, binding):
        try:
            with self.service.repository.sessions() as session:
                current = self._bound(session, grant)
            return current == binding
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return False

    def routes(self):
        return [route for name in self.grants if (route := self.route(name)) is not None]

    def active_profile(self, name, profile_digest):
        # Keep the projection on the same account, screen and profile revision
        # as the capability check. Never project the credential-bearing binding.
        resolved = self._resolve(name, profile_digest)
        if resolved is None:
            return [], None
        route, grant, binding = resolved
        if not route.free_eligible(route.default_model):
            return [], None
        planner = None
        if autonomous_role_ready("planning", grant, binding):
            planner = QualifiedPlannerView(
                remote_planner_provider=grant.provider,
                remote_planner_model=binding.model,
                remote_planner_binding_sha256=role_binding_digest("planning", grant, binding),
                evidence_expires_at=grant.valid_until,
            )
        return sorted(route.capabilities), planner
