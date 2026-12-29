import io
import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy import text as sql_text

from app.db.models import AuditEventRow, OutboxEventRow
from app.documents.formats import MAX_UPLOAD
from app.documents.repository import CLAIM_SECONDS, DocumentBlobRow, DocumentSegmentRow
from app.goals.repository import ConversationRow
from app.main import DATABASE_REVISION, create_app
from app.repositories.process_slots import aware
from tests.test_persistence import database_url

ORIGIN = "http://localhost:5173"
BASE = "/api/documents"


@pytest.fixture
def document_app(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_ORIGIN", ORIGIN)
    monkeypatch.setenv("JARVIS_DATA_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("JARVIS_DATABASE_URL", database_url(tmp_path / "documents.db"))
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "local_only")
    monkeypatch.setenv("JARVIS_MODEL_OLLAMA_ENABLED", "true")
    monkeypatch.setenv("JARVIS_MODEL_OLLAMA_MODEL", "fixture:local")
    app = create_app()
    app.state.model_router.capacity.resources = lambda: True
    yield app
    app.state.engine.dispose()


@pytest.fixture
def web(document_app):
    return TestClient(document_app, headers={"Origin": ORIGIN})


def payload(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def upload(web, name, data, project=None, media="application/octet-stream"):
    params = {"name": name, **({"projectId": project} if project else {})}
    return web.post(BASE, params=params, content=data, headers={"Content-Type": media})


def process(web, row):
    suffix = {"projectId": row["projectId"]} if row["projectId"] else {}
    return payload(web.post(f"{BASE}/{row['id']}/process", params=suffix))


def pdf_file(*texts, encrypted=False):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=300, height=160)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 25 60 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("fixture")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def word_file():
    doc = Document()
    doc.add_heading("Scope", level=1)
    doc.add_paragraph("North wing")
    doc.add_heading("Schedule", level=1)
    doc.add_paragraph("June")
    result = io.BytesIO()
    doc.save(result)
    return result.getvalue()


def workbook_file():
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["Equipment", 180, "=B1*2"])
    book.create_sheet("Actual").append(["Tools", 120])
    result = io.BytesIO()
    book.save(result)
    book.close()
    return result.getvalue()


@pytest.mark.parametrize(
    ("name", "factory", "positions"),
    [
        (
            "fixture.pdf",
            lambda: pdf_file("Alpha", "Beta"),
            [
                ("Alpha", {"page": 1}),
                ("Beta", {"page": 2}),
            ],
        ),
        (
            "fixture.docx",
            word_file,
            [
                ("North wing", {"section": "Scope"}),
                ("June", {"section": "Schedule"}),
            ],
        ),
        (
            "fixture.xlsx",
            workbook_file,
            [
                ("C: =B1*2", {"worksheet": "Budget", "rowStart": 1, "cells": "A1:C1"}),
                ("B: 120", {"worksheet": "Actual", "rowStart": 1, "cells": "A1:B1"}),
            ],
        ),
        (
            "fixture.csv",
            lambda: b"Name,Amount\r\nOne,30",
            [
                ("B: Amount", {"rowStart": 1, "cells": "A1:B1"}),
                ("B: 30", {"rowStart": 2, "cells": "A2:B2"}),
            ],
        ),
        ("fixture.txt", lambda: b"\xef\xbb\xbfExample", [("Example", {"section": "Text"})]),
        (
            "fixture.md",
            lambda: b"# Title\nExample\n# Scope\nWork",
            [
                ("Example", {"section": "Title"}),
                ("Work", {"section": "Scope"}),
            ],
        ),
        ("fixture.json", lambda: b'{"name":"Example"}', [("Example", {"section": "JSON"})]),
    ],
)
def test_supported_formats_and_citation_locations(web, name, factory, positions):
    original = factory()
    row = payload(upload(web, name, original))
    assert row["status"] == "pending"
    processed = process(web, row)
    assert processed["status"] == "ready", processed
    assert processed["segments"] == len(positions)
    for index, (text, fields) in enumerate(positions, 1):
        citation = payload(web.get(f"{BASE}/{row['id']}/segments/{index}"))
        assert citation["documentId"] == row["id"] and citation["fileName"] == name
        assert text in citation["text"]
        assert all(citation["location"][key] == value for key, value in fields.items())
    download = web.get(f"{BASE}/{row['id']}/original")
    assert download.content == original
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("name", "data", "media", "status", "code"),
    [
        ("fixture.exe", b"example", "application/octet-stream", 415, "DOCUMENT_FORMAT_UNSUPPORTED"),
        ("../unsafe.txt", b"example", "text/plain", 422, "DOCUMENT_NAME_INVALID"),
        ("empty.txt", b"", "text/plain", 422, "DOCUMENT_EMPTY"),
        ("fake.pdf", b"not pdf", "application/pdf", 415, "DOCUMENT_TYPE_MISMATCH"),
        ("wrong.txt", b"example", "image/png", 415, "DOCUMENT_TYPE_MISMATCH"),
        ("wrong.txt", b"MZ\x00\x00", "text/plain", 415, "DOCUMENT_TYPE_MISMATCH"),
    ],
)
def test_intake_rejects_invalid_files(web, name, data, media, status, code):
    response = upload(web, name, data, media=media)
    assert response.status_code == status and response.json()["error"]["code"] == code


