import json

import httpx
import pytest

from app.personal_memory.semantic import LocalMemoryEmbeddings, cosine_scores

MODEL = "fixture:local"
DIGEST = "a" * 64
ENDPOINT = "http://127.0.0.1:11434"


@pytest.mark.parametrize("catalog_state", ["installed", "remote", "changed", "duplicate"])
def test_embeddings_check_exact_local_manifest_before_sending_text(monkeypatch, catalog_state):
    requests = []
    entry = {"model": MODEL, "digest": DIGEST}
    if catalog_state == "remote":
        entry["remote_host"] = "https://example.invalid"
    if catalog_state == "changed":
        entry["digest"] = "b" * 64

    def respond(request):
        requests.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [entry, entry] if catalog_state == "duplicate" else [entry],
                },
            )
        assert request.url.path == "/api/embed"
        assert json.loads(request.content)["input"] == ["query", "memory"]
        return httpx.Response(200, json={"model": MODEL, "embeddings": [[2, 0], [7, 0]]})

    client_type = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs),
    )
    embed = LocalMemoryEmbeddings(MODEL, DIGEST)
    assert embed.scores("https://example.invalid", "query", ["memory"]) == []
    assert not requests
    assert embed.scores(ENDPOINT, "query", ["memory"]) == (
        [1.0] if catalog_state == "installed" else []
    )
    assert requests == (
        ["/api/tags", "/api/embed"] if catalog_state == "installed" else ["/api/tags"]
    )


@pytest.mark.parametrize(
    "vectors",
    [[[1, 0], [1]], [[1, 0], [0, 0]], [[float("nan"), 1], [0, 1]], [[1], [True]], [[]]],
)
def test_invalid_vectors_trigger_keyword_fallback(vectors):
    assert cosine_scores(vectors, 2) == []


def test_competitive_suite_uses_synthetic_database_and_runs_offline(monkeypatch):
    from app.model_evaluation.memory_benchmark import evaluate

    def no_provider(*args, **kwargs):
        pytest.fail("The offline memory benchmark must not contact a provider")

    monkeypatch.setattr(httpx, "Client", no_provider)
    result = evaluate()
    assert result["scenario_count"] == 126
    assert result["sqlite_integrity"]
    assert set(result["rankers"]) == {"substring_reference", "native_keyword"}
    assert result["rankers"]["native_keyword"]["scenarios"] == 78
    assert result["rankers"]["native_keyword"]["correct_abstentions"] == 12
    assert all(all(checks.values()) for checks in result["lifecycle"].values())
