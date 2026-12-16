from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.errors import DomainError
from app.provider_lab import build

ORIGIN = "https://example.onrender.com"
TOKEN = "s" * 40
KEY = b"x" * 32
SECRET = "dummy-secret-provider-token"
HEADERS = {"Origin": ORIGIN, "X-Jarvis-Operator": TOKEN}
MODEL = "example/model:free"


def test_private_run(tmp_path, postgres_url=None):
    calls = []

    def handler(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"is_free_tier": True}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": MODEL}, {"id": "paid"}]})
        import json

        assert json.loads(request.content)["provider"] == {
            "allow_fallbacks": False,
            "max_price": {"prompt": 0, "completion": 0, "request": 0},
        }
        calls.append(request.url.path)
        assert request.headers["authorization"] == "Bearer " + SECRET
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [
                    {"message": {"role": "assistant", "content": "9"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            },
        )

    def make():
        return TestClient(
            build(
                tmp_path,
                ORIGIN,
                TOKEN,
                KEY,
                transport=httpx.MockTransport(handler),
                postgres_url=postgres_url,
            ),
            headers=HEADERS,
        )

    body = {
        "provider_name": "openrouter",
        "integration": "openrouter",
        "expected_revision": 0,
        "api_key": SECRET,
        "selected_model": MODEL,
    }
    with make() as c:
        assert c.get("/api/tasks").status_code == 404
        assert (
            c.post("/lab/state", headers={"origin": "https://evil.invalid"}, json={}).status_code
            == 403
        )
        assert (
            c.post("/lab/save", headers={"X-Jarvis-Operator": "bad"}, json=body).status_code == 403
        )
        bad = c.post("/lab/save", json={**body, "api_key": SECRET + "!"})
        assert bad.status_code == 422 and SECRET not in bad.text
        response = c.post("/lab/save", json=body)
        assert response.status_code == 200 and SECRET not in response.text, response.text
        assert not calls
    with pytest.raises(DomainError):
        build(tmp_path, ORIGIN, TOKEN, b"y" * 32, postgres_url=postgres_url)
    with make() as c:
        now = datetime.now(UTC)
        grant = dict(
            provider="openrouter",
            integration="openrouter",
            account_id="acct",
            shared_bucket="openrouter",
            models=[MODEL],
            credential_env="LAB_KEY",
            credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
            evidence_reference="verified-dashboard",
            verified_at=now.isoformat(),
            valid_until=(now + timedelta(minutes=15)).isoformat(),
            window_start=(now - timedelta(hours=1)).isoformat(),
            resets_at=(now + timedelta(hours=1)).isoformat(),
            remaining_requests=1,
            nonbillable=True,
            automatic_recharge=False,
            credit_consumption=False,
            billing_enabled=False,
        )
        plan = dict(
            id=str(uuid4()),
            goal="Private test question",
            mode="prompt",
            approval="approve_exact_free_tests",
            targets=[dict(name="openrouter", model=MODEL, revision=1, allowance=grant)],
        )
        assert c.post("/lab/run", json={**plan, "approval": "catalog_only"}).status_code == 422
        response = c.post("/lab/run", json=plan)
        assert response.status_code == 200, response.text
        result = response.json()["observations"][-1]
        assert (
            result["response"] == "9" and result["input_tokens"] == 10 and result["latency_ms"] >= 0
        ), result
        assert c.post("/lab/run", json=plan).status_code == 409
    with make() as c:
        state = c.post("/lab/state", json={})
        assert state.json()["history"][0]["observations"][-1] == result
        assert SECRET not in state.text
        c.post("/lab/run", json={**plan, "id": str(uuid4())})
        assert len(calls) == 1
        assert (
            c.post(
                "/lab/save", json={**body, "api_key": "another-test-key", "expected_revision": 1}
            ).status_code
            == 200
        )
        cleared = c.post(
            "/lab/save",
            json={**body, "api_key": None, "clear_credential": True, "expected_revision": 2},
        )
        assert not cleared.json()["credential_configured"]
    if postgres_url is None:
        assert SECRET.encode() not in (tmp_path / "lab.db").read_bytes()
        assert b"Private test question" not in (tmp_path / "lab.db").read_bytes()


@pytest.mark.parametrize(
    ("name", "host", "payload"),
    [
        ("cohere", "api.cohere.com", {"models": [{"name": "model"}]}),
        ("mistral", "api.mistral.ai", {"data": [{"id": "model"}]}),
        ("cloudflare", "api.cloudflare.com", {"success": True, "result": [{"name": "model"}]}),
    ],
)
def test_catalog_only(tmp_path, name, host, payload):
    def handler(request):
        assert request.method == "GET" and request.url.host == host
        assert request.headers["authorization"] == "Bearer " + SECRET
        return httpx.Response(200, json=payload)

    with TestClient(
        build(tmp_path, ORIGIN, TOKEN, KEY, transport=httpx.MockTransport(handler)), headers=HEADERS
    ) as c:
        body = dict(
            provider_name=name,
            integration=name,
            expected_revision=0,
            api_key=SECRET,
            selected_model="model",
        )
        if name == "cloudflare":
            body["cloudflare_account_id"] = "1" * 32
        assert c.post("/lab/save", json=body).status_code == 200
        plan = dict(
            id=str(uuid4()),
            goal="Connections",
            mode="connections",
            approval="catalog_only",
            targets=[dict(name=name, model="model", revision=1)],
        )
        assert c.post("/lab/run", json=plan).json()["observations"][0]["models"] == ["model"]


def test_comparison_keeps_going_and_records_unknown_usage(tmp_path):
    import json

    from app.provider_configuration.lab import BENCHMARKS

    prompts = []

    def handler(request):
        if request.url.host == "api.groq.com":
            return httpx.Response(401, json={"error": SECRET})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/example",
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ]
                },
            )
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        if len(prompts) == 3:
            return httpx.Response(429, headers={"retry-after": "27"}, json={"error": "limit"})
        return httpx.Response(
            200,
            json={
                "model": "example",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "[1,9,25]" if len(prompts) == 1 else "8",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with TestClient(
        build(tmp_path, ORIGIN, TOKEN, KEY, transport=httpx.MockTransport(handler)), headers=HEADERS
    ) as c:
        for name in ["groq", "gemini"]:
            assert (
                c.post(
                    "/lab/save",
                    json=dict(
                        provider_name=name,
                        integration=name,
                        expected_revision=0,
                        api_key=SECRET,
                        selected_model="example",
                    ),
                ).status_code
                == 200
            )
        now = datetime.now(UTC)
        grant = dict(
            provider="gemini",
            integration="gemini",
            account_id="acct",
            shared_bucket="gemini",
            models=["example"],
            credential_env="LAB_KEY",
            credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
            evidence_reference="verified-dashboard",
            verified_at=now.isoformat(),
            valid_until=(now + timedelta(minutes=15)).isoformat(),
            window_start=(now - timedelta(hours=1)).isoformat(),
            resets_at=(now + timedelta(hours=1)).isoformat(),
            remaining_requests=4,
            nonbillable=True,
            automatic_recharge=False,
            credit_consumption=False,
            billing_enabled=False,
        )
        plan = dict(
            id=str(uuid4()),
            goal="Test all configured free providers",
            mode="compare",
            approval="approve_exact_free_tests",
            targets=[
                dict(name="groq", model="example", revision=1),
                dict(name="gemini", model="example", revision=1, allowance=grant),
            ],
        )
        response = c.post("/lab/run", json=plan)
        assert SECRET not in response.text
        results = response.json()["observations"]
        assert prompts == list(BENCHMARKS.values()), results
        assert results[0]["status"] == "authentication_failed"
        assert results[2]["passed"] is True and results[2]["input_tokens"] is None
        assert results[3]["passed"] is False
        assert results[4]["retry_after"] == 27, results[4]


def test_groq_approval(tmp_path):
    model = "openai/gpt-oss-120b"

    def handler(request):
        assert request.url.host == "api.groq.com"
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": model}]})
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "99",
                "x-ratelimit-reset-requests": "15m",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7980",
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": model,
                "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    with TestClient(
        build(tmp_path, ORIGIN, TOKEN, KEY, transport=httpx.MockTransport(handler)), headers=HEADERS
    ) as c:
        assert (
            c.post(
                "/lab/save",
                json=dict(
                    provider_name="groq",
                    integration="groq",
                    expected_revision=0,
                    api_key=SECRET,
                    selected_model=model,
                ),
            ).status_code
            == 200
        )
        now = datetime.now(UTC)
        evidence = dict(
            account_id="fixture",
            model=model,
            credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
            plan="Free",
            nonbillable=True,
            billing_enabled=False,
            credit_consumption=False,
            automatic_recharge=False,
            limits={"rpm": 10, "rpd": 100, "tpm": 8000, "tpd": 200000},
            verified_at=now.isoformat(),
            valid_until=(now + timedelta(minutes=10)).isoformat(),
            evidence_references=["fixture://test"],
            evidence_digest=sha256(b"fixture").hexdigest(),
            account_key_association_confirmed=True,
        )
        r = c.post(
            "/lab/prepare",
            json={"provider_name": "groq", "expected_revision": 1, "account_evidence": evidence},
        )
        assert r.status_code == 200, r.text
        payload = dict(
            id=r.json()["id"],
            expected_plan_hash=r.json()["plan_hash"],
            confirmation="approve_exactly_one_groq_request",
        )
        assert (
            c.post("/lab/bootstrap", json={**payload, "expected_plan_hash": "a" * 64}).status_code
            == 409
        )
        res = c.post("/lab/bootstrap", json=payload)
        assert res.json().get("initialized_capacity"), res.text
        receipt = c.post("/lab/state", json={}).json()["bootstrap"]
        assert (
            receipt["verified_response"] == {"ok": True}
            and receipt["input_tokens"] == receipt["output_tokens"] == 10
            and receipt["latency_ms"] >= 0
        )
        grant = dict(
            provider="groq",
            integration="groq",
            account_id="fixture",
            shared_bucket="groq",
            models=[model],
            credential_env="LAB_KEY",
            credential_fingerprint=evidence["credential_fingerprint"],
            evidence_reference="verified-dashboard",
            verified_at=now.isoformat(),
            valid_until=evidence["valid_until"],
            nonbillable=True,
            automatic_recharge=False,
            credit_consumption=False,
            billing_enabled=False,
        )
        trial = dict(
            id=str(uuid4()),
            goal="Answer a short question",
            mode="prompt",
            approval="approve_exact_free_tests",
            targets=[dict(name="groq", model=model, revision=1, allowance=grant)],
        )
        result = c.post("/lab/run", json=trial).json()["observations"][-1]
        assert result["status"] == "answered" and result["output_tokens"] == 10, result