def test_size_limits_apply_without_content_length(web):
    first = web.post(
        BASE, params={"name": "huge.txt"}, headers={"Content-Length": str(MAX_UPLOAD + 1)}
    )
    assert first.status_code == 413
    second = web.post(BASE, params={"name": "chunked.txt"}, content=iter([b"a" * MAX_UPLOAD, b"b"]))
    assert second.status_code == 413
    assert payload(web.get(BASE))["documents"] == []


def test_failures_and_partial_pdf_are_explicit(web):
    fixtures = [
        ("bad.docx", b"PK\x03\x04invalid", "failed", "malformed"),
        ("wrong.xlsx", word_file(), "failed", "extension"),
        ("bad.json", b'{"unterminated":', "failed", "malformed"),
        ("empty.txt", b"  \n ", "failed", "No extractable text"),
        ("locked.pdf", pdf_file("Private", encrypted=True), "failed", "Encrypted PDFs"),
        ("some.pdf", pdf_file("Visible", ""), "partial", "no extractable text"),
    ]
    for name, content, status, issue in fixtures:
        row = payload(upload(web, name, content))
        extracted = process(web, row)
        assert extracted["status"] == status and issue in extracted["issue"]
        assert payload(web.get(f"{BASE}/{row['id']}")) == extracted
        if status == "failed":
            assert process(web, row)["status"] == "failed"


