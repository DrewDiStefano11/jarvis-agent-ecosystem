from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from app.db.models import TaskRow
from app.main import DATABASE_REVISION, create_app
from app.productivity.repository import ReminderRow
from tests.test_persistence import database_url

ORIGIN = "http://localhost:5173"
PATH = "/api/reminders"


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_ORIGIN", ORIGIN)
    monkeypatch.setenv("JARVIS_DATA_DIRECTORY", str(tmp_path))
    url = database_url(tmp_path / "inbox.db")
    app = create_app(database_url=url)
    clock = [datetime(2026, 3, 7, 15, tzinfo=UTC)]
    app.state.reminders.clock = lambda: clock[0]
    with TestClient(app, headers={"Origin": ORIGIN}) as client:
        yield client, app, clock, url


def reminder(**fields):
    return {
        "id": str(uuid4()),
        "title": "Review the plan",
        "localTime": "2026-03-07T09:00",
        "timeZone": "America/New_York",
        **fields,
    }


def saved(client, body, status=201):
    response = client.post(PATH, json=body)
    assert response.status_code == status, response.text
    return response.json()["data"]


def act(client, item, action, status=200):
    response = client.post(
        f"{PATH}/{item['id']}/actions",
        json={"version": item["version"], "action": action, "snoozeMinutes": 30},
    )
    assert response.status_code == status, response.text
    return response.json().get("data")


