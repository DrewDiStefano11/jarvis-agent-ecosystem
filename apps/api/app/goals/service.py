"""Save an explicit draft alongside one native task, without context/model dispatch."""

from uuid import uuid4

from app.core.errors import DomainError
from app.models.domain import CreateTaskRequest, Task
from app.models.goals import CreateGoalRequest, Goal, GoalMessage, PreviousGoal
from app.services.task_creation import prepare_task_creation


def prepare_goal(
    body: CreateGoalRequest, source: Goal | None = None, source_task: Task | None = None
):
    project_id = body.projectId
    if source is not None:
        if source_task is None or source_task.id != source.taskId:
            raise DomainError("GOAL_NOT_FOUND", "The original task is unavailable.", 404)
        if project_id is not None and project_id != source_task.projectId:
            raise DomainError(
                "GOAL_PROJECT_MISMATCH", "A follow-up must stay in its original project.", 409
            )
        project_id = source_task.projectId
    title = " ".join(body.request.split())[:160]
    task = prepare_task_creation(
        CreateTaskRequest(title=title, description=body.request, projectId=project_id)
    )
    task.statusMessage = "Saved draft — execution has not been authorized or queued"
    goal = Goal(
        id=f"goal-{uuid4().hex}",
        conversationId=f"conversation-{uuid4().hex}",
        taskId=task.id,
        title=title,
        createdAt=task.createdAt,
        continuedFromGoalId=source.id if source else None,
        previousGoals=(
            source.previousGoals
            + [PreviousGoal(id=source.id, taskId=source.taskId, request=source.messages[0].content)]
        )[-8:]
        if source
        else [],
        historyTruncated=bool(
            source and (source.historyTruncated or len(source.previousGoals) >= 8)
        ),
        messages=[
            GoalMessage(id=f"message-{uuid4().hex}", content=body.request, createdAt=task.createdAt)
        ],
    )
    return goal, task


async def save_goal(broker, goal, task, idempotency, *, domain_effects=None, actor_id=None):
    await broker.emit(
        "task.created",
        {"task": task.model_dump(mode="json"), "goalId": goal.id},
        task.id,
        source="operator",
        correlation_id=goal.id,
        audit={
            "summary": "Captured goal under bounded planning consent"
            if goal.planning
            else "Saved goal draft; no execution admitted",
            **({"actorIdentityId": actor_id} if actor_id else {}),
            **(
                {
                    "payload": {
                        "policyId": goal.planning.policyId,
                        "policyHash": goal.planning.policyHash,
                    }
                }
                if goal.planning
                else {}
            ),
        },
        created_task=task,
        created_goal=goal,
        idempotency=idempotency,
        **({"domain_effects": domain_effects} if domain_effects is not None else {}),
    )
