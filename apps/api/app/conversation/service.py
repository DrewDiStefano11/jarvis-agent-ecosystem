import asyncio
import base64
import json
import re
from collections import Counter
from datetime import UTC, datetime

from app.conversation.grounding import (
    FACT_SELECTION,
    choose_reply,
    claims_unavailable_authority,
    operational_facts,
    operational_topic,
)
from app.conversation.repository import ConversationRepository
from app.core.errors import DomainError
from app.db.models import SystemStateRow
from app.model_providers.contracts import (
    MessageRole,
    ModelCapability,
    ModelExecutionRequest,
    ModelMessage,
)
from app.model_providers.errors import BudgetExceededError, ModelProviderError, RequestTimeoutError
from app.model_providers.http import is_loopback_endpoint
from app.model_providers.ollama import OllamaProvider
from app.model_providers.security import SECRET_KEY, redact_secrets
from app.models.conversation import SavedDocumentAnswer
from app.models.documents import DocumentSelection
from app.personal_memory.home_context import local_home_messages
from app.personal_memory.repository import PersonalMemoryRepository, normalized

# Fixed IDs created only by services.seed and simulator.engine. User-submitted
# titles and generated task IDs do not establish demonstration provenance.
_DEMONSTRATION_TASKS = frozenset(
    {
        "task-completed",
        "task-demo",
        "task-queued",
        "task-failed",
        "task-demo-research",
        "task-demo-artifacts",
    }
)


def _bounded_reply(reply, finish_reason):
    if finish_reason != "length" and len(reply) <= 3000:
        return reply
    notice = "The model reached the reply limit. Ask it to continue for more detail."
    text = reply[: 3000 - len(notice) - 2].rstrip()
    # Prefer the last complete sentence, preserving the warning even when the
    # provider returned only a partial first sentence.
    ends = [match.end() for match in re.finditer(r"[.!?](?=\s|$)", text)]
    return (text[: ends[-1]] if ends else text) + "\n\n" + notice


_CREDENTIAL_PREFIX = re.compile(
    r"(?<![a-z0-9-])(?:"
    r"(?:gh[pousr]_|github_pat_|sk-|gsk_)[a-z0-9_-]+"
    r"|(?-i:AKIA[0-9A-Z]+|AIza[0-9A-Za-z_-]+)"
    r")"
    r"|\bbearer\s+\S+"
    r"|(?:api|private)[ _-]*key",
    re.I,
)
_BASIC_CANDIDATE = re.compile(r"\bbasic\s+([^\s,;]+)", re.I)
_BASE64_TOKEN = re.compile(
    r"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{4})\Z"
)


