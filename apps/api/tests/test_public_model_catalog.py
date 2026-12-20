import httpx
import pytest

from app.model_qualification import public_catalog
from app.model_qualification.public_catalog import ENDPOINTS, compare, observe


def model(name, *, pricing=None, context_length=8192):
    return {
        "id": name,
        "pricing": {"prompt": "0", "completion": "0"} if pricing is None else pricing,
        "context_length": context_length,
        "supported_parameters": ["tools", "undocumented"],
    }


async def test_catalog_only_reports_exact_candidates_with_zero_listed_prices():
    endpoint = ENDPOINTS["kilo"]

    def handler(request):
        assert request.method == "GET"
        assert str(request.url) == endpoint
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            json={
                "data": [
                    model("publisher/exact:free"),
                    model("~publisher/latest:free"),
                    model("kilo-auto/free"),
                    model("publisher/paid:free", pricing={"prompt": 0, "completion": 1}),
                    model(
                        "publisher/request-fee:free",
                        pricing={"prompt": 0, "completion": 0, "request": 1},
                    ),
                    {
                        **model("publisher/embedding:free"),
                        "architecture": {"output_modalities": ["embedding"]},
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await observe(client, "kilo")
    assert result["status"] == "ok"
    assert result["listed_count"] == 6
    assert result["candidates"] == [
        {"id": "publisher/exact:free", "context_length": 8192, "advertised_parameters": ["tools"]}
    ]


@pytest.mark.parametrize("status", [302, 429, 503])
async def test_unavailable_catalog_does_not_emit_removals_or_follow_redirect(status):
    endpoint = ENDPOINTS["openrouter"]
    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(status, headers={"Location": "https://elsewhere.invalid/models"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        current = await observe(client, "openrouter")
    assert requests == [endpoint]
    assert current["status"] == ("rate_limited" if status == 429 else "unavailable")
    previous = {"endpoint": endpoint, "status": "ok", "candidates": [{"id": "a/b:free"}]}
    assert compare(previous, current) is None


@pytest.mark.parametrize("pricing", [{"prompt": 0}, {"prompt": 0, "completion": "unknown"}])
async def test_indeterminate_price_prevents_false_candidate_removal(pricing):
    endpoint = ENDPOINTS["kilo"]
    candidate = "publisher/exact:free"

    def handler(request):
        return httpx.Response(200, json={"data": [model(candidate, pricing=pricing)]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        current = await observe(client, "kilo")
    assert current["status"] == "invalid_catalog"
    previous = {"endpoint": endpoint, "status": "ok", "candidates": [{"id": candidate}]}
    assert compare(previous, current) is None


async def test_malformed_modality_prevents_false_candidate_removal():
    endpoint = ENDPOINTS["kilo"]
    row = {**model("publisher/exact:free"), "architecture": {"output_modalities": "text"}}

    def handler(request):
        return httpx.Response(200, json={"data": [row]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        current = await observe(client, "kilo")
    previous = {"endpoint": endpoint, "status": "ok", "candidates": [{"id": row["id"]}]}
    assert current["status"] == "invalid_catalog"
    assert compare(previous, current) is None


async def test_duplicate_ids_invalidate_observation():
    row = model("publisher/exact:free")

    def handler(request):
        return httpx.Response(200, json={"data": [row, row]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await observe(client, "kilo")
    assert result["status"] == "invalid_catalog"
    assert "candidates" not in result


def test_drift_tracks_exact_candidate_identity_and_advertised_metadata():
    old = {
        "endpoint": ENDPOINTS["kilo"],
        "status": "ok",
        "candidates": [{"id": "a/old:free"}, {"id": "a/same:free", "context_length": 123}],
    }
    new = {
        **old,
        "candidates": [{"id": "a/new:free"}, {"id": "a/same:free", "context_length": 456}],
    }
    assert compare(old, new) == {
        "new_candidates": ["a/new:free"],
        "no_longer_candidates": ["a/old:free"],
        "metadata_changed": ["a/same:free"],
    }
    assert compare(old, {**new, "endpoint": ENDPOINTS["openrouter"]}) is None


async def test_catalog_drift_uses_most_recent_success_per_provider(monkeypatch):
    def observation(provider, *ids):
        return {
            "endpoint": ENDPOINTS[provider],
            "status": "ok",
            "candidates": [{"id": model_id} for model_id in ids],
        }

    newest = {
        "kilo": {"endpoint": ENDPOINTS["kilo"], "status": "rate_limited"},
        "openrouter": observation("openrouter", "example/recent:free"),
    }
    older = {
        "kilo": observation("kilo", "example/retired:free"),
        "openrouter": observation("openrouter", "example/obsolete:free"),
    }

    async def recovered(_client, name):
        return observation(name, "example/current:free")

    monkeypatch.setattr(public_catalog, "observe", recovered)
    report = await public_catalog.collect([newest, older])
    changes = report["changes"]
    assert changes["kilo"]["no_longer_candidates"] == ["example/retired:free"]
    assert changes["openrouter"]["no_longer_candidates"] == ["example/recent:free"]
    assert all(change["new_candidates"] == ["example/current:free"] for change in changes.values())
