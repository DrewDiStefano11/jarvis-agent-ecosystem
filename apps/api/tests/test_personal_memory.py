from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app.conversation.repository import ConversationTurnRow
from app.goals.repository import ConversationRow
from app.main import DATABASE_REVISION, create_app
from app.personal_memory.repository import PersonalMemoryRepository
from tests.test_persistence import database_url
from tests.test_result_review import accept_knowledge, paused  # noqa: F401

ORIGIN = "http://localhost:5173"
MEMORY = "/api/personal-memory"
PREVIOUS_REVISION = "20261224_home_provider_join"


@pytest.fixture
def local_api(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_ORIGIN", ORIGIN)
    monkeypatch.setenv("JARVIS_DATA_DIRECTORY", str(tmp_path))
    url = database_url(tmp_path / "memory.db")
    app = create_app(database_url=url)
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        yield client, app, url


def seed_conversation(app, title, *messages):
    conversation_id = f"chat-{uuid4().hex}"
    now = datetime.now(UTC)
    ids = [str(uuid4()) for message in messages]
    with app.state.task_leases._write() as session:
        session.add(ConversationRow(id=conversation_id, title=title, created_at=now))
        session.flush()
        for index, (identifier, message) in enumerate(zip(ids, messages, strict=True)):
            timestamp = now + timedelta(seconds=index)
            session.add(
                ConversationTurnRow(
                    id=identifier,
                    conversation_id=conversation_id,
                    text=message,
                    reply="Fixture response",
                    model="fixture:local",
                    started_at=timestamp,
                    observed_at=timestamp,
                    state="completed",
                )
            )
    return conversation_id, ids


def saved(client, **fields):
    response = client.post(MEMORY, json={"category": "fact", **fields})
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()["data"]


def test_semantic_recall_uses_only_current_eligible_records(local_api):
    client, app, _ = local_api
    identifier, turns = seed_conversation(app, "North", "I prefer silent notifications.")
    scope = f"{MEMORY}/conversations/{identifier}"
    controls = {"projectId": "north", "recallEnabled": True}
    client.put(scope, json=controls).raise_for_status()
    target = saved(
        client,
        text="I prefer silent notifications.",
        category="preference",
        projectId="north",
        conversationId=identifier,
        turnId=turns[0],
    )
    saved(client, text="Other project's secret", projectId="south")
    saved(client, text="Never run the compressor", category="instruction")
    saved(
        client,
        text="Unreviewed guess",
        source="inferred",
        projectId="north",
        conversationId=identifier,
        turnId=turns[0],
    )
    unrelated = saved(client, text="Hydrogen inventory.")
    batches = []

    class Embeddings:
        def scores(self, endpoint, query, candidates):
            batches.append(candidates)
            assert query == "Should alerts make a sound?"
            return [0.9 if "notifications" in value else 0.01 for value in candidates]

    store = PersonalMemoryRepository(app.state.task_leases, embeddings=Embeddings())

    def recall():
        return store.select_recall(
            "alerts make sound",
            conversation_id=identifier,
            accept=lambda item: True,
            exclude_category="instruction",
            semantic_endpoint="http://127.0.0.1:11434",
            semantic_query="Should alerts make a sound?",
        )

    assert recall() == []
    assert batches == []
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    assert [str(item.id) for item in recall()] == [target["id"]]
    assert set(batches[-1]) == {target["text"], unrelated["text"]}
    change = client.patch(
        f"{MEMORY}/{target['id']}",
        json={"revision": target["revision"], "text": "Audible notifications."},
    )
    change.raise_for_status()
    corrected = change.json()["data"]
    assert [str(item.id) for item in recall()] == [corrected["id"]]
    assert target["text"] not in batches[-1]
    client.delete(f"{MEMORY}/{corrected['id']}?revision=1").raise_for_status()
    assert recall() == []
    assert batches[-1] == [unrelated["text"]]
    client.put(scope, json=controls | {"recallEnabled": False}).raise_for_status()
    before = len(batches)
    assert recall() == []
    assert len(batches) == before


def test_project_topic_overrides_workspace_default_until_deleted(local_api):
    client, _, _ = local_api
    identifier, _ = seed_conversation(client.app, "North", "How should alerts sound?")
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    client.put(
        f"{MEMORY}/conversations/{identifier}",
        json={
            "projectId": "north",
            "recallEnabled": True,
        },
    ).raise_for_status()
    default = saved(client, text="Alerts are audible.", topic="Alerts")
    override = saved(client, text="Alerts are silent.", topic="Alerts", projectId="north")

    def preview():
        response = client.post(
            f"{MEMORY}/recall-preview",
            json={
                "query": "audible alerts",
                "conversationId": identifier,
            },
        )
        response.raise_for_status()
        return [item["id"] for item in response.json()["data"]]

    assert preview() == [override["id"]]
    client.delete(f"{MEMORY}/{override['id']}?revision=1").raise_for_status()
    assert preview() == [default["id"]]


def test_mem0_snapshot_recalls_older_scoped_records_and_rebuilds_after_edits(
    local_api, monkeypatch, tmp_path
):
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
    monkeypatch.setenv("MEM0_DIR", str(tmp_path / "mem0"))
    pytest.importorskip("mem0", exc_type=ImportError)
    from app.personal_memory.mem0_recall import Mem0Recall

    client, app, _ = local_api
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    thread, turns = seed_conversation(app, "North", "Record the photography process.")
    scope = f"{MEMORY}/conversations/{thread}"
    client.put(scope, json={"projectId": "north", "recallEnabled": True}).raise_for_status()
    original = saved(
        client,
        text="Photographs use ultraviolet barcodes.",
        projectId="north",
        conversationId=thread,
        turnId=turns[0],
    )
    for index in range(30):
        saved(client, text=f"Inspection {index} finished.", projectId="north")
    saved(client, text="South uses a secret marker.", projectId="south")
    saved(
        client,
        text="An unconfirmed marker.",
        projectId="north",
        conversationId=thread,
        turnId=turns[0],
        source="inferred",
    )

    calls = []

    class Embeddings:
        model = "fixture:local"

        def vectors(self, endpoint, texts, *, budget_seconds):
            calls.append(texts)
            return [
                [1.0, 0.0] if index == 0 or "barcodes" in text else [0.0, 1.0]
                for index, text in enumerate(texts)
            ]

        def scores(self, *_):
            pytest.fail("Native fallback would mask an SDK failure in this test")

    embeddings = Embeddings()
    store = PersonalMemoryRepository(
        app.state.task_leases,
        embeddings=embeddings,
        framework=Mem0Recall(embeddings),
    )

    def recall():
        return store.select_recall(
            "invisible light",
            conversation_id=thread,
            accept=lambda _: True,
            exclude_category="instruction",
            semantic_endpoint="http://127.0.0.1:11434",
            semantic_query="How are images tagged with invisible light?",
        )

    (first,) = recall()
    assert str(first.id) == original["id"] and str(first.turnId) == turns[0]
    assert len(calls[-1]) == 32
    assert all("secret" not in text and "unconfirmed" not in text for text in calls[-1])
    response = client.patch(
        f"{MEMORY}/{original['id']}",
        json={
            "revision": 1,
            "text": "Photos use infrared barcodes.",
        },
    )
    response.raise_for_status()
    corrected = response.json()["data"]
    assert [str(item.id) for item in recall()] == [corrected["id"]]
    assert original["text"] not in calls[-1]
    client.delete(f"{MEMORY}/{corrected['id']}?revision=1").raise_for_status()
    assert recall() == []
    assert corrected["text"] not in calls[-1]
    client.put(scope, json={"projectId": "north", "recallEnabled": False}).raise_for_status()
    assert recall() == []
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_accepted_work_references_check_scope_and_live_result_permissions(paused):  # noqa: F811
    app, client, worker_actor, _, execution, origin = paused
    reviewer, receipt, _ = accept_knowledge(paused)
    task = client.get(f"/api/tasks/{execution.taskId}").json()["data"]
    identifier, _ = seed_conversation(app, "Review scope", "Use accepted work")
    scope_path = f"{MEMORY}/conversations/{identifier}"
    path = f"{scope_path}/accepted-work"
    control = {"recallEnabled": False, "projectId": task["projectId"]}
    client.put(scope_path, headers=origin, json=control).raise_for_status()
    body = {"artifactIds": [receipt["artifactId"]]}
    assert client.post(path, json=body).status_code == 403
    assert client.post(path, headers=origin, json=body).status_code == 403
    assert (
        client.post(path, headers=origin | {"X-Jarvis-Actor-Id": "unknown"}, json=body).status_code
        == 403
    )

    response = client.post(path, headers=reviewer, json=body)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    (reference,) = response.json()["data"]
    assert reference == {
        "artifactId": receipt["artifactId"],
        "sourceTaskId": execution.taskId,
        "reviewId": receipt["id"],
        "executionId": execution.executionId,
        "resultHash": receipt["resultHash"],
    }
    assert (
        client.post(
            path, headers=reviewer, json={"artifactIds": body["artifactIds"] * 2}
        ).status_code
        == 422
    )
    assert (
        client.post(path, headers=reviewer, json={"artifactIds": ["missing-artifact"]}).status_code
        == 404
    )
    assert (
        client.post(path, headers=reviewer, json=body | {"allowCrossProject": True}).status_code
        == 422
    )
    client.put(
        scope_path, headers=origin, json=control | {"projectId": "elsewhere"}
    ).raise_for_status()
    denied = client.post(path, headers=reviewer, json=body)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "CONTEXT_REVIEWED_ARTIFACT_PROJECT"
    client.put(scope_path, headers=origin, json=control).raise_for_status()
    # An existing worker identity cannot borrow the reviewer's prior artifact lookup.
    denied = client.post(path, headers=origin | {"X-Jarvis-Actor-Id": worker_actor}, json=body)
    assert denied.status_code == 403
    app.state.identity_service.transition(reviewer["X-Jarvis-Actor-Id"], "suspended")
    denied = client.post(path, headers=reviewer, json=body)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "RESULT_REVIEW_PERMISSION_DENIED"


async def test_durable_accepted_work_stays_scoped_and_out_of_chat_history(paused, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from app.model_providers.contracts import ModelExecutionResponse
    from app.personal_memory.tables import AcceptedWorkRow

    app, client, worker_actor, _, execution, origin = paused
    reviewer, receipt, _ = accept_knowledge(paused)
    actor_id = reviewer["X-Jarvis-Actor-Id"]
    task = client.get(f"/api/tasks/{execution.taskId}").json()["data"]
    identifier, _ = seed_conversation(app, "Private scope", "Old transcript marker")
    scope = f"{MEMORY}/conversations/{identifier}"
    path = f"{scope}/accepted-work"
    control = {"recallEnabled": False, "projectId": task["projectId"]}
    client.put(scope, headers=origin, json=control).raise_for_status()
    body = {"artifactIds": [receipt["artifactId"]]}
    worker = origin | {"X-Jarvis-Actor-Id": worker_actor}

    assert client.put(path, headers=worker, json=body).status_code == 403
    assert (
        client.put(
            path, headers=reviewer | {"Origin": "https://example.invalid"}, json=body
        ).status_code
        == 403
    )
    saved_selection = client.put(path, headers=reviewer, json=body)
    assert saved_selection.is_success, saved_selection.text
    expected = saved_selection.json()["data"]
    assert expected["references"][0]["resultHash"] == receipt["resultHash"]
    assert client.get(path, headers=reviewer).json()["data"] == expected
    assert client.get(path, headers=worker).json()["data"]["references"] == []
    with app.state.task_leases.session_factory() as session:
        saved = session.get(AcceptedWorkRow, (identifier, actor_id))
        assert saved.references == expected["references"]

    requests = []
    revoke = False

    async def execute(request):
        requests.append(request)
        if revoke:
            app.state.identity_service.transition(actor_id, "suspended")
        return ModelExecutionResponse(
            content="Private answer from fixture.",
            provider="ollama",
            model="fixture:local",
            latency_ms=1,
        )

    async def admitted(generate, *, timeout_seconds):
        assert timeout_seconds > 0
        return await generate()

    async def digest(model):
        assert model == "fixture:local"
        return "a" * 64

    fake = SimpleNamespace(
        default_model="fixture:local",
        local_model_digest=digest,
        execute=execute,
        timeout_seconds=65,
    )
    monkeypatch.setattr(app.state.conversation_service, "_provider", lambda: fake)
    monkeypatch.setattr(
        app.state.model_router, "capacity", SimpleNamespace(run=admitted), raising=False
    )
    query = body | {"text": "What did the accepted checklist cover?"}

    def ask(value=query):
        return client.post(f"{path}/answer", headers=reviewer, json=value)

    assert ask(query | {"artifactIds": ["other"]}).status_code == 409
    client.put(scope, headers=origin, json=control | {"projectId": "elsewhere"}).raise_for_status()
    assert client.get(path, headers=reviewer).status_code == 403
    assert ask().status_code == 403
    assert not requests
    client.put(scope, headers=origin, json=control).raise_for_status()

    response = ask()
    assert response.is_success, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["data"]["references"] == expected["references"]
    prompt = requests[-1].messages[-1].content
    assert "Level 1 trapeze prefab QC checklist" in prompt
    assert receipt["artifactId"] in prompt and receipt["resultHash"] in prompt
    assert "Old transcript marker" not in prompt
    assert requests[-1].tools == []
    assert (
        "Private answer" not in client.get(f"/api/conversations/{identifier}", headers=origin).text
    )
    assert (
        client.post(
            "/api/conversations/qualified-turns",
            headers=reviewer,
            json={
                "requestId": str(uuid4()),
                "text": query["text"],
                "artifactIds": body["artifactIds"],
            },
        ).status_code
        == 422
    )

    monkeypatch.setattr("app.personal_memory.accepted_work._INPUT_BYTES", 40)
    assert ask().status_code == 422
    assert len(requests) == 1
    monkeypatch.setattr("app.personal_memory.accepted_work._INPUT_BYTES", 10_000)
    client.put(path, headers=reviewer, json={"artifactIds": []}).raise_for_status()
    assert ask().status_code == 409
    client.put(path, headers=reviewer, json=body).raise_for_status()

    revoke = True
    denied = ask()
    assert denied.status_code == 403
    assert "Private answer" not in denied.text
    assert client.get(path, headers=reviewer).status_code == 403
    assert ask().status_code == 403
    assert len(requests) == 2


def test_crud_revision_duplicate_conflict_and_restart(local_api):
    client, _, url = local_api
    original = saved(client, text="The release is Friday", topic="Release day")
    duplicate = client.post(MEMORY, json={"category": "fact", "text": " THE RELEASE is  FRIDAY "})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "MEMORY_DUPLICATE"
    contradiction = client.post(
        MEMORY, json={"text": "The release is Monday", "category": "fact", "topic": "release day"}
    )
    assert contradiction.status_code == 409
    assert contradiction.json()["error"]["code"] == "MEMORY_CONTRADICTION"
    path = f"{MEMORY}/{original['id']}"
    correction = client.patch(path, json={"text": "The release is Monday", "revision": 1})
    assert correction.status_code == 200, correction.text
    current = correction.json()["data"]
    assert current["supersedesId"] == original["id"]
    assert client.patch(path, json={"text": "Stale edit", "revision": 1}).status_code == 409
    assert client.post(f"{MEMORY}/search", json={"query": "Friday"}).json()["data"] == []
    history = client.post(f"{MEMORY}/search", json={"status": "superseded"}).json()["data"]
    assert [item["id"] for item in history] == [original["id"]]

    restarted = create_app(database_url=url)
    with TestClient(restarted, headers={"Origin": ORIGIN}) as reopened:
        assert reopened.post(f"{MEMORY}/search", json={}).json()["data"] == [current]
        assert (
            reopened.delete(f"{MEMORY}/{current['id']}", params={"revision": 1}).status_code == 200
        )
        assert reopened.get(f"{MEMORY}/{current['id']}").status_code == 404
        assert reopened.post(f"{MEMORY}/search", json={}).json()["data"] == []


def test_suggestions_source_scoping_and_conversation_search(local_api):
    client, app, _ = local_api
    project_a, (turn_a,) = seed_conversation(app, "Roadmap", "Cedar Beacon ships this week")
    project_b, (turn_b,) = seed_conversation(app, "Planning", "Cedar backlog")
    for identifier, project in [(project_a, "north"), (project_b, "south")]:
        response = client.put(
            f"{MEMORY}/conversations/{identifier}",
            json={"projectId": project, "recallEnabled": True},
        )
        assert response.status_code == 200, response.text

    response = client.post(f"{MEMORY}/conversations/search", json={"query": "cedar beacon"})
    assert [match["conversationId"] for match in response.json()["data"]] == [project_a, project_b]
    filtered = client.post(
        f"{MEMORY}/conversations/search", json={"query": "cedar", "projectId": "south"}
    )
    (match,) = filtered.json()["data"]
    assert match["turnId"] == turn_b
    assert "Cedar backlog" in match["excerpt"]
    assert client.get(f"/api/conversations/{match['conversationId']}").status_code == 200

    fields = {
        "category": "project_note",
        "text": "Cedar Beacon release",
        "source": "inferred",
        "projectId": "north",
        "conversationId": project_a,
        "turnId": turn_a,
    }
    cross_project = client.post(MEMORY, json=fields | {"projectId": "south"})
    assert cross_project.json()["error"]["code"] == "MEMORY_SOURCE_SCOPE"
    wrong_turn = client.post(MEMORY, json=fields | {"turnId": turn_b})
    assert wrong_turn.json()["error"]["code"] == "MEMORY_SOURCE_NOT_FOUND"
    suggestion = saved(client, **fields)
    assert suggestion["status"] == "suggested"
    assert client.post(f"{MEMORY}/search", json={}).json()["data"] == []
    assert client.post(f"{MEMORY}/search", json={"status": "suggested"}).json()["data"] == [
        suggestion
    ]
    response = client.post(f"{MEMORY}/{suggestion['id']}/approve", json={"revision": 1})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["source"] == "inferred"
    assert client.post(f"{MEMORY}/search", json={"projectId": "south"}).json()["data"] == []
    denied = client.put(
        f"{MEMORY}/conversations/{project_a}", json={"projectId": "south", "recallEnabled": True}
    )
    assert denied.status_code == 409


def test_recall_is_opt_in_bounded_and_isolated(local_api):
    client, app, _ = local_api
    thread, _ = seed_conversation(app, "North release", "Cedar Beacon")
    saved(client, projectId="north", text="Cedar Beacon ready")
    saved(client, projectId="south", text="Cedar Beacon secret")
    saved(client, text="Cedar notes")
    saved(client, text="Unrelated information")
    expired = saved(
        client, text="Cedar expired", expiresAt=(datetime.now(UTC) + timedelta(hours=1)).isoformat()
    )
    deleted = saved(client, text="Cedar deleted")
    assert client.delete(f"{MEMORY}/{deleted['id']}", params={"revision": 1}).status_code == 200
    with app.state.task_leases._write() as session:
        session.execute(
            text("UPDATE personal_memories SET expires_at = :expiry WHERE id = :id"),
            {"expiry": "2024-01-01 00:00:00", "id": expired["id"]},
        )

    def preview():
        response = client.post(
            f"{MEMORY}/recall-preview",
            json={
                "query": "cedar beacon",
                "conversationId": thread,
            },
        )
        assert response.status_code == 200, response.text
        return [item["text"] for item in response.json()["data"]]

    store = PersonalMemoryRepository(app.state.task_leases)
    assert preview() == []
    assert store.recall("cedar beacon", conversation_id=thread, character_budget=100) == []
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    client.put(
        f"{MEMORY}/conversations/{thread}", json={"recallEnabled": True, "projectId": "north"}
    ).raise_for_status()
    assert preview() == ["Cedar Beacon ready", "Cedar notes"]
    assert [
        item.text
        for item in store.recall("cedar beacon", conversation_id=thread, character_budget=18)
    ] == ["Cedar Beacon ready"]
    assert [
        item.text
        for item in store.recall("cedar beacon", conversation_id=thread, character_budget=100)
    ] == ["Cedar Beacon ready", "Cedar notes"]
    assert [
        item.text
        for item in store.recall("cedar beacon", conversation_id=None, character_budget=100)
    ] == ["Cedar notes"]
    client.put(
        f"{MEMORY}/conversations/{thread}", json={"recallEnabled": False, "projectId": "north"}
    ).raise_for_status()
    assert store.recall("cedar beacon", conversation_id=thread, character_budget=100) == []
    assert preview() == []


def test_local_origin_and_openapi(local_api):
    client, _, _ = local_api
    assert (
        client.post(
            f"{MEMORY}/search", json={}, headers={"Origin": "https://example.test"}
        ).status_code
        == 403
    )
    assert client.post(f"{MEMORY}/search", json={}, headers={"Origin": ""}).status_code == 403
    assert (
        client.post(
            f"{MEMORY}/search", json={}, headers={"X-Forwarded-For": "127.0.0.1"}
        ).status_code
        == 403
    )
    schema = client.get("/openapi.json").json()
    assert "post" in schema["paths"][f"{MEMORY}/search"]
    assert client.post(f"{MEMORY}/search", json={"limit": 51}).status_code == 422


def test_upgrade_and_guarded_downgrade(tmp_path, monkeypatch):
    url = database_url(tmp_path / "upgrade.db")
    monkeypatch.setenv("JARVIS_DATABASE_URL", url)
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(config, PREVIOUS_REVISION)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO workspace_conversations (id, title, created_at) VALUES "
                "('chat-existing', 'Old title', '2026-01-01')"
            )
        )
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == DATABASE_REVISION
        )
        assert connection.scalar(text("SELECT title FROM workspace_conversations")) == "Old title"
    command.downgrade(config, PREVIOUS_REVISION)
    assert "personal_memories" not in inspect(engine).get_table_names()
    command.upgrade(config, "head")
    with engine.begin() as connection:
        connection.execute(text("UPDATE workspace_memory_controls SET recall_enabled = TRUE"))
    with pytest.raises(RuntimeError, match="workspace recall setting"):
        command.downgrade(config, PREVIOUS_REVISION)
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == DATABASE_REVISION
        )
    engine.dispose()


