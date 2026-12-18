"""Project bounded local evidence for review without running a model."""

import asyncio
import os
import re
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.core.errors import DomainError
from app.model_qualification.profile import INSTALLED_LOCAL_MODE
from app.model_qualification.roles import QualificationRole
from app.model_qualification.scheduled_routing import (
    _load_profile,
    _matches_installed_model,
    _parse_profile,
    _profile_bytes,
    _read_profile,
    _require_role,
    planner_unavailable,
)
from app.models.local_qualification import LocalQualificationRoleView, LocalQualificationView


def _number(value, kind):
    return value if type(value) in kind and 0 <= value < 10**12 else None


def _missing():
    return DomainError(
        "LOCAL_QUALIFICATION_UNAVAILABLE",
        "A saved installed-local qualification profile with that SHA-256 is required.",
        404,
    )


def review_profile(settings, fingerprint):
    for directory in ("", "pending", "approved/planner", "approved/coding"):
        try:
            profile = _read_profile(settings, fingerprint, _missing, directory=directory)
            break
        except DomainError:
            continue
    else:
        raise _missing()
    manifest = profile.run.get("local_model_digest")
    if (
        profile.inference_mode != INSTALLED_LOCAL_MODE
        or profile.evaluated_at.utcoffset() is None
        or not isinstance(manifest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", manifest)
    ):
        raise _missing()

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
            approved = False
        else:
            approved = True
        try:
            _require_role(profile, role, planner_unavailable)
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
                role_approved=approved,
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
        staged_for_approval=directory == "pending",
        roles=roles,
    )


async def approve_profile(settings, router, body, authorize):
    role = QualificationRole(body.role)
    fingerprint = body.profile_sha256
    data = _profile_bytes(settings, fingerprint, _missing, directory="pending")
    profile = _require_role(_parse_profile(data, _missing), role, planner_unavailable)

    try:
        async with asyncio.timeout(5):
            matches = await _matches_installed_model(
                profile, router, profile.provider, profile.model
            )
    except TimeoutError:
        matches = False
    if not matches:
        raise DomainError(
            "LOCAL_QUALIFICATION_MODEL_CHANGED",
            "The installed local model must match the reviewed qualification.",
            409,
        )
    authorize()
    directory = Path(settings.data_directory) / "model-qualification" / "approved" / role.value
    path = directory / f"{fingerprint}.json"
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            _profile_bytes(settings, fingerprint, _missing, directory=f"approved/{role.value}")
    except OSError:
        raise DomainError(
            "LOCAL_QUALIFICATION_STORAGE_UNAVAILABLE", "Role approval could not be saved.", 409
        ) from None
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
    return review_profile(settings, fingerprint)
