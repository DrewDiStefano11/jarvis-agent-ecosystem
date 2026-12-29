"""Consume an operator-pinned installed model qualification for scheduled work."""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import isfinite
from pathlib import Path

from app.core.errors import DomainError
from app.model_providers.ollama import OllamaProvider
from app.model_qualification.metrics import EVALUATION_SUITE_VERSION, evaluation_suite_digest
from app.model_qualification.policy import QUALIFICATION_POLICY_VERSION, policy_for
from app.model_qualification.profile import (
    INSTALLED_LOCAL_MODE,
    PROFILE_SCHEMA_VERSION,
    ModelProfile,
)
from app.model_qualification.ranking import candidates_for_role
from app.model_qualification.roles import QualificationRole

PROFILE_MAX_BYTES = 256 * 1024
PROFILE_MAX_AGE = timedelta(days=30)


def installed_execution_allowed(settings):
    """Permit pinned local work to coexist with explicitly activated free routes."""
    return (
        settings.model_execution_mode == "local_only" or settings.verified_cloud_execution_allowed
    )


def planner_unavailable():
    return DomainError(
        "SCHEDULED_PLANNING_UNAVAILABLE",
        "Scheduled planning requires a current operator-pinned local planner qualification.",
        409,
    )


def remote_planner_unavailable():
    return DomainError(
        "SCHEDULED_PLANNING_UNAVAILABLE",
        "Scheduled planning requires a current explicitly bound remote planner qualification.",
        409,
    )


def remote_planner_selected(policy):
    return (
        policy.remote_planner_provider is not None
        and policy.remote_planner_model is not None
        and policy.remote_planner_binding_sha256 is not None
    )


_REMOTE_CONTEXT_TYPES = {
    "system_policy",
    "operator_instruction",
    "task_request",
}


def require_remote_planning_context(assembly, policy):
    """Refuse locally authorized or unredacted material on a remote planner."""
    if not policy.remote_context_authorized:
        raise remote_planner_unavailable()
    if assembly is None or assembly.status != "completed":
        raise remote_planner_unavailable()
    if assembly.reviewedArtifactReferences or assembly.researchReferences:
        raise remote_planner_unavailable()
    included = getattr(getattr(assembly, "manifest", None), "includedSources", ())
    for source in included:
        source_type = getattr(source, "sourceType", None)
        value = source_type.value if hasattr(source_type, "value") else source_type
        if value not in _REMOTE_CONTEXT_TYPES:
            raise remote_planner_unavailable()
    report = getattr(assembly, "report", None)
    if report is None or getattr(report, "redactionCount", None) is None:
        raise remote_planner_unavailable()
    return assembly


def load_qualified_remote_planner(app, policy):
    if not remote_planner_selected(policy) or not policy.remote_context_authorized:
        raise remote_planner_unavailable()
    if not installed_execution_allowed(app.state.settings) or not (
        app.state.settings.verified_cloud_execution_allowed
    ):
        raise remote_planner_unavailable()
    standing = getattr(app.state, "standing_routes", None)
    if standing is None:
        raise remote_planner_unavailable()
    selected = standing.role_binding(policy.remote_planner_provider, "planning")
    if selected is None:
        raise remote_planner_unavailable()
    grant, binding, digest = selected
    model = next(iter(grant.models))
    if (
        digest != policy.remote_planner_binding_sha256
        or grant.provider != policy.remote_planner_provider
        or model != policy.remote_planner_model
        or binding.model != policy.remote_planner_model
    ):
        raise remote_planner_unavailable()
    route = standing.role_route(policy.remote_planner_provider, "planning")
    if route is None or route.default_model != policy.remote_planner_model:
        raise remote_planner_unavailable()
    return grant, binding, route


def _profile_bytes(settings, profile_hash, unavailable, *, directory=""):
    if (
        profile_hash is None
        or len(profile_hash) != 64
        or any(character not in "0123456789abcdef" for character in profile_hash)
    ):
        raise unavailable()
    path = (
        Path(settings.data_directory) / "model-qualification" / directory / f"{profile_hash}.json"
    )
    try:
        with path.open("rb") as file:
            data = file.read(PROFILE_MAX_BYTES + 1)
    except OSError:
        raise unavailable() from None
    if len(data) > PROFILE_MAX_BYTES or sha256(data).hexdigest() != profile_hash:
        raise unavailable()
    return data


def _parse_profile(data, unavailable):
    try:
        return ModelProfile.model_validate_json(data)
    except ValueError:
        raise unavailable() from None