def test_local_privacy_validation_and_links(inbox):
    client, _, _, _ = inbox
    assert client.get(PATH, headers={"Origin": "https://example.com"}).status_code == 403
    assert client.get(PATH, headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    response = client.get(PATH)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["data"]["items"] == []
    for zone in ("Mars/Nowhere", "Factory", "localtime", "posixrules", "right/UTC"):
        assert client.post(PATH, json=reminder(timeZone=zone)).status_code == 422
    assert client.post(PATH, json=reminder(localTime="2026-03-07T09:00Z")).status_code == 422
    assert client.post(PATH, json=reminder(taskId="unknown")).status_code == 404
    assert client.post(PATH, json=reminder(projectId="unknown")).status_code == 404
    created = client.post(
        "/api/tasks",
        json={
            "title": "Fixture task",
            "description": "Fixture description",
            "projectId": "p" * 120,
        },
    )
    assert created.status_code == 201, created.text
    task = created.json()["data"]
    assert client.post(PATH, json=reminder(taskId=task["id"], projectId="wrong")).status_code == 422
    linked = saved(client, reminder(kind="follow_up", taskId=task["id"]))
    assert (linked["taskId"], linked["projectId"]) == (task["id"], task["projectId"])


def test_legacy_zone_can_be_read_and_corrected(inbox):
    client, app, _, _ = inbox
    body = reminder()
    original = saved(client, body)
    with app.state.repository.session_factory.begin() as session:
        row = session.get(ReminderRow, body["id"])
        assert row is not None
        row.details = {**row.details, "timeZone": "Factory"}
    listing = client.get(PATH)
    assert listing.status_code == 200
    legacy = listing.json()["data"]["items"][0]
    assert legacy["timeZone"] == "Factory"
    assert legacy["dueAt"] == original["dueAt"]
    body.pop("id")
    response = client.put(
        f"{PATH}/{legacy['id']}", json={**body, "version": legacy["version"], "timeZone": "UTC"}
    )
    assert response.status_code == 200
    assert response.json()["data"]["timeZone"] == "UTC"


def test_create_edit_snooze_and_restart(inbox):
    client, _, clock, url = inbox
    body = reminder(kind="deadline")
    original = saved(client, body)
    assert saved(client, body) == original
    snoozed = act(client, original, "snooze")
    assert datetime.fromisoformat(snoozed["snoozedUntil"]) == datetime(
        2026, 3, 7, 15, 30, tzinfo=UTC
    )
    act(client, original, "dismiss", status=409)
    restarted = create_app(database_url=url)
    restarted.state.reminders.clock = lambda: clock[0]
    with TestClient(restarted, headers={"Origin": ORIGIN}) as second:
        assert second.get(PATH).json()["data"]["items"] == [snoozed]
        assert second.get(PATH).json()["data"]["items"] == [snoozed]
        payload = {key: value for key, value in body.items() if key != "id"}
        payload.update(
            title="Rescheduled", localTime="2026-03-09T12:00", version=snoozed["version"]
        )
        response = second.put(f"{PATH}/{original['id']}", json=payload)
        assert response.status_code == 200, response.text
        rescheduled = response.json()["data"]
        assert rescheduled["snoozedUntil"] is None
        assert datetime.fromisoformat(rescheduled["dueAt"]) == datetime(2026, 3, 9, 16, tzinfo=UTC)
        assert act(second, rescheduled, "complete")["state"] == "completed"
        assert act(second, saved(second, reminder()), "dismiss")["state"] == "dismissed"


def test_recurrence_dst_gap_fold_and_missed_occurrences(inbox):
    client, _, clock, _ = inbox
    item = saved(client, reminder(recurrence="daily", localTime="2026-03-07T02:30"))
    clock[0] = datetime(2026, 3, 7, 17, tzinfo=UTC)
    gap = act(client, item, "complete")
    assert datetime.fromisoformat(gap["dueAt"]) == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    clock[0] = datetime(2026, 3, 10, 17, tzinfo=UTC)
    next_item = act(client, gap, "dismiss")
    assert datetime.fromisoformat(next_item["dueAt"]) == datetime(2026, 3, 11, 6, 30, tzinfo=UTC)
    act(client, gap, "complete", status=409)
    paused = act(client, next_item, "pause")
    assert paused["state"] == "paused"
    assert act(client, paused, "resume")["dueAt"] == next_item["dueAt"]
    weekly = saved(client, reminder(recurrence="weekly", localTime="2026-11-01T01:30"))
    assert datetime.fromisoformat(weekly["dueAt"]) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    week_later = act(client, weekly, "complete")
    assert datetime.fromisoformat(week_later["dueAt"]) == datetime(2026, 11, 8, 6, 30, tzinfo=UTC)
    assert act(client, week_later, "cancel")["state"] == "cancelled"


def test_migration_preserves_populated_workspace(inbox):
    client, app, _, url = inbox
    sessions = app.state.repository.session_factory
    engine = sessions.kw["bind"]
    accepted_work = "20261229_home_accepted_work"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    assert ScriptDirectory.from_config(config).get_heads() == [DATABASE_REVISION]

    command.downgrade(config, accepted_work)
    assert not inspect(engine).has_table("personal_reminders")
    with sessions.begin() as session:
        task_ids = session.scalars(select(TaskRow.id).order_by(TaskRow.id)).all()
        session.execute(
            text(
                "INSERT INTO workspace_conversations (id, title, created_at) "
                "VALUES ('migration-chat', 'Existing conversation', '2026-01-01')"
            )
        )
        session.execute(
            text(
                "INSERT INTO personal_memories "
                "(id, text, normalized_text, category, source, status, conversation_id, "
                "revision, created_at, updated_at) "
                "VALUES ('migration-memory', 'Saved note', 'saved note', 'fact', 'manual', "
                "'active', 'migration-chat', 1, '2026-01-01', '2026-01-01')"
            )
        )
        session.execute(
            text("INSERT INTO document_blobs (digest, content) VALUES (:digest, :content)"),
            {"digest": "a" * 64, "content": b"Preserved document"},
        )
        session.execute(
            text(
                'INSERT INTO home_accepted_work_selections (conversation_id, actor_id, "references") '
                "VALUES ('migration-chat', 'fixture-reviewer', '[]')"
            )
        )

    def verify_workspace(revision):
        with sessions() as session:
            assert session.scalars(select(TaskRow.id).order_by(TaskRow.id)).all() == task_ids
            for statement, value in (
                ("SELECT version_num FROM alembic_version", revision),
                ("SELECT text FROM personal_memories WHERE id = 'migration-memory'", "Saved note"),
                (
                    "SELECT content FROM document_blobs WHERE digest = :digest",
                    b"Preserved document",
                ),
                ("SELECT actor_id FROM home_accepted_work_selections", "fixture-reviewer"),
                ("PRAGMA integrity_check", "ok"),
            ):
                assert session.scalar(text(statement), {"digest": "a" * 64}) == value
            assert session.execute(text("PRAGMA foreign_key_check")).all() == []

    command.upgrade(config, "head")
    verify_workspace(DATABASE_REVISION)
    record = saved(client, reminder())
    with pytest.raises(RuntimeError, match="Clear saved reminders"):
        command.downgrade(config, accepted_work)
    verify_workspace(DATABASE_REVISION)
    assert client.get(PATH).json()["data"]["items"] == [record]

    with sessions.begin() as session:
        session.delete(session.get(ReminderRow, record["id"]))
    command.downgrade(config, accepted_work)
    assert not inspect(engine).has_table("personal_reminders")
    verify_workspace(accepted_work)
    command.upgrade(config, "head")
    assert inspect(engine).has_table("personal_reminders")
    verify_workspace(DATABASE_REVISION)
