"""Constrain native VM actions admitted by an opted-in source policy."""

from datetime import UTC, datetime
from hashlib import sha256

from app.db.models import AuditEventRow
from app.models.operational_authorization import SourceValidationBinding
from app.operating_source_validation import SOURCE_DECISION
from app.operational_authorization import deny


def require_operating_hyperv(
    journal, session, request, binding, *, enrollment_sha256=None, image_byte_count=None
):
    event = session.get(AuditEventRow, request.approval_id)
    if event is None:
        deny("OPERATING_HYPERV_APPROVAL_MISSING")
    if event.event_type != SOURCE_DECISION:
        return
    try:
        source = SourceValidationBinding.model_validate(event.payload["payload"]["binding"])
    except (AttributeError, KeyError, TypeError, ValueError):
        deny("OPERATING_HYPERV_APPROVAL_INVALID")
    approval, _ = journal.app.state.operating_authorization.current(
        session, source.policy_id, datetime.now(UTC)
    )
    scope = approval.policy.hyper_v
    if scope is None:
        # Existing independent manual VM authority still applies to source-only policies.
        return
    artifacts = approval.policy.artifacts
    if (
        binding.vm_id != scope.vm_id
        or sha256(str(binding.host_machine_guid).encode("ascii")).hexdigest() != artifacts.host_id
        or binding.provisioning_digest != scope.provisioning_sha256
        or (enrollment_sha256 is not None and enrollment_sha256 != artifacts.enrollment_sha256)
        or (image_byte_count is not None and image_byte_count > scope.source_image_max_bytes)
    ):
        deny("OPERATING_HYPERV_SCOPE_DENIED")