def test_accepted_work_upgrade_and_rollback_preserve_library_and_memory(tmp_path, monkeypatch):
    url = database_url(tmp_path / "accepted-work.db")
    monkeypatch.setenv("JARVIS_DATABASE_URL", url)
    monkeypatch.setenv("JARVIS_DATA_DIRECTORY", str(tmp_path))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    document_revision = "20261229_document_library"
    accepted_revision = "20261229_home_accepted_work"
    command.upgrade(config, document_revision)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO workspace_conversations (id, title, created_at) "
                "VALUES ('existing-chat', 'Existing conversation', '2026-01-01')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO personal_memories "
                "(id, text, normalized_text, category, source, status, conversation_id, "
                "revision, created_at, updated_at) "
                "VALUES ('saved-memory', 'Saved note', 'saved note', 'fact', 'manual', "
                "'active', 'existing-chat', 1, '2026-01-01', '2026-01-01')"
            )
        )
        connection.execute(
            text("INSERT INTO document_blobs (digest, content) VALUES (:digest, :content)"),
            {"digest": "a" * 64, "content": b"Preserve this original"},
        )
        connection.execute(
            text(
                "INSERT INTO documents (id, digest, scope, name, format, size, created_at, status, segments) "
                "VALUES ('saved-doc', :digest, 'personal', 'original.txt', 'txt', 22, '2026-01-01', "
                "'ready', 0)"
            ),
            {"digest": "a" * 64},
        )
    command.upgrade(config, accepted_revision)
    with engine.begin() as connection:
        connection.execute(
            text(
                'INSERT INTO home_accepted_work_selections (conversation_id, actor_id, "references") '
                "VALUES ('existing-chat', 'fixture-reader', '[]')"
            )
        )
    with pytest.raises(RuntimeError, match="Clear saved accepted-work selections"):
        command.downgrade(config, document_revision)
    with engine.begin() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == accepted_revision
        )
        assert (
            connection.scalar(text("SELECT actor_id FROM home_accepted_work_selections"))
            == "fixture-reader"
        )
        connection.execute(text("DELETE FROM home_accepted_work_selections"))
    command.downgrade(config, document_revision)
    assert not inspect(engine).has_table("home_accepted_work_selections")
    command.upgrade(config, accepted_revision)
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == accepted_revision
        )
        assert connection.scalar(text("SELECT text FROM personal_memories")) == "Saved note"
        assert connection.scalar(text("SELECT name FROM documents")) == "original.txt"
        assert (
            connection.scalar(text("SELECT content FROM document_blobs"))
            == b"Preserve this original"
        )
        assert connection.scalar(text("PRAGMA integrity_check")) == "ok"
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()


