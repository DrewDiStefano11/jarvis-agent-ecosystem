"""Consume an operator-pinned installed model qualification for scheduled work."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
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
from app.model_qualification.roles import QualificationRole

PROFILE_MAX_BYTES = 256 * 1024
PROFILE_MAX_AGE = timedelta(days=30)


def planner_unavailable():
    return DomainError(
        "SCHEDULED_PLANNING_UNAVAILABLE",
        "Scheduled planning requires a current operator-pinned local planner qualification.",
        409,
    )


def _load_profile(settings, profile_hash, qualification_role, unavailable):
    if profile_hash is None:
        raise unavailable()
    path = Path(settings.data_directory) / "model-qualification" / f"{profile_hash}.json"
    try:
        with path.open("rb") as file:
            data = file.read(PROFILE_MAX_BYTES + 1)
        if len(data) > PROFILE_MAX_BYTES or sha256(data).hexdigest() != profile_hash:
            raise unavailable()
        profile = ModelProfile.model_validate_json(data)
    except (OSError, ValueError):
        raise unavailable() from None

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


async def verify_planner_dispatch(settings, router, provider_name, model):
    profile = load_qualified_planner(settings, settings.improvement_schedule_policy)
    if not await _matches_installed_model(profile, router, provider_name, model):
        raise planner_unavailable()


async def verify_coding_dispatch(settings, router, limits, provider_name, model):
    profile = load_qualified_coder(settings, limits)
    if not await _matches_installed_model(profile, router, provider_name, model):
        raise coding_unavailable()
