"""Run the synthetic memory comparison without using an installed JARVIS database."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import update

from app.conversation.repository import ConversationTurnRow
from app.core.errors import DomainError
from app.db.session import create_database_engine, create_session_factory
from app.goals.repository import ConversationRow
from app.model_evaluation.memory_cases import WORLDS
from app.model_evaluation.memory_vectors import (
    CaptureInputs,
    HindsightFusion,
    Mem0Dense,
    SQLiteVec,
    VectorReplay,
    embed_inputs,
)
from app.models.personal_memory import (
    ConversationMemoryControls,
    ConversationSearchQuery,
    MemoryControls,
    MemoryCorrection,
    MemoryDraft,
    MemoryMutation,
    MemoryQuery,
)
from app.personal_memory.home_context import _RECALL_COMMON, _RECALL_WORD
from app.personal_memory.mem0_recall import Mem0Recall
from app.personal_memory.repository import PersonalMemoryRepository, normalized
from app.personal_memory.semantic import MIN_SIMILARITY
from app.personal_memory.tables import MemoryRow
from app.repositories.sqlalchemy import SqlAlchemyRepository
from app.repositories.task_leases import TaskLeaseRepository

API = Path(__file__).resolve().parents[2]
REPLAY_ENDPOINT = "http://127.0.0.1"


@dataclass(frozen=True)
class RecallCase:
    project: str
    name: str
    thread: str
    query: str
    expected: tuple[str, ...]


@dataclass
class CaptureProjection:
    capture: CaptureInputs

    def rank(self, endpoint, query, candidates):
        self.capture.texts.update(dict.fromkeys((query, *candidates)))
        return None


@dataclass
class ReplayVectors:
    model: str
    available: dict

    def vectors(self, endpoint, texts, *, budget_seconds):
        return [self.available[text] for text in texts]


class TimedMem0(Mem0Recall):
    def __init__(self, embeddings):
        super().__init__(embeddings)
        self.timings = []
        self.fallbacks = 0

    def rank(self, endpoint, query, candidates):
        started = perf_counter()
        positions = super().rank(endpoint, query, candidates)
        self.timings.append((perf_counter() - started) * 1000)
        self.fallbacks += positions is None
        return positions


def migrated_database(directory):
    url = f"sqlite:///{(directory / 'synthetic.db').as_posix()}"
    config = Config()
    config.set_main_option("script_location", (API / "migrations").as_posix())
    with patch.dict(os.environ, {"JARVIS_DATABASE_URL": url}):
        command.upgrade(config, "head")
    return url


def open_repository(url):
    engine = create_database_engine(url)
    sessions = create_session_factory(engine)
    return engine, PersonalMemoryRepository(
        TaskLeaseRepository(
            SqlAlchemyRepository(sessions),
            sessions,
            default_lease_seconds=30,
        )
    )


def source_turn(store, project, message, *, older_than_display=False):
    identifier = f"chat-{uuid4().hex}"
    turn_id = str(uuid4())
    timestamp = datetime(2025, 9, 1, tzinfo=UTC)
    with store.leases._write() as session:
        session.add(ConversationRow(id=identifier, title=project, created_at=timestamp))
        session.flush()
        messages = [(turn_id, message)]
        if older_than_display:
            messages.extend((str(uuid4()), f"Routine check-in {index}.") for index in range(42))
        for index, (turn, text) in enumerate(messages):
            observed = timestamp + timedelta(minutes=index)
            session.add(
                ConversationTurnRow(
                    id=turn,
                    conversation_id=identifier,
                    text=text,
                    reply="Acknowledged.",
                    model="synthetic:fixture",
                    started_at=observed,
                    observed_at=observed,
                    state="completed",
                )
            )
    store.set_controls(
        ConversationMemoryControls(projectId=project, recallEnabled=True), identifier
    )
    return identifier, turn_id


def rejected(code: str, operation: Callable[[], object]) -> bool:
    try:
        operation()
    except DomainError as exc:
        return exc.code == code
    return False


def select(store, case, *, substring=False, accept=lambda _: True):
    terms = " ".join(
        word
        for word in _RECALL_WORD.findall(normalized(case.query))
        if word not in _RECALL_COMMON or (substring and word == "a")
    )
    return store.select_recall(
        terms,
        conversation_id=case.thread,
        accept=accept,
        exclude_category="instruction",
        semantic_endpoint=None if substring else REPLAY_ENDPOINT,
        semantic_query=case.query,
    )


def prepare_world(store, world):
    project = world.project
    source, turn = source_turn(store, project, world.decision, older_than_display=True)
    current, _ = source_turn(store, project, "Continue the project planning conversation.")
    answers = {}

    def save(name, text, *, scope=project, **fields):
        item = store.create(
            MemoryDraft(
                text=text,
                category=fields.pop("category", "fact"),
                projectId=scope,
                **fields,
            )
        )
        answers[name] = item
        return item

    save("code", f"The {project} access code is {world.code}.")
    save("preference", world.preference, category="preference")
    save("location", world.location)
    decision = save("decision", world.decision, conversationId=source, turnId=turn)
    old_date = save(
        "historical_date", f"The milestone date was {world.old_date}.", topic="Milestone"
    )
    corrected = store.correct(
        old_date.id,
        MemoryCorrection(
            revision=old_date.revision,
            text=f"The milestone date is {world.new_date}.",
        ),
    )
    answers["current_date"] = corrected
    transient = save("expired", "The temporary testing window ended at 09:00 UTC.")
    with store.leases._write() as session:
        session.execute(
            update(MemoryRow)
            .where(MemoryRow.id == str(transient.id))
            .values(
                expires_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
        )
    topic = f"{project} check-in format"
    save("global_format", f"{topic} uses a phone call.", scope=None, topic=topic)
    save("local_format", f"{topic} uses a progress memo.", topic=topic)
    save("procedure", world.procedure)
    save("ownership", f"The approval roster lists {world.contact} as project signatory.")
    save("contact", f"{world.contact} can be reached on the approval hotline extension 204.")
    save("noise", "The stationery invoice includes blue folders and photo paper.")
    instruction = save("instruction", "Internal locator waypoint is 817.", category="instruction")

    large = f"{project} extended"
    large_thread, _ = source_turn(store, large, "Open the extended project collection.")
    save("large", f"The instrument identifier is {world.code}.", scope=large)
    save("older", "Photographs are tagged using ultraviolet barcodes.", scope=large)
    for index in range(64):
        save("distractor", f"Routine spool inspection number {index:02d} passed.", scope=large)
    cases = [
        ("fact", current, f"What is the {project} access code?", ("code",)),
        ("cross_conversation", current, world.decision, ("decision",)),
        ("preference", current, world.preference_query, ("preference",)),
        ("related_fact", current, world.location_query, ("location",)),
        ("irrelevant", current, "How deep are Saturn's rings?", ()),
        ("changing_fact", current, "What is the milestone date?", ("current_date",)),
        ("temporal_expiry", current, "When did the temporary testing window end?", ()),
        ("project_scope", current, topic, ("local_format",)),
        ("historical_decision", current, " ".join(world.decision.split()[-4:]), ("decision",)),
        ("procedure", current, " ".join(world.procedure.split()[:6]), ("procedure",)),
        (
            "multi_step_sources",
            current,
            "Who is on the approval roster and hotline?",
            ("ownership", "contact"),
        ),
        ("large_exact", large_thread, "What is the instrument identifier?", ("large",)),
        (
            "large_paraphrase",
            large_thread,
            "How are pictures labeled with invisible light?",
            ("older",),
        ),
    ]
    cases = [
        RecallCase(project, name, thread, query, tuple(str(answers[key].id) for key in keys))
        for name, thread, query, keys in cases
    ]

    matches = store.search_conversations(
        ConversationSearchQuery(
            query=world.decision[:160],
            projectId=project,
        )
    )
    suggestion = save(
        "suggestion",
        "Unconfirmed: the scrim was obtained from a neighboring venue.",
        source="inferred",
        conversationId=source,
        turnId=turn,
    )
    uncertainty = RecallCase(project, "uncertainty", current, "scrim", ())
    hidden = suggestion.status == "suggested" and not select(store, uncertainty)
    approved = store.approve(suggestion.id, MemoryMutation(revision=suggestion.revision))
    reviewed = select(store, uncertainty)
    deleted = save("deletion", "The retirement clearance marker is verdigris.")
    store.delete(deleted.id, deleted.revision)
    with store.leases.session_factory() as session:
        tombstone = session.get(MemoryRow, str(deleted.id))
        erased = tombstone.status == "deleted" and not tombstone.text and not tombstone.turn_id
    store.set_controls(ConversationMemoryControls(projectId=project, recallEnabled=False), current)
    opted_out = not select(store, cases[0])
    store.set_controls(ConversationMemoryControls(projectId=project, recallEnabled=True), current)
    guarded = select(store, RecallCase(project, "instruction", current, "locator waypoint", ()))

    controls = {
        "contradiction": rejected(
            "MEMORY_CONTRADICTION",
            lambda: save(
                "contradiction",
                "The milestone date is unknown.",
                topic="Milestone",
            ),
        ),
        "duplicate": rejected(
            "MEMORY_DUPLICATE",
            lambda: save(
                "duplicate",
                "  " + world.preference.upper() + "  ",
                category="preference",
            ),
        ),
        "correction": corrected.supersedesId == old_date.id
        and store.get(old_date.id).status == "superseded"
        and rejected(
            "MEMORY_CHANGED",
            lambda: store.correct(
                old_date.id,
                MemoryCorrection(revision=old_date.revision, text="Stale revision"),
            ),
        ),
        "provenance": bool(matches)
        and str(matches[0].turnId) == turn
        and str(decision.turnId) == turn
        and decision.conversationId == source,
        "uncertainty": hidden
        and len(reviewed) == 1
        and reviewed[0].id == approved.id
        and reviewed[0].source == "inferred",
        "deletion": erased
        and rejected("MEMORY_NOT_FOUND", lambda: store.get(deleted.id))
        and not store.search(MemoryQuery(query="verdigris", projectId=project)),
        "opt_out_and_instruction_boundary": opted_out
        and instruction.id not in {item.id for item in guarded},
    }
    return cases, controls, decision


def fused_selection(store, case, fusion):
    replay = store.embeddings
    store.embeddings = None
    try:
        lexical = select(store, case)
    finally:
        store.embeddings = replay
    replay.last_scores = {}
    eligible = []

    def collect(item):
        eligible.append(item)
        return False

    select(store, case, accept=collect)
    return fusion(lexical, eligible, replay.last_scores)


def measure(store, cases, *, substring=False, fusion=None):
    rows = []
    for case in cases:
        selected = (
            fused_selection(store, case, fusion)
            if fusion
            else [str(item.id) for item in select(store, case, substring=substring)]
        )
        expected = set(case.expected)
        best_three = set(selected[:3])
        found = len(expected & best_three)
        rows.append(
            {
                "project": case.project,
                "scenario": case.name,
                "expected": len(expected),
                "first_correct": bool(selected and selected[0] in expected),
                "found_at_3": found,
                "precision_at_3": found / len(best_three) if best_three else 0,
                "returned": len(selected),
                "abstained": not selected,
                "pass": found == len(expected) if expected else not selected,
            }
        )
    return rows


def summary(rows):
    positives = [row for row in rows if row["expected"]]
    negatives = [row for row in rows if not row["expected"]]
    return {
        "passes": sum(row["pass"] for row in rows),
        "scenarios": len(rows),
        "positive_cases": len(positives),
        "first_correct": sum(row["first_correct"] for row in positives),
        "expected_records": sum(row["expected"] for row in positives),
        "found_at_3": sum(row["found_at_3"] for row in positives),
        "mean_precision_at_3": round(
            sum(row["precision_at_3"] for row in positives) / len(positives),
            4,
        ),
        "negative_cases": len(negatives),
        "correct_abstentions": sum(row["abstained"] for row in negatives),
    }


def extended_probe(store, cases, capture):
    probes = []
    for case in cases:
        if case.name != "large_paraphrase":
            continue
        with store.leases.session_factory() as session:
            filters = MemoryQuery(projectId=f"{case.project} extended").model_copy(
                update={"limit": 100},
            )
            rows = store._query(session, filters, exclude_category="instruction")
            candidates = [(row.id, row.text) for row in rows]
        capture.scores(REPLAY_ENDPOINT, case.query, [text for _, text in candidates])
        probes.append((case, candidates))
    return probes


def measure_expanded_scope(probes, replay):
    results = []
    for case, candidates in probes:
        scores = replay.scores(REPLAY_ENDPOINT, case.query, [text for _, text in candidates])
        ranked = sorted(zip(scores, candidates, strict=True), key=lambda item: -item[0])
        top = [identifier for score, (identifier, _) in ranked if score >= MIN_SIMILARITY][:3]
        results.append(
            {
                "project": case.project,
                "eligible": len(candidates),
                "target_found_at_3": any(identifier in case.expected for identifier in top),
            }
        )
    return results


def evaluate(endpoint=None, model=None, digest=None, adapters=()):
    with TemporaryDirectory(prefix="jarvis-competitive-memory-") as temp:
        url = migrated_database(Path(temp))
        engine, store = open_repository(url)
        try:
            store.set_controls(MemoryControls(recallEnabled=True))
            prepared = [prepare_world(store, world) for world in WORLDS]
        finally:
            engine.dispose()
        engine, store = open_repository(url)
        try:
            cases = [case for scenario, _, _ in prepared for case in scenario]
            controls = {
                world.project: checks | {"restart": store.get(decision.id) == decision}
                for world, (_, checks, decision) in zip(WORLDS, prepared, strict=True)
            }
            original = measure(store, cases, substring=True)
            capture = CaptureInputs()
            store.embeddings = capture
            lexical = measure(store, cases)
            with engine.connect() as connection:
                integrity = connection.exec_driver_sql("PRAGMA integrity_check").scalars().all()
                foreign_key_errors = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
            result = {
                "scenario_count": len(cases) + sum(map(len, controls.values())),
                "lifecycle": controls,
                "sqlite_integrity": integrity == ["ok"] and not foreign_key_errors,
                "rankers": {
                    "substring_reference": summary(original) | {"rows": original},
                    "native_keyword": summary(lexical) | {"rows": lexical},
                },
            }
            if endpoint:
                if "mem0-integrated" in adapters:
                    store.framework = CaptureProjection(capture)
                    measure(store, cases)
                    store.framework = None
                probes = extended_probe(store, cases, capture)
                vectors, elapsed = embed_inputs(capture.texts, endpoint, model, digest)
                result["embeddings"] = {
                    "model": model,
                    "digest": digest,
                    "unique_inputs": len(vectors),
                    "dimensions": len(next(iter(vectors.values()))),
                    "batch_seconds": round(elapsed, 3),
                }
                with closing(sqlite3.connect(":memory:")) as connection:
                    rankers = {"native_hybrid": VectorReplay(vectors)}
                    if "sqlite-vec" in adapters:
                        rankers["sqlite-vec"] = VectorReplay(
                            vectors, SQLiteVec(connection, vectors)
                        )
                    if "mem0" in adapters:
                        rankers["mem0"] = VectorReplay(vectors, Mem0Dense(vectors))
                    for name, replay in rankers.items():
                        store.embeddings = replay
                        rows = measure(store, cases)
                        result["rankers"][name] = summary(rows) | {
                            "rows": rows,
                            "median_scoring_ms": round(median(replay.timings), 4),
                        }
                    if "hindsight-rrf" in adapters:
                        store.embeddings = VectorReplay(vectors)
                        fusion = HindsightFusion()
                        rows = measure(store, cases, fusion=fusion)
                        result["rankers"]["hindsight-rrf"] = summary(rows) | {
                            "rows": rows,
                            "median_fusion_ms": round(median(fusion.timings), 4),
                        }
                    result["expanded_scope_diagnostic"] = {
                        name: measure_expanded_scope(probes, replay)
                        for name, replay in rankers.items()
                    }
                    if "mem0-integrated" in adapters:
                        framework = TimedMem0(ReplayVectors(model, vectors))
                        store.embeddings = VectorReplay(vectors)
                        store.framework = framework
                        rows = measure(store, cases)
                        result["rankers"]["mem0-integrated"] = summary(rows) | {
                            "rows": rows,
                            "fallbacks": framework.fallbacks,
                            "median_sdk_ms": round(median(framework.timings), 4),
                        }
                distributions = {
                    "mem0": "mem0ai",
                    "sqlite-vec": "sqlite-vec",
                    "hindsight-rrf": "hindsight-api-slim",
                    "mem0-integrated": "mem0ai",
                }
                result["component_versions"] = {
                    name: version(distributions[name]) for name in adapters
                }
            return result
        finally:
            engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama-endpoint")
    parser.add_argument("--embedding-model")
    parser.add_argument("--embedding-digest")
    parser.add_argument(
        "--compare",
        choices=["sqlite-vec", "mem0", "mem0-integrated", "hindsight-rrf"],
        nargs="+",
        default=[],
    )
    args = parser.parse_args()
    settings = args.ollama_endpoint, args.embedding_model, args.embedding_digest
    if (any(settings) and not all(settings)) or (args.compare and not all(settings)):
        parser.error("The Ollama endpoint, embedding tag and digest must be supplied together.")
    print(json.dumps(evaluate(*settings, args.compare), indent=2))


if __name__ == "__main__":
    main()