def test_summary_bounded_persisted_attributed_and_stale(local_api):
    client, app, url = local_api
    identifier, source_turns = seed_conversation(
        app, "Summary test", *(f"Message {index} " + "x" * 200 for index in range(9))
    )
    path = f"{MEMORY}/conversations/{identifier}/summary"
    assert client.get(path).json()["data"] is None
    response = client.post(path)
    assert response.status_code == 200, response.text
    summary = response.json()["data"]
    assert summary["source"] == "extractive"
    assert summary["completedTurns"] == 9
    assert not summary["stale"]
    assert [item["turnId"] for item in summary["excerpts"]] == source_turns[-6:]
    assert all(
        len(item["userExcerpt"]) == 120 and item["assistantExcerpt"] == "Fixture response"
        for item in summary["excerpts"]
    )

    with app.state.task_leases._write() as session:
        now = datetime.now(UTC) + timedelta(minutes=1)
        session.add(
            ConversationTurnRow(
                id=str(uuid4()),
                conversation_id=identifier,
                text="New material",
                reply="New fixture reply",
                model="fixture:local",
                started_at=now,
                observed_at=now,
                state="completed",
            )
        )
    restarted = create_app(database_url=url)
    with TestClient(restarted, headers={"Origin": ORIGIN}) as reopened:
        assert reopened.get(path).json()["data"] == summary | {"stale": True}
        assert reopened.post(path).json()["data"]["completedTurns"] == 10
        assert reopened.delete(path).status_code == 200
        assert reopened.get(path).json()["data"] is None


