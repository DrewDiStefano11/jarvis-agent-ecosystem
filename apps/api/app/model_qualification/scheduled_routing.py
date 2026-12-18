"""Consume an operator-pinned installed model qualification for scheduled planning."""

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


def load_qualified_planner(settings, policy):
    profile_hash = policy.planner_profile_sha256
    if profile_hash is None:
        raise planner_unavailable()
    path = Path(settings.data_directory) / "model-qualification" / f"{profile_hash}.json"
    try:
        with path.open("rb") as file:
            data = file.read(PROFILE_MAX_BYTES + 1)
        if len(data) > PROFILE_MAX_BYTES or sha256(data).hexdigest() != profile_hash:
            raise planner_unavailable()
        profile = ModelProfile.model_validate_json(data)
    except (OSError, ValueError):
        raise planner_unavailable() from None

    now = datetime.now(UTC)
    role = profile.roles.get(QualificationRole.PLANNER.value)
    model_digest = profile.run.get("local_model_digest")
    planner_policy = policy_for(QualificationRole.PLANNER)
    mandatory = {gate.key for gate in planner_policy.gates if gate.mandatory}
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
        or role.role != QualificationRole.PLANNER.value
        or role.qualification != "qualified"
        or role.mandatory_gates_passed is not True
        or role.score is None
        or not planner_policy.qualified_score <= role.score <= 1
        or passed != mandatory
        or not isinstance(model_digest, str)
        or len(model_digest) != 64
        or any(char not in "0123456789abcdef" for char in model_digest)
    ):
        raise planner_unavailable()
    return profile


async def verify_planner_dispatch(settings, router, provider_name, model):
    profile = load_qualified_planner(settings, settings.improvement_schedule_policy)
    provider = router.registry.get(provider_name)
    if (
        (provider_name, model) != (profile.provider, profile.model)
        or type(provider) is not OllamaProvider
        or not provider.is_local
        or await provider.local_model_digest(model) != profile.run["local_model_digest"]
    ):
        raise planner_unavailable()
