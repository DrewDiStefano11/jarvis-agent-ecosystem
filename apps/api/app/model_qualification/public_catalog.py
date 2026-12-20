"""Observe public catalog candidates without credentials or inference authority."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

from app.model_providers.contracts import validate_safe_identifier
from app.provider_configuration.metadata import _metadata_response

ENDPOINTS = {
    "kilo": "https://ai-gateway.kilo.ai/api/v1/models",
    "openrouter": "https://openrouter.ai/api/v1/models?output_modalities=text",
}
FORMAT = "public-model-catalog/1"
MAX_BYTES = 1_048_576
MAX_MODELS = 2048
EXACT_FREE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*/[a-zA-Z0-9][a-zA-Z0-9_.-]*:free")
OBSERVED_PARAMETERS = {"tools", "response_format", "structured_outputs", "reasoning"}


def _price(value: object) -> Decimal:
    if type(value) not in (str, int, float):
        raise ValueError("invalid listed price")
    try:
        price = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("invalid listed price") from error
    if not price.is_finite() or price < 0:
        raise ValueError("invalid listed price")
    return price


def _catalog_records(payload: dict) -> dict[str, dict]:
    raw = payload.get("data")
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_MODELS:
        raise ValueError("invalid catalog length")
    records = {}
    for item in raw:
        model = item.get("id") if isinstance(item, dict) else None
        if not isinstance(model, str) or not 0 < len(model) <= 200 or model in records:
            raise ValueError("invalid or duplicate model ID")
        records[model] = item
    return records


def _candidate(model: str, item: dict) -> dict | None:
    if not EXACT_FREE_ID.fullmatch(model) or model.startswith(("kilo-auto/", "openrouter/")):
        return None
    validate_safe_identifier(model)
    pricing = item.get("pricing")
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= pricing.keys():
        raise ValueError("missing listed token pricing")
    prices = [_price(value) for value in pricing.values()]
    if any(prices):
        return None
    architecture = item.get("architecture")
    if architecture is not None and not isinstance(architecture, dict):
        raise ValueError("invalid listed model architecture")
    if architecture:
        for key in ("input_modalities", "output_modalities"):
            modalities = architecture.get(key)
            if modalities is None:
                continue
            if not isinstance(modalities, list) or not all(
                isinstance(value, str) for value in modalities
            ):
                raise ValueError("invalid listed model modalities")
            if "text" not in modalities:
                return None
    parameters = item.get("supported_parameters")
    context_length = item.get("context_length")
    return {
        "id": model,
        "context_length": (
            context_length if type(context_length) is int and context_length > 0 else None
        ),
        "advertised_parameters": (
            sorted(parameter for parameter in OBSERVED_PARAMETERS if parameter in parameters)
            if isinstance(parameters, list)
            else None
        ),
    }


async def observe(client: httpx.AsyncClient, provider: str) -> dict:
    endpoint = ENDPOINTS[provider]
    result = {"endpoint": endpoint, "observed_at": datetime.now(UTC).isoformat()}
    try:
        status, payload = await asyncio.wait_for(
            _metadata_response(client, None, endpoint, max_bytes=MAX_BYTES), timeout=8
        )
        if status != "ok":
            return {**result, "status": status}
        records = _catalog_records(payload)
        candidates = []
        for model, item in sorted(records.items()):
            candidate = _candidate(model, item)
            if candidate is not None:
                candidates.append(candidate)
    except TimeoutError:
        return {**result, "status": "timeout"}
    except httpx.TimeoutException:
        return {**result, "status": "timeout"}
    except httpx.HTTPError:
        return {**result, "status": "unavailable"}
    except ValueError:
        return {**result, "status": "invalid_catalog"}
    return {
        **result,
        "status": "ok",
        "listed_count": len(records),
        "candidates": candidates,
    }


def _by_id(observation: dict) -> dict[str, dict]:
    candidates = observation.get("candidates")
    if not isinstance(candidates, list) or len(candidates) > MAX_MODELS:
        raise ValueError("invalid previous candidate list")
    indexed = {}
    for row in candidates:
        model = row.get("id") if isinstance(row, dict) else None
        if not isinstance(model, str) or not EXACT_FREE_ID.fullmatch(model) or model in indexed:
            raise ValueError("invalid previous candidate ID")
        validate_safe_identifier(model)
        indexed[model] = row
    return indexed


def compare(previous: dict, current: dict) -> dict | None:
    if (
        previous.get("status") != "ok"
        or current["status"] != "ok"
        or previous.get("endpoint") != current["endpoint"]
    ):
        return None
    before, after = _by_id(previous), _by_id(current)
    return {
        "new_candidates": sorted(after.keys() - before.keys()),
        "no_longer_candidates": sorted(before.keys() - after.keys()),
        "metadata_changed": sorted(
            model for model in before.keys() & after.keys() if before[model] != after[model]
        ),
    }


def read_snapshot(path: Path) -> dict:
    with path.open("rb") as handle:
        content = handle.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("previous snapshot exceeds size limit")
    snapshot = json.loads(content)
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("format") != FORMAT
        or not isinstance(snapshot.get("providers"), dict)
    ):
        raise ValueError("unrecognized previous snapshot")
    return snapshot["providers"]


async def collect(previous_snapshots: list[dict]) -> dict:
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        observations = await asyncio.gather(*(observe(client, name) for name in ENDPOINTS))
    providers = dict(zip(ENDPOINTS, observations, strict=True))
    changes = dict.fromkeys(providers)
    for name, current in providers.items():
        for snapshot in previous_snapshots:
            previous = snapshot.get(name)
            if isinstance(previous, dict):
                change = compare(previous, current)
                if change is not None:
                    changes[name] = change
                    break
    return {"format": FORMAT, "providers": providers, "changes": changes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--previous",
        action="append",
        default=[],
        type=Path,
        help="Compare with retained catalog snapshots. Repeat in newest-first order.",
    )
    args = parser.parse_args()
    try:
        previous = [read_snapshot(path) for path in args.previous]
        result = asyncio.run(collect(previous))
    except (ValueError, OSError, RecursionError):
        parser.error("could not read or validate the previous snapshot")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
