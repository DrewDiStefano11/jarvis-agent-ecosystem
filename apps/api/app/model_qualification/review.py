"""Project bounded local evidence for review without running a model."""

import re

from app.core.errors import DomainError
from app.model_qualification.profile import INSTALLED_LOCAL_MODE
from app.model_qualification.roles import QualificationRole
from app.model_qualification.scheduled_routing import (
    _load_profile,
    _read_profile,
    planner_unavailable,
)
from app.models.local_qualification import LocalQualificationRoleView, LocalQualificationView


def _number(value, kind):
    return value if type(value) in kind and 0 <= value < 10**12 else None


def review_profile(settings, fingerprint):
    def missing():
        return DomainError(
            "LOCAL_QUALIFICATION_UNAVAILABLE",
            "A saved installed-local qualification profile with that SHA-256 is required.",
            404,
        )

    profile = _read_profile(settings, fingerprint, missing)
    manifest = profile.run.get("local_model_digest")
    if (
        profile.inference_mode != INSTALLED_LOCAL_MODE
        or profile.evaluated_at.utcoffset() is None
        or not isinstance(manifest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", manifest)
    ):
        raise missing()

    policy = settings.improvement_schedule_policy
    pins = policy.planner_profile_pool or (policy.planner_profile_sha256,)
    roles = []
    for role in (QualificationRole.PLANNER, QualificationRole.CODING):
        evidence = profile.roles.get(role.value)
        if evidence is None:
            continue
        try:
            _load_profile(settings, fingerprint, role, planner_unavailable)
        except DomainError:
            current = False
        else:
            current = True
        measurements = evidence.evidence.get("operational")
        if not isinstance(measurements, dict):
            measurements = {}
        approval = "development_admission_required"
        if role == QualificationRole.PLANNER:
            approval = "scheduler_pin" if fingerprint in pins else "planner_policy_required"
        roles.append(
            LocalQualificationRoleView(
                role=role.value,
                qualification=evidence.qualification,
                score=_number(evidence.score, (float, int)),
                meets_current_policy=current,
                p95_latency_ms=_number(measurements.get("latency_ms_p95"), (float, int)),
                input_tokens=_number(measurements.get("input_tokens_total"), (int,)),
                output_tokens=_number(measurements.get("output_tokens_total"), (int,)),
                approval=approval,
            )
        )
    return LocalQualificationView(
        profile_sha256=fingerprint,
        provider=profile.provider,
        model=profile.model,
        model_digest=manifest,
        evaluated_at=profile.evaluated_at,
        suite_version=profile.evaluation_suite_version,
        policy_version=profile.qualification_policy_version,
        roles=roles,
    )