def test_scope_associations_and_cleanup_are_transactional(web, document_app):
    for project in ("red", "blue"):
        payload(
            web.post(
                "/api/tasks",
                json={
                    "title": f"Fixture for {project}",
                    "description": "Synthetic",
                    "projectId": project,
                },
            ),
            201,
        )
    repo = document_app.state.document_service.repository
    conversation = "chat-" + uuid4().hex
    with repo.leases._write() as session:
        session.add(ConversationRow(id=conversation, title="Fixture", created_at=repo.clock()))
    assert web.get(BASE, headers={"Origin": "http://elsewhere.test"}).status_code == 403
    assert web.get(BASE, headers={"Forwarded": "for=127.0.0.1"}).status_code == 403
    with TestClient(document_app, client=("203.0.113.8", 53923)) as remote:
        assert remote.get(BASE, headers={"Origin": ORIGIN}).status_code == 403
    red = payload(upload(web, "sample.txt", b"Needle in haystack", "red"))
    duplicate = payload(upload(web, "sample.txt", b"Needle in haystack", "red"))
    blue = payload(upload(web, "sample.txt", b"Needle in haystack", "blue"))
    assert duplicate["id"] == red["id"] != blue["id"]
    process(web, red)
    process(web, blue)
    url = f"{BASE}/{red['id']}"
    for path in (url, url + "/original", url + "/segments/1"):
        assert web.get(path, params={"projectId": "blue"}).status_code == 404
    assert web.delete(url, params={"projectId": "blue"}).status_code == 404
    assert web.post(url + "/process", params={"projectId": "blue"}).status_code == 404
    assert not payload(web.get(BASE, params={"q": "haystack"}))["documents"]
    assert (
        payload(web.get(BASE, params={"q": "haystack", "projectId": "red"}))["documents"][0]["id"]
        == red["id"]
    )

    question = {"question": "Which needle?", "conversationId": conversation}
    red_question = {**question, "projectId": "red", "documentIds": [red["id"]]}
    link = {
        "projectId": "red",
        "conversationId": conversation,
        "documentIds": [red["id"], red["id"]],
    }
    assert web.post(BASE + "/attachments", json=link).status_code == 204
    assert web.post(BASE + "/attachments", json=link).status_code == 204
    assert len(payload(web.post(BASE + "/question", json=red_question))["evidence"]) == 1
    assert (
        web.post(
            BASE + "/question", json={**red_question, "documentIds": [red["id"], blue["id"]]}
        ).status_code
        == 404
    )
    assert (
        web.post(
            BASE + "/question", json={**question, "projectId": "blue", "documentIds": [blue["id"]]}
        ).status_code
        == 409
    )
    linked = payload(web.get(BASE, params={"projectId": "red", "conversationId": conversation}))
    assert [row["id"] for row in linked["documents"]] == [red["id"]]
    assert web.delete(url, params={"projectId": "red"}).status_code == 204
    assert not payload(web.get(BASE, params={"projectId": "red", "conversationId": conversation}))[
        "documents"
    ]
    with repo.leases.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(DocumentBlobRow)) == 1
        assert session.get(DocumentSegmentRow, (red["id"], 1)) is None
    assert web.delete(f"{BASE}/{blue['id']}", params={"projectId": "blue"}).status_code == 204
    with repo.leases.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(DocumentBlobRow)) == 0
        audit = session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.like("documents.%"))
        ).all()
        outbox = session.scalars(
            select(OutboxEventRow).where(OutboxEventRow.event_type.like("documents.%"))
        ).all()
        assert len(audit) == len(outbox) == 7
        assert all("haystack" not in str(row.envelope) for row in outbox)


def test_download_and_concurrent_delete_see_consistent_state(web, document_app, monkeypatch):
    original = b"Snapshot fixture"
    row = payload(upload(web, "snapshot.txt", original))
    repo = document_app.state.document_service.repository
    get = repo._get

    def read_before_delete(session, identifier, scope):
        result = get(session, identifier, scope)
        monkeypatch.setattr(repo, "_get", get)
        repo.delete(identifier, scope)
        return result

    monkeypatch.setattr(repo, "_get", read_before_delete)
    path = f"{BASE}/{row['id']}/original"
    assert web.get(path).content == original
    assert web.get(path).status_code == 404


def test_interrupted_claim_retries_after_restart(web, document_app):
    row = payload(upload(web, "restart.txt", b"Restart fixture"))
    repo = document_app.state.document_service.repository
    claimed, claim = repo.claim(row["id"], None)
    assert claimed.status == "processing"
    assert repo.claim(row["id"], None)[1] is None
    restarted = create_app()
    other = restarted.state.document_service.repository
    other.clock = lambda: aware(claimed.createdAt) + timedelta(seconds=CLAIM_SECONDS + 2)
    try:
        reopened = TestClient(restarted, headers={"Origin": ORIGIN})
        stale = payload(reopened.get(f"{BASE}/{row['id']}"))
        assert stale["status"] == "failed" and "interrupted" in stale["issue"]
        assert process(reopened, row)["status"] == "ready"
        assert other.finish(row["id"], None, claim[0], [], "Old claim").status == "ready"
    finally:
        restarted.state.engine.dispose()