def test_non_utc_expiration_preserves_instant_on_create_and_correction(local_api):
    client, app, _ = local_api
    offset = timezone(timedelta(hours=-7))
    instant = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    original = saved(client, text="Cedar expiry", expiresAt=instant.astimezone(offset).isoformat())
    path = f"{MEMORY}/{original['id']}"
    assert datetime.fromisoformat(original["expiresAt"]) == instant
    assert client.get(path).json()["data"] == original
    assert client.post(f"{MEMORY}/search", json={"query": "cedar"}).json()["data"] == [original]

    updated_instant = instant + timedelta(minutes=10)
    response = client.patch(
        path,
        json={
            "text": "Cedar corrected expiry",
            "revision": 1,
            "expiresAt": updated_instant.astimezone(offset).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    correction = response.json()["data"]
    assert datetime.fromisoformat(correction["expiresAt"]) == updated_instant
    assert client.get(f"{MEMORY}/{correction['id']}").json()["data"] == correction
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    assert [
        item.id
        for item in PersonalMemoryRepository(app.state.task_leases).recall(
            "cedar", conversation_id=None, character_budget=200
        )
    ] == [UUID(correction["id"])]


def test_conversation_search_normalizes_unicode_in_title_turn_and_excerpt(local_api):
    client, app, _ = local_api
    identifier, (turn_id,) = seed_conversation(
        app, "ÉTÉ project", "Background " * 30 + "Straße release"
    )
    with app.state.task_leases._write() as session:
        session.get(ConversationTurnRow, turn_id).reply = "Background " * 30 + "ＡＢＣ code"
    for query, excerpt_text in (("été", None), ("STRASSE", "Straße"), ("ABC", "ＡＢＣ")):
        response = client.post(f"{MEMORY}/conversations/search", json={"query": query})
        assert response.status_code == 200, response.text
        (match,) = response.json()["data"]
        assert match["conversationId"] == identifier
        assert match["turnId"] == turn_id
        if excerpt_text:
            assert excerpt_text in match["excerpt"]


@pytest.mark.parametrize(
    "instructions",
    [
        ["Cedar Beacon: ".ljust(1600, "x")],
        [f"Cedar Beacon: instruction {index}" for index in range(12)],
    ],
    ids=["instruction-fills-budget", "instructions-fill-candidate-limit"],
)
def test_local_home_context_uses_opted_in_memory_and_bounded_paired_history(
    local_api, instructions
):
    import json

    from app.model_providers.contracts import MessageRole
    from app.model_providers.ollama import OllamaProvider
    from app.models.conversation import ConversationTurn
    from app.personal_memory.home_context import local_home_messages

    client, app, _ = local_api
    thread, _ = seed_conversation(app, "Release", "Cedar Beacon")
    saved(client, text="Cedar Beacon release name")
    for instruction in instructions:
        saved(client, category="instruction", text=instruction)
    saved(client, projectId="other", text="Cedar Beacon secret from another project")
    history = [
        ConversationTurn(
            id=uuid4(),
            text=f"User {index} " + "界" * 550,
            reply=f"Assistant {index} " + "😀" * 300,
            model="fixture:local",
            observedAt=datetime.now(UTC),
        )
        for index in range(10)
    ]
    store = PersonalMemoryRepository(app.state.task_leases)
    provider = OllamaProvider(default_model="fixture:local", execution_mode="local_only")

    def render(user_message="What is Cedar Beacon?"):
        return local_home_messages(
            provider=provider,
            model=provider.default_model,
            system_prompt="Stable system prompt.",
            user_message=user_message,
            history=history,
            conversation_id=thread,
            memory=store,
        )

    assert render()[0].content == "Stable system prompt."
    assert "saved_memory" not in " ".join(message.content for message in render())
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    preview = client.post(
        f"{MEMORY}/recall-preview",
        json={"query": "Cedar Beacon", "conversationId": thread},
    ).raise_for_status()
    assert {item["text"] for item in preview.json()["data"]} == set(instructions)
    messages = render()
    assert "Cedar Beacon" not in messages[0].content
    assert messages[-1].role == MessageRole.USER
    reference_json, separator, current = messages[-1].content.partition(
        "\n\nCurrent user message:\n"
    )
    assert separator
    records = json.loads(reference_json)["saved_memory"]
    assert [item["text"] for item in records] == ["Cedar Beacon release name"]
    assert records[0]["source"] == "user_provided"
    assert current == "What is Cedar Beacon?"
    assert sum(len(message.content.encode()) for message in messages) <= 10_000
    selected = messages[1:-1]
    assert len(selected) > 0 and len(selected) % 2 == 0
    assert all(
        message.role == (MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT)
        for index, message in enumerate(selected)
    )
    assert selected[-1].content.startswith("Assistant 9 ")
    client.put(f"{MEMORY}/conversations/{thread}", json={"recallEnabled": False}).raise_for_status()
    assert render()[0].content == "Stable system prompt."
    largest_message = "😀" * 2000
    largest = render(largest_message)
    assert largest[-1].content == largest_message
    assert sum(len(message.content.encode()) for message in largest) <= 10_000


@pytest.mark.parametrize(
    "oversized_text",
    [
        "Cedar Beacon: ".ljust(1600, "x"),
        "Cedar Beacon: " + "界" * 520,
        "Cedar Beacon: " + '"' * 780,
    ],
    ids=["ascii-with-metadata", "multibyte-utf8", "json-escapes"],
)
def test_local_home_recall_skips_oversized_serialized_records(local_api, oversized_text):
    import json

    from app.model_providers.ollama import OllamaProvider
    from app.personal_memory.home_context import local_home_messages

    client, app, _ = local_api
    older = saved(client, text="Cedar Beacon release name: ".ljust(580, "a"))
    saved(client, text="Cedar Beacon launch notes: ".ljust(1100, "c"))
    newer = saved(client, text="Cedar Beacon launch date: token=fixture-value " + "b" * 535)
    oversized = saved(client, text=oversized_text)
    client.put(f"{MEMORY}/controls", json={"recallEnabled": True}).raise_for_status()
    preview = client.post(
        f"{MEMORY}/recall-preview", json={"query": "Cedar Beacon"}
    ).raise_for_status()
    assert preview.json()["data"][0]["id"] == oversized["id"]

    provider = OllamaProvider(default_model="fixture:local", execution_mode="local_only")
    messages = local_home_messages(
        provider=provider,
        model=provider.default_model,
        system_prompt="Stable system prompt.",
        user_message="Cedar Beacon",
        history=[],
        conversation_id=None,
        memory=PersonalMemoryRepository(app.state.task_leases),
    )

    reference_json, separator, current = messages[-1].content.partition(
        "\n\nCurrent user message:\n"
    )
    assert separator
    assert current == "Cedar Beacon"
    assert len(reference_json.encode("utf-8")) <= 1600
    assert "fixture-value" not in reference_json
    assert "token=[REDACTED]" in reference_json
    assert [item["id"] for item in json.loads(reference_json)["saved_memory"]] == [
        newer["id"],
        older["id"],
    ]


@pytest.mark.parametrize(
    ("endpoint", "mode", "model"),
    [
        ("https://example.test", "local_only", "fixture:local"),
        ("http://127.0.0.1:11434", "disabled", "fixture:local"),
        ("http://127.0.0.1:11434", "free_only", "fixture-cloud"),
    ],
)
def test_local_home_context_refuses_other_routes_before_reading_memory(endpoint, mode, model):
    from unittest.mock import Mock

    from app.model_providers.ollama import OllamaProvider
    from app.personal_memory.home_context import local_home_messages

    provider = OllamaProvider(base_url=endpoint, default_model=model, execution_mode=mode)
    store = Mock(spec=PersonalMemoryRepository)
    with pytest.raises(ValueError, match="local Ollama"):
        local_home_messages(
            provider=provider,
            model=model,
            system_prompt="System prompt",
            user_message="Recall text.",
            history=[],
            conversation_id=None,
            memory=store,
        )
    store.select_recall.assert_not_called()
