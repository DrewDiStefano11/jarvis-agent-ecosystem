"""Host-owner authorization for bounded text workloads on screened routes."""

from hashlib import sha256

import httpx
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import and_, or_, select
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
from app.models.provider_configuration import ProviderLiveTestView
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL
from app.provider_configuration.owner_qualification import billing_blocked
from app.self_build.policy import digest

SUPPORTED = {"groq", "gemini", "openrouter", "cloudflare"}
_TEXT_CAPABILITIES = {"chat", "text_generation"}
_ROLE_CAPABILITIES = {
    "coding": "code_generation",
    "reviewing": "code_editing",
    "reasoning": "reasoning",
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
        and grant.capabilities <= _TEXT_CAPABILITIES.union(_ROLE_CAPABILITIES.values())
        and (grant.integration != "groq" or grant.models == {GROQ_REASONING_DIAGNOSTIC_MODEL})
        and (grant.integration != "openrouter" or settings.model_qualified_openrouter_byok_disabled)
        and (
            grant.integration != "cloudflare"
            or grant.models == {CLOUDFLARE_NATIVE_SCREENING_MODEL}
            and grant.remaining_requests is not None
            and grant.remaining_requests <= 5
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
    return {
        name: grant
        for name, grant in approved_grants(settings).items()
        if grant.integration != "cloudflare"
    } | {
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


def make_adapter(state, grant, key, guard, *, screening=False, timeout=8, capabilities=None):
    async def verify_workers_account():
        from app.provider_configuration.cloudflare_onboarding import has_no_workers_subscriptions
        from app.provider_configuration.metadata import _metadata_response

        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=3) as client:
            return await has_no_workers_subscriptions(
                _metadata_response, client, grant.account_id, key
            )

    return OpenAICompatibleProvider(
        name=grant.provider,
        base_url=compatible_endpoint(grant),
        api_key=key,
        default_model=next(iter(grant.models)),
        timeout_seconds=timeout,
        capabilities=frozenset(
            ModelCapability(item)
            for item in (grant.capabilities if capabilities is None else capabilities)
        ),
        execution_mode="free_only",
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        free_allowance=grant,
        free_capacity=FreeCapacityRepository(state.repository.session_factory),
        groq_capacity=state.groq_capacity,
        configuration_guard=guard,
        account_preflight=verify_workers_account
        if grant.integration == "cloudflare" and not screening
        else None,
        strict_screening=screening or grant.integration == "openrouter",
        groq_low_reasoning=screening and grant.integration == "groq",
        screening_json_object=screening and grant.integration in {"gemini", "cohere"},
        quota_observer=getattr(state, "provider_quota_observer", None),
    )


class StandingRoutes:
    def __init__(self, service):
        self.service = service
        self.state = service.app.state
        snapshot = self.state.provider_configuration
        self.grants = approved_grants(snapshot.base_settings)
        self.qualification_grants = qualification_grants(snapshot.base_settings)

    def _bound(self, session, grant):
        if not self.state.settings.verified_cloud_execution_allowed:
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
                and profile.cloudflare_account_id != grant.account_id
            )
        ):
            return None
        payload = AuditEventRow.payload["payload"]
        authority = payload["routeAuthority"].as_string() == fingerprint(grant)
        if grant.integration == "cloudflare":
            authority = or_(
                authority,
                payload["qualificationResult"]["qualification_authority"].as_string()
                == "provider_documented",
                and_(
                    payload["reason"].as_string() == "qualification_checks_failed",
                    payload["inferenceResult"]["qualification_authority"].as_string()
                    == "provider_documented",
                ),
            )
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
        capabilities = _TEXT_CAPABILITIES | {
            _ROLE_CAPABILITIES[role]
            for role in outcome.screened_roles
            if role in _ROLE_CAPABILITIES
        }
        self.service.require_account_evidence(grant, model)
        key = self.service.open_credential(row, profile)
        if sha256(key.get_secret_value().encode()).hexdigest() != grant.credential_fingerprint:
            return None
        return row.private_digest, key, frozenset(grant.capabilities & capabilities)

    def route(self, name, profile_digest=None):
        grant = self.grants.get(name)
        if grant is None or self.service.credential_vault is not None:
            return None
        try:
            with self.service.repository.sessions() as session:
                binding = self._bound(session, grant)
            if binding is None or (profile_digest is not None and binding[0] != profile_digest):
                return None
            return make_adapter(
                self.state,
                grant,
                binding[1],
                lambda: self._current(grant, binding),
                capabilities=binding[2],
            )
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return None

    def _current(self, grant, binding):
        try:
            with self.service.repository.sessions() as session:
                return self._bound(session, grant) == binding
        except (DomainError, ModelProviderError, SQLAlchemyError, ValidationError):
            return False

    def routes(self):
        return [route for name in self.grants if (route := self.route(name)) is not None]

    def active_capabilities(self, name, profile_digest):
        route = self.route(name, profile_digest)
        if route is None or not route.free_eligible(route.default_model):
            return []
        return sorted(route.capabilities)
