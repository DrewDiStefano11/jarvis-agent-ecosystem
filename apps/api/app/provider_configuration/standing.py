"""Host-owner authorization for bounded text planning on screened routes."""

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.model_providers.contracts import ModelCapability
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import FreeCapacityRepository
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
from app.models.ai_capacity import (
    AIHubMixManualAllowance,
    AionLabsManualAllowance,
    CloudflareQualificationAllowance,
    CohereManualAllowance,
    FreeAllowance,
    KiloManualAllowance,
    SambaNovaManualAllowance,
    TyphoonManualAllowance,
)
from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL
from app.provider_configuration.repository import ProviderOnboardingRow
from app.self_build.policy import digest

SUPPORTED = {"groq", "gemini", "openrouter"}
QUALIFICATION_SUPPORTED = SUPPORTED | {
    "aihubmix",
    "aionlabs",
    "cloudflare",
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
        and grant.capabilities <= {"chat", "text_generation"}
        and (grant.integration != "groq" or grant.models == {GROQ_REASONING_DIAGNOSTIC_MODEL})
        and (grant.integration != "openrouter" or settings.model_qualified_openrouter_byok_disabled)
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


def make_adapter(state, grant, key, guard, *, screening=False, timeout=8):
    return OpenAICompatibleProvider(
        name=grant.provider,
        base_url=compatible_endpoint(grant),
        api_key=key,
        default_model=next(iter(grant.models)),
        timeout_seconds=timeout,
        capabilities=frozenset(ModelCapability(item) for item in grant.capabilities),
        execution_mode="free_only",
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        free_allowance=grant,
        free_capacity=FreeCapacityRepository(state.repository.session_factory),
        groq_capacity=state.groq_capacity,
        configuration_guard=guard,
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
        ):
            return None
        job = session.get(ProviderOnboardingRow, grant.provider)
        if job is None or job.revision != row.revision or not job.live_test:
            return None
        outcome = job.live_test
        if outcome.get("status") != "passed" or outcome.get("model") != model:
            return None
        payload = AuditEventRow.payload["payload"]
        event = session.scalar(
            select(AuditEventRow.id)
            .where(
                AuditEventRow.event_type == "model.provider.live_test_completed",
                payload["providerName"].as_string() == grant.provider,
                payload["liveTestId"].as_string() == outcome["test_id"],
                payload["profileRevision"].as_integer() == row.revision,
                payload["profileDigest"].as_string() == row.private_digest,
                payload["status"].as_string() == "passed",
                payload["screenedRole"].as_string() == "bounded_text_planning",
                payload["routeAuthority"].as_string() == fingerprint(grant),
            )
            .limit(1)
        )
        if event is None:
            return None
        self.service.require_account_evidence(grant, model)
        key = self.service.open_credential(row, profile)
        return row.private_digest, key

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
                self.state, grant, binding[1], lambda: self._current(grant, binding)
            )
        except (DomainError, ModelProviderError, SQLAlchemyError):
            return None

    def _current(self, grant, binding):
        try:
            with self.service.repository.sessions() as session:
                return self._bound(session, grant) == binding
        except (DomainError, ModelProviderError, SQLAlchemyError):
            return False

    def routes(self):
        return [route for name in self.grants if (route := self.route(name)) is not None]

    def active(self, name, profile_digest):
        route = self.route(name, profile_digest)
        return route is not None and route.free_eligible(route.default_model)