def _read_profile(settings, profile_hash, unavailable, *, directory=""):
    return _parse_profile(
        _profile_bytes(settings, profile_hash, unavailable, directory=directory), unavailable
    )


def _load_profile(settings, profile_hash, qualification_role, unavailable):
    try:
        profile = _read_profile(settings, profile_hash, unavailable)
    except DomainError:
        profile = _read_profile(
            settings, profile_hash, unavailable, directory=f"approved/{qualification_role.value}"
        )
    return _require_role(profile, qualification_role, unavailable)


def _require_role(profile, qualification_role, unavailable):
    now = datetime.now(UTC)
    role = profile.roles.get(qualification_role.value)
    model_digest = profile.run.get("local_model_digest")
    role_policy = policy_for(qualification_role)
    mandatory = {gate.key for gate in role_policy.gates if gate.mandatory}
    passed = (
        {gate.key for gate in role.gates if gate.mandatory and gate.passed is True}
        if role
        else set()
    )
    if (
        profile.schema_version != PROFILE_SCHEMA_VERSION
        or profile.qualification_policy_version != QUALIFICATION_POLICY_VERSION
        or profile.evaluation_suite_version != EVALUATION_SUITE_VERSION
        or profile.evaluation_suite_digest != evaluation_suite_digest()
        or profile.inference_mode != INSTALLED_LOCAL_MODE
        or profile.status not in {"evaluated", "partial"}
        or profile.evaluated_at.utcoffset() is None
        or not now - PROFILE_MAX_AGE <= profile.evaluated_at <= now
        or role is None
        or role.role != qualification_role.value
        or role.qualification != "qualified"
        or role.mandatory_gates_passed is not True
        or role.score is None
        or not role_policy.qualified_score <= role.score <= 1
        or passed != mandatory
        or not isinstance(model_digest, str)
        or len(model_digest) != 64
        or any(char not in "0123456789abcdef" for char in model_digest)
    ):
        raise unavailable()
    return profile


def load_qualified_planner(settings, policy):
    return _load_profile(
        settings, policy.planner_profile_sha256, QualificationRole.PLANNER, planner_unavailable
    )


def _measurements(profile, role):
    record = profile.roles[role.value]
    metrics = record.evidence.get("metrics")
    operational = record.evidence.get("operational")
    observed = metrics.get("case_pass_rate") if isinstance(metrics, dict) else None
    latency = operational.get("latency_ms_p95") if isinstance(operational, dict) else None
    reliability_key = -observed if type(observed) in {float, int} and 0 <= observed <= 1 else 1
    latency_key = (
        latency
        if type(latency) in {float, int} and latency >= 0 and isfinite(latency)
        else float("inf")
    )
    return -record.score, reliability_key, latency_key


async def ranked_installed_planners(settings, policy, providers):
    return await ranked_installed_profiles(
        settings, policy.planner_profile_pool, QualificationRole.PLANNER, providers
    )


async def ranked_installed_profiles(settings, pins, role, providers):
    """Rank only current, explicitly pinned profiles whose installed manifest matches."""
    installed = {
        provider.name: provider
        for provider in providers
        if type(provider) is OllamaProvider and provider.is_local
    }

    by_provider = {}
    for profile_hash in sorted(pins):
        try:
            profile = _load_profile(settings, profile_hash, role, planner_unavailable)
        except DomainError:
            continue
        if profile.model.casefold().endswith(("-cloud", ":cloud")):
            continue
        if profile.provider in installed:
            models = by_provider.setdefault(profile.provider, {})
            models.setdefault(profile.model, []).append((profile_hash, profile))

    async def check(provider_name, models):
        try:
            async with asyncio.timeout(5):
                manifests = await installed[provider_name].local_model_digests(set(models))
        except TimeoutError:
            return {}
        available = {}
        for model, entries in models.items():
            matching = (
                entry
                for entry in entries
                if entry[1].run["local_model_digest"] == manifests.get(model)
            )
            best = min(matching, key=lambda entry: _measurements(entry[1], role), default=None)
            if best is not None:
                available[(provider_name, model)] = best
        return available

    examined = await asyncio.gather(
        *(check(provider, models) for provider, models in by_provider.items())
    )
    available = {key: entry for matches in examined for key, entry in matches.items()}
    ranked = candidates_for_role(role, tuple(profile for _, profile in available.values()))
    ordered = (available[(item.provider, item.model)] for item in ranked)
    return tuple(sorted(ordered, key=lambda entry: _measurements(entry[1], role)))


def coding_unavailable():
    return DomainError(
        "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED",
        "Scheduled development requires a current approved qualification for its exact local coding model.",
        409,
    )