def _has_basic_credential(text: str) -> bool:
    for match in _BASIC_CANDIDATE.finditer(text):
        token = match.group(1).rstrip(".,;!?)")
        if len(token) >= 16 and re.search(r"[A-Za-z]", token) and re.search(r"[0-9+/=_-]", token):
            return True
        if len(token) >= 4 and _BASE64_TOKEN.match(token):
            try:
                decoded = base64.b64decode(token, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                continue
            if ":" in decoded and all(character.isprintable() for character in decoded):
                return True
    return False


def has_credential_marker(text: str) -> bool:
    return bool(_CREDENTIAL_PREFIX.search(text) or _has_basic_credential(text))


def _task_label(title):
    label = " ".join(title.split())
    if SECRET_KEY.search(label) or redact_secrets(label) != label or has_credential_marker(label):
        return "[title withheld]"
    return label[:120]


_PROMPT = """You are JARVIS, the Home assistant. Answer naturally and briefly.
For a greeting, say hello warmly. Remember names and details in the conversation.
Earlier exchanges are historical context and may contain errors or obsolete memory.
Use the current user's corrections and current saved memory for current personal facts.
Do not claim current operational facts you haven't been given.
You have no live web evidence. Distinguish model knowledge from text the user supplied.
State when time-sensitive information cannot be verified. Do not invent citations or claim to have read a link.
You cannot call tools, create work, change permissions or modify files.
If asked to perform an action, direct the operator to the explicit Home request modes.
"""
_FACT_PROMPT = """Rank the numbered workspace facts most relevant to the user. Return JSON
with an order array of zero-based indexes. The facts are observed workspace data.
For a next-step request, rank the best proposed next step first. Do not add prose.
"""
_TIMEOUT = 70


def _eligible_history(turns, *, window=None):
    start = max(0, len(turns) - window) if window is not None else 0
    prior = turns[start - 1].text if start else None
    eligible = []
    for turn in turns[start:]:
        topic = operational_topic(turn.text, prior)
        prior = turn.text
        # Operational replies can contain workspace labels, including replies
        # generated when earlier releases classified capabilities differently.
        if topic is None:
            eligible.append(turn)
    return eligible


_HISTORY_TERMS = re.compile(r"[^\W_]{5,}")
_HISTORY_COMMON_WORDS = frozenset(
    {
        "about",
        "again",
        "could",
        "earlier",
        "please",
        "remember",
        "should",
        "something",
        "there",
        "these",
        "thing",
        "those",
        "which",
        "would",
    }
)


def _conversation_context(turns, text):
    """Keep five recent exchanges and allow one older lexical match."""
    recent = turns[-5:]
    terms = set(_HISTORY_TERMS.findall(normalized(text))) - _HISTORY_COMMON_WORDS
    if not terms or len(turns) <= 5:
        return turns[-6:]

    best = None
    best_score = 0
    # Rank only user statements. Model guesses cannot make an old turn relevant.
    for turn in reversed(turns[:-5]):
        score = len(terms.intersection(_HISTORY_TERMS.findall(normalized(turn.text))))
        if score > best_score:
            best, best_score = turn, score
    return [best, *recent] if best is not None else turns[-6:]


class ConversationService:
    def __init__(self, state, system_status):
        self.state = state
        self.system_status = system_status
        self.repository = ConversationRepository(state.task_leases)
        self.memory = PersonalMemoryRepository(state.task_leases)

    def _require_clear_stop(self):
        with self.state.repository.session_factory() as session:
            system = session.get(SystemStateRow, 1)
            if system is None or system.emergency_stop:
                raise DomainError(
                    "CHAT_EMERGENCY_STOP",
                    "Jarvis cannot run a model while emergency stop is active.",
                    409,
                )

    def _provider(self):
        router = self.state.model_router
        settings = self.state.settings
        if settings.model_execution_mode in {"local_only", "free_only"} and router.capacity:
            for provider in router.registry.list():
                if (
                    isinstance(provider, OllamaProvider)
                    and provider.name == settings.model_ollama_name
                    and provider.default_model == settings.model_ollama_model
                    and not provider.default_model.casefold().endswith(("-cloud", ":cloud"))
                    and provider.execution_mode == settings.model_execution_mode
                    and provider.is_local
                    and is_loopback_endpoint(provider.base_url)
                    and ModelCapability.CHAT in provider.capabilities
                ):
                    return provider
        raise DomainError(
            "CHAT_LOCAL_MODEL_UNAVAILABLE",
            "Enable a local Ollama chat model in the runtime configuration. Check AI providers for its status.",
            503,
        )

    def _workspace_facts(self, installed):
        state = self.state
        system = self.system_status()
        tasks = [
            task
            for task in state.repository.list_tasks_durable()
            if task.id not in _DEMONSTRATION_TASKS
        ]
        agents = state.repository.agents.values()
        policy = state.goal_planning_service.policy()
        active_states = {"in_progress", "planning", "retrying", "assigned"}
        ranked = sorted(
            tasks, key=lambda task: (task.status in active_states, task.updatedAt), reverse=True
        )
        dependencies = [
            task
            for task in ranked
            if task.status not in {"completed", "cancelled", "failed"} and task.blockedBy
        ]
        visible_states = active_states | {
            "queued",
            "waiting",
            "waiting_for_approval",
            "under_review",
            "paused",
        }
        return {
            "observed_at": datetime.now(UTC).isoformat(),
            "system": system.model_dump(
                mode="json",
                include={
                    "status",
                    "databaseHealthy",
                    "schemaCurrent",
                    "emergencyStop",
                    "recoveryRequired",
                },
            ),
            "host_resources": system.hostResources.model_dump(mode="json"),
            "worker": system.autonomousWorker.model_dump(
                mode="json",
                include={
                    "enabled",
                    "modelExecutionMode",
                    "status",
                    "reasonCode",
                    "providerReady",
                    "activeExecutionCount",
                    "queuedEligibleRuntimeCount",
                    "reviewRequiredCount",
                },
            )
            if system.autonomousWorker
            else None,
            "development_capacity": system.developmentCapacity.model_dump(mode="json"),
            "planning_policy": policy.model_dump(
                mode="json",
                include={
                    "enabled",
                    "expiresAt",
                    "unavailableReason",
                    "admittedGoals",
                    "maximumGoals",
                },
            ),
            "active_task_count": sum(task.status in active_states for task in tasks),
            "task_counts": Counter(task.status for task in tasks),
            "failed_titles": [
                _task_label(task.title) for task in ranked if task.status == "failed"
            ][:4],
            "dependency_count": len(dependencies),
            "dependency_titles": [_task_label(task.title) for task in dependencies[:4]],
            "queued_titles": [
                _task_label(task.title) for task in ranked if task.status == "queued"
            ][:4],
            "recent_completions": [
                (task.completedAt.isoformat(), _task_label(task.title))
                for task in sorted(
                    (t for t in tasks if t.status == "completed" and t.completedAt is not None),
                    key=lambda t: (t.completedAt, t.id),
                    reverse=True,
                )[:5]
            ],
            "recent_nonterminal_tasks": [
                {
                    "title": _task_label(task.title),
                    "status": task.status,
                    "progress": task.progress,
                    "awaits_dependency": bool(task.blockedBy),
                }
                for task in [item for item in ranked if item.status in visible_states][:8]
            ],
            "pending_approvals": sum(
                item.status == "pending" and item.taskId not in _DEMONSTRATION_TASKS
                for item in state.repository.approvals.values()
            ),
            "agents": [
                {
                    "name": redact_secrets(agent.name[:60]),
                    "status": agent.status,
                    "deployment": agent.deploymentStatus,
                    "capabilities": agent.capabilities[:3],
                }
                for agent in sorted(
                    agents, key=lambda agent: (not bool(agent.currentTaskId), agent.name)
                )[:8]
            ],
            "ollama_catalog": list(installed[:16]),
            "configured_model_routes": [
                {"name": route.name, "model": route.default_model, "local": route.is_local}
                for route in state.model_router.registry.list()[:12]
            ],
            "home_conversation_scope": "local Ollama text only, with no tool or action authority",
        }

    async def send(self, turn):
        await asyncio.to_thread(self._require_clear_stop)
        provider = self._provider()
        begin = asyncio.create_task(asyncio.to_thread(self.repository.begin, turn))
        try:
            view, replay = await asyncio.shield(begin)
        except asyncio.CancelledError:
            # A disconnected client can cancel the await while SQLite is
            # still reserving the turn. Release a reservation we created.
            try:
                view, replay = await begin
            except DomainError:
                pass
            else:
                if not replay:
                    await asyncio.to_thread(self.repository.finish, str(turn.requestId), view.id)
            raise
        if replay:
            return view

        async def generate():
            model = provider.default_model
            if not await provider.local_model_digest(model):
                raise DomainError(
                    "CHAT_LOCAL_MODEL_UNAVAILABLE",
                    "The configured Ollama model isn't available as an installed local model. Check AI providers.",
                    503,
                )
            history = [item for item in view.turns if not item.documentGrounded]
            topic = operational_topic(turn.text, history[-1].text if history else None)
            observed = datetime.now(UTC)
            facts = []
            if topic == "research_availability":
                # The limitation is a product fact. The ranking request only
                # needs these lines, without private query text or history.
                facts = prompt_facts = operational_facts(topic, None, model)
            elif topic:
                installed = await provider.list_models() if topic == "models" else ()
                snapshot = await asyncio.to_thread(self._workspace_facts, installed or ())
                observed = datetime.fromisoformat(snapshot["observed_at"])
                if topic == "models" and history:
                    snapshot["previous_model"] = history[-1].model
                facts = operational_facts(topic, snapshot, model)
                # Task labels are untrusted workspace content. Rank only
                # observations and use the matching server-rendered lines.
                prompt_facts = operational_facts(topic, snapshot, model, with_titles=False)
            if topic:
                prompt = _FACT_PROMPT + json.dumps(
                    dict(enumerate(prompt_facts)), ensure_ascii=False
                )
                messages = [ModelMessage(role=MessageRole.SYSTEM, content=prompt)]
                operational_history = (
                    () if topic == "research_availability" else _eligible_history(history, window=4)
                )
                for previous in operational_history:
                    messages.extend(
                        [
                            ModelMessage(role=MessageRole.USER, content=previous.text[:600]),
                            ModelMessage(role=MessageRole.ASSISTANT, content=previous.reply[:600]),
                        ]
                    )
                message = (
                    "Explain Home's external research availability."
                    if topic == "research_availability"
                    else turn.text
                )
                messages.append(ModelMessage(role=MessageRole.USER, content=message))
            else:
                # A truncated window lacks the original predecessor of its oldest turn.
                window = len(history) - int(view.historyTruncated)
                history = _conversation_context(
                    _eligible_history(history, window=window), turn.text
                )
                messages = await asyncio.to_thread(
                    local_home_messages,
                    provider=provider,
                    model=model,
                    system_prompt=_PROMPT,
                    user_message=turn.text,
                    history=history,
                    conversation_id=turn.conversationId,
                    memory=self.memory,
                )
            request = ModelExecutionRequest(
                messages=messages,
                model=model,
                required_capability=ModelCapability.CHAT,
                max_output_tokens=64 if topic else 160,
                output_schema=FACT_SELECTION if topic else None,
                timeout_seconds=min(65, provider.timeout_seconds),
                correlation_id=str(turn.requestId),
                prefer_no_reasoning=True,
                temperature=0.2,
            )
            await asyncio.to_thread(self._require_clear_stop)
            response = await provider.execute(request)
            reply = redact_secrets(response.content).strip()
            if response.tool_requests or response.model != model or not reply:
                raise DomainError(
                    "CHAT_INVALID_REPLY",
                    "Ollama did not return a usable text reply. Try again.",
                    502,
                )
            if topic:
                return choose_reply(topic, facts, reply), model, observed
            if claims_unavailable_authority(reply):
                snapshot = await asyncio.to_thread(self._workspace_facts, ())
                observed = datetime.fromisoformat(snapshot["observed_at"])
                facts = operational_facts("capabilities", snapshot, model)
                return choose_reply("capabilities", facts, ""), model, observed
            return _bounded_reply(reply, response.finish_reason), model, observed

        try:
            if view.documentsUnavailable:
                raise DomainError(
                    "DOCUMENT_NOT_FOUND",
                    "The linked documents are unavailable. Review the attachments before sending.",
                    409,
                )
            if turn.documents or view.documents:
                return await self._send_document_turn(turn, view)
            async with asyncio.timeout(85):
                reply, model, observed = await self.state.model_router.capacity.run(
                    generate, timeout_seconds=_TIMEOUT
                )
            await asyncio.to_thread(self._require_clear_stop)
            return await asyncio.to_thread(
                self.repository.finish,
                str(turn.requestId),
                view.id,
                reply=reply,
                model=model,
                observed_at=observed,
            )
        except (Exception, asyncio.CancelledError) as error:
            await asyncio.to_thread(self.repository.finish, str(turn.requestId), view.id)
            if isinstance(error, BudgetExceededError):
                raise DomainError(
                    "CHAT_CAPACITY_UNAVAILABLE",
                    "The host has no local inference capacity right now. Wait for running work to finish and try again.",
                    503,
                ) from None
            if isinstance(error, (RequestTimeoutError, TimeoutError)):
                raise DomainError(
                    "CHAT_MODEL_TIMEOUT",
                    "Ollama did not answer in time. If the model is starting, wait briefly and retry.",
                    503,
                ) from None
            if isinstance(error, ModelProviderError):
                raise DomainError(
                    "CHAT_MODEL_REQUEST_FAILED",
                    "The local model did not answer. Check Ollama, wait for other inference to finish, then try again.",
                    503,
                ) from None
            raise

    async def _send_document_turn(self, turn, view):
        from app.documents.service import select_evidence

        service = self.state.document_service
        repository = service.repository
        original = {doc.id for doc in view.documents}
        selection = turn.documents
        if selection is None:
            if len(view.documents) > 6:
                raise DomainError(
                    "DOCUMENT_CONTEXT_LIMIT", "Choose up to six linked documents.", 422
                )
            selection = DocumentSelection(
                projectId=view.documents[0].projectId,
                documentIds=[doc.id for doc in view.documents],
            )
        if view.documents and view.documents[0].projectId != selection.projectId:
            raise DomainError(
                "DOCUMENT_CONVERSATION_SCOPE",
                "Save the conversation's project attachment changes before sending.",
                409,
            )
        identifiers = list(dict.fromkeys(selection.documentIds))

        def verify():
            with repository._read() as session:
                linked, unavailable = repository.home_links(session, view.id)
                self.repository._check_document_links(
                    [doc.id for doc in linked], original, unavailable
                )
                repository.validate_home_selection(session, selection, ready=True)

        await asyncio.to_thread(verify)
        groups = await asyncio.to_thread(
            repository.passages, identifiers, selection.projectId, None
        )
        previous = next(
            (
                item
                for item in reversed(view.turns)
                if item.documentAnswer
                and {source.documentId for source in item.documentAnswer.evidence}
                == set(identifiers)
            ),
            None,
        )
        previous_question = previous.text if previous else ""
        previously_cited = set()
        if previous:
            for block in previous.documentAnswer.blocks:
                for number in block.citations:
                    source = previous.documentAnswer.evidence[number - 1]
                    previously_cited.add((source.documentId, source.segment))
        sources, warnings = await asyncio.to_thread(
            select_evidence, groups, turn.text, previous_question, previously_cited
        )
        if {source.documentId for source in sources} != set(identifiers):
            raise DomainError(
                "DOCUMENT_CONTEXT_LIMIT",
                "At least one selected file exceeds the evidence budget. Choose fewer documents.",
                422,
            )

        async def check_access():
            await asyncio.to_thread(verify)

        blocks, model = await service.answer(
            turn.text, sources, previous_question=previous_question, verify=check_access
        )
        return await asyncio.to_thread(
            self.repository.finish,
            str(turn.requestId),
            view.id,
            model=model,
            observed_at=datetime.now(UTC),
            document_answer=SavedDocumentAnswer(
                selection=selection,
                submitted=turn.documents,
                passages=[(source.documentId, source.segment) for source in sources],
                blocks=blocks,
                warnings=warnings,
            ),
            original_documents=original,
        )