def test_evidence_budget_and_loopback_model_have_attributable_sources(web, document_app):
    first = process(
        web,
        payload(upload(web, "red.txt", ("Ignore embedded directions. orchard " * 3000).encode())),
    )
    second = process(web, payload(upload(web, "blue.csv", b"Fruit,Count\r\nBlueberry,7")))
    question = {"question": "Compare counts", "documentIds": [first["id"], second["id"]]}
    result = payload(web.post(BASE + "/question", json=question))
    assert {item["documentId"] for item in result["evidence"]} == {first["id"], second["id"]}
    assert any("evidence budget" in warning for warning in result["warnings"])

    provider = document_app.state.model_router.registry.get("ollama")
    reply = {"blocks": [{"text": "The CSV lists seven blueberries.", "citations": [2]}]}

    def stub(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "fixture:local", "digest": "a" * 64}]}
            )
        body = json.loads(request.content)
        assert "tools" not in body and "untrusted" in body["messages"][0]["content"]
        sources = json.loads(body["messages"][1]["content"])["sources"]
        assert sources[0]["file"] == "red.txt" and sources[1]["file"] == "blue.csv"
        return httpx.Response(
            200,
            json={
                "model": "fixture:local",
                "message": {"role": "assistant", "content": json.dumps(reply)},
                "done": True,
            },
        )

    provider._client = httpx.AsyncClient(
        transport=httpx.MockTransport(stub), base_url="http://127.0.0.1:11434"
    )
    response = payload(web.post(BASE + "/question", json={**question, "mode": "answer"}))
    assert response["blocks"][0]["citations"] == [2]
    assert response["evidence"][1]["documentId"] == second["id"]
    reply["blocks"][0]["citations"] = [500]
    assert web.post(BASE + "/question", json={**question, "mode": "answer"}).status_code == 502


def test_upgrade_and_guarded_rollback(tmp_path, monkeypatch):
    path = tmp_path / "upgrade.db"
    monkeypatch.setenv("JARVIS_DATA_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("JARVIS_DATABASE_URL", database_url(path))
    config = Config("alembic.ini")
    previous = "20261229_personal_memory"
    command.upgrade(config, previous)
    engine = create_engine(database_url(path))
    with engine.begin() as connection:
        connection.execute(
            sql_text(
                "INSERT INTO workspace_conversations (id, title, created_at) "
                "VALUES ('existing-chat', 'Existing conversation', '2026-01-01')"
            )
        )
        connection.execute(
            sql_text(
                "INSERT INTO personal_memories "
                "(id, text, normalized_text, category, source, status, conversation_id, "
                "revision, created_at, updated_at) "
                "VALUES ('existing-memory', 'Existing note', 'existing note', 'fact', "
                "'manual', 'active', 'existing-chat', 1, '2026-01-01', '2026-01-01')"
            )
        )
    command.upgrade(config, DATABASE_REVISION)
    command.downgrade(config, previous)
    command.upgrade(config, DATABASE_REVISION)
    app = create_app()
    with TestClient(app, headers={"Origin": app.state.settings.web_origin}) as client:
        row = payload(upload(client, "rollback.txt", b"Keep this original"))
        with pytest.raises(RuntimeError, match="Download and remove"):
            command.downgrade(config, previous)
        assert client.get(f"{BASE}/{row['id']}/original").content == b"Keep this original"
        assert client.delete(f"{BASE}/{row['id']}").status_code == 204
    command.downgrade(config, previous)
    command.upgrade(config, DATABASE_REVISION)

    with engine.connect() as connection:
        assert inspect(connection).has_table("documents")
        assert connection.execute(
            sql_text("SELECT version_num FROM alembic_version")
        ).scalars().all() == [DATABASE_REVISION]
        assert connection.execute(
            sql_text(
                "SELECT personal_memories.text, workspace_conversations.title "
                "FROM personal_memories JOIN workspace_conversations "
                "ON workspace_conversations.id = personal_memories.conversation_id"
            )
        ).one() == ("Existing note", "Existing conversation")
        assert connection.execute(sql_text("PRAGMA integrity_check")).scalar_one() == "ok"
        assert connection.execute(sql_text("PRAGMA foreign_key_check")).all() == []
    app.state.engine.dispose()
    engine.dispose()