def load_qualified_coder(settings, limits):
    profile = _load_profile(
        settings, limits.coding_profile_sha256, QualificationRole.CODING, coding_unavailable
    )
    if limits.local_endpoint is None or (limits.provider, limits.model) != (
        profile.provider,
        profile.model,
    ):
        raise coding_unavailable()
    return profile


async def _matches_installed_model(profile, router, provider_name, model):
    provider = router.registry.get(provider_name)
    return (
        (provider_name, model) == (profile.provider, profile.model)
        and type(provider) is OllamaProvider
        and provider.is_local
        and await provider.local_model_digest(model) == profile.run["local_model_digest"]
    )


def _planner_dispatch_pin(settings, profile_hash):
    policy = settings.improvement_schedule_policy
    if policy.planner_profile_pool:
        if profile_hash in policy.planner_profile_pool:
            return profile_hash
    elif profile_hash is None:
        return policy.planner_profile_sha256
    raise planner_unavailable()


async def verify_planner_dispatch(
    settings, router, provider_name, model, profile_hash=None, *, app=None
):
    policy = settings.improvement_schedule_policy
    if remote_planner_selected(policy):
        if app is None:
            raise remote_planner_unavailable()
        grant, binding, route = load_qualified_remote_planner(app, policy)
        current = router.registry.get(provider_name)
        if (
            provider_name != grant.provider
            or model != binding.model
            or current.default_model != model
            or current.is_local
            or route.configuration_guard is None
            or not route.configuration_guard()
        ):
            raise remote_planner_unavailable()
        load_qualified_remote_planner(app, policy)
        return
    pin = _planner_dispatch_pin(settings, profile_hash)
    profile = _load_profile(settings, pin, QualificationRole.PLANNER, planner_unavailable)
    if not await _matches_installed_model(profile, router, provider_name, model):
        raise planner_unavailable()
    # A model catalog lookup may outlive an operator pin or approval.
    if _planner_dispatch_pin(settings, profile_hash) != pin:
        raise planner_unavailable()
    _load_profile(settings, pin, QualificationRole.PLANNER, planner_unavailable)


def remote_coding_unavailable():
    return DomainError(
        "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED",
        "Scheduled development requires a current approved remote coding qualification.",
        409,
    )


def load_qualified_remote_coder(app, limits, binding_sha256):
    settings = app.state.settings
    configuration = getattr(app.state, "development_provider_settings", None)
    standing = getattr(app.state, "standing_routes", None)
    if (
        configuration is None
        or standing is None
        or configuration.provider != "verified"
        or not settings.verified_cloud_execution_allowed
        or limits.hosted_route_digest is None
        or limits.local_endpoint is not None
        or limits.coding_profile_sha256 is not None
        or binding_sha256 is None
    ):
        raise remote_coding_unavailable()
    selected = standing.role_binding(limits.provider, "coding")
    if selected is None:
        raise remote_coding_unavailable()
    grant, binding, digest = selected
    if (
        digest != binding_sha256
        or grant.provider != limits.provider
        or binding.model != limits.model
        or configuration.hosted_provider != limits.provider
        or configuration.model != limits.model
    ):
        raise remote_coding_unavailable()
    route = standing.role_route(limits.provider, "coding")
    if route is None or route.configuration_guard is None or not route.configuration_guard():
        raise remote_coding_unavailable()
    from app.development_agent.config import refresh_development_router
    from app.development_agent.hosted import route_digest

    current = refresh_development_router(app)
    if current is None:
        raise remote_coding_unavailable()
    try:
        provider = current.registry.get(limits.provider)
    except Exception:
        raise remote_coding_unavailable() from None
    if (
        provider.default_model != limits.model
        or limits.hosted_route_digest != route_digest(provider)
        or provider.configuration_guard is None
        or not provider.configuration_guard()
    ):
        raise remote_coding_unavailable()
    return grant, binding, provider


async def verify_coding_dispatch(settings, router, limits, provider_name, model, *, app=None):
    if limits.hosted_route_digest is not None:
        if app is None:
            raise remote_coding_unavailable()
        binding = getattr(limits, "coding_qualification_sha256", None)
        load_qualified_remote_coder(app, limits, binding)
        current = router.registry.get(provider_name)
        if provider_name != limits.provider or model != limits.model or current.is_local:
            raise remote_coding_unavailable()
        load_qualified_remote_coder(app, limits, binding)
        return
    profile = load_qualified_coder(settings, limits)
    if not await _matches_installed_model(profile, router, provider_name, model):
        raise coding_unavailable()
    load_qualified_coder(settings, limits)
