"""Read-only accounting for protected drafts that still await a human decision."""

from sqlalchemy import select

from app.db.models import AgentRuntimeCheckpointRow, AgentRuntimeRunRow, AuditEventRow, TaskLeaseRow
from app.models.agent_runtime import AgentRunCheckpoint, AgentRunSnapshot


def configured_review_pending_limit(settings):
    policy = settings.improvement_schedule_policy
    return policy.maximum_review_pending_drafts if policy.enabled and policy.auto_admit else 0


def settled_review_draft(session, task):
    if (
        task.status != "under_review"
        or not (task.result or "").startswith("publication:")
        or session.get(TaskLeaseRow, task.id) is not None
    ):
        return False
    publication_id = task.result.removeprefix("publication:")
    events = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.task_id == task.id,
            AuditEventRow.event_type == "development.draft_review_handoff",
            AuditEventRow.payload["payload"]["publicationId"].as_string() == publication_id,
        )
        .limit(2)
    ).all()
    if len(events) != 1:
        return False
    event = events[0]
    try:
        data = event.payload["payload"]
        run = session.get(AgentRuntimeRunRow, data["runId"])
        checkpoint = session.get(AgentRuntimeCheckpointRow, (data["checkpointId"], data["runId"]))
        if (
            run is None
            or checkpoint is None
            or run.state != "paused"
            or run.task_id != task.id
            or run.agent_id != event.actor
            or run.active_attempt_id != data["attemptId"]
            or checkpoint.attempt_id != data["attemptId"]
        ):
            return False
        snapshot = AgentRunSnapshot.model_validate_json(run.snapshot_json)
        proof = AgentRunCheckpoint.model_validate_json(checkpoint.contract_json)
        pause = snapshot.pause_reason
        return (
            snapshot.state.value == "paused"
            and snapshot.active_attempt_id == data["attemptId"]
            and snapshot.specification.task_id == task.id
            and snapshot.specification.run_id == run.run_id
            and snapshot.specification.agent_id == event.actor
            and pause is not None
            and pause.code == "development_pull_request_review_required"
            and pause.metadata.get("publicationId") == publication_id
            and pause.metadata.get("publicationDigest") == data["publicationDigest"]
            and pause.metadata.get("prNumber") == data["prNumber"]
            and type(data["prNumber"]) is int
            and data["prNumber"] > 0
            and proof.integrity_digest == "sha256:" + data["reviewProof"]
            and proof.resume_cursor == "native-review"
            and proof.checkpoint_id == data["checkpointId"]
            and proof.run_id == run.run_id
            and proof.attempt_id == data["attemptId"]
            and proof.metadata == pause.metadata
        )
    except (KeyError, TypeError, ValueError):
        return False
