import asyncio
import json
from pathlib import Path

import pytest

from app.model_evaluation.inspect_screening import replay_screening
from app.model_evaluation.screening import compare_fixture_models
from app.models.screening_benchmark import ScreeningConfig


def test_inspect_replays_saved_checks_without_model_calls_or_answer_logging(tmp_path, monkeypatch):
    pytest.importorskip("inspect_ai")
    monkeypatch.chdir(tmp_path)
    fixture = asyncio.run(
        compare_fixture_models(
            ScreeningConfig(models=("reference-fixture", "format-fixture"), categories=("coding",))
        )
    ).model_dump(mode="json")
    original, changed = (model["tasks"][0]["attempts"][0] for model in fixture["results"])
    changed["checks"][0]["passed"] = not changed["checks"][0]["passed"]

    log = replay_screening(fixture, tmp_path / "logs")
    assert log.status == "success"
    assert not log.stats.model_usage
    recorded = {
        sample.id.split("/")[1]: sample.scores["screening_check_replay"] for sample in log.samples
    }
    assert recorded["reference-fixture"].value == "C"
    assert recorded["format-fixture"].value == "I"
    assert recorded["format-fixture"].metadata["replayed_result"] == "response_format_invalid"
    written = Path(log.location).read_text(encoding="utf-8")
    assert json.dumps(original["response"]) not in written
    assert fixture["tasks"][0]["prompt"] not in written


def test_inspect_refuses_a_dotenv_tree_before_loading_export(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("JARVIS_TEST_PLACEHOLDER=synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="outside a .env tree"):
        replay_screening({}, tmp_path / "logs")
