"""Request-scoped semantic ranking using an explicitly pinned local embedding model."""

import json
import re
from itertools import islice
from math import isfinite, sqrt
from time import monotonic
from urllib.parse import urlsplit

import httpx

from app.model_providers.http import is_loopback_endpoint
from app.model_providers.security import redact_secrets

CANDIDATE_LIMIT = 24
MIN_SIMILARITY = 0.45
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def installed_digest(catalog, model):
    if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), list):
        return None
    matches = [
        entry
        for entry in catalog["models"]
        if isinstance(entry, dict) and (entry.get("model") or entry.get("name")) == model
    ]
    if len(matches) != 1 or matches[0].get("remote_host") or matches[0].get("remote_model"):
        return None
    digest = matches[0].get("digest")
    return digest if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) else None


class LocalMemoryEmbeddings:
    def __init__(self, model, digest):
        self.model = model
        self.digest = digest

    def scores(self, endpoint, query, candidates):
        vectors = self.vectors(endpoint, [query, *candidates], budget_seconds=6.0)
        return cosine_scores(vectors, len(candidates) + 1)

    def vectors(self, endpoint, texts, *, budget_seconds=3.0):
        if (
            not self.model
            or not self.digest
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+:[a-zA-Z0-9_.-]+", self.model)
            or self.model.casefold().endswith(("-cloud", ":cloud"))
            or not re.fullmatch(r"[0-9a-f]{64}", self.digest)
        ):
            return []
        url = urlsplit(endpoint)
        if (
            not is_loopback_endpoint(endpoint)
            or url.path not in ("", "/")
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
        ):
            return []
        inputs = iter(redact_secrets(value)[:800] for value in texts)
        deadline = monotonic() + budget_seconds
        vectors = []
        try:
            with httpx.Client(
                base_url=endpoint, timeout=3.0, follow_redirects=False, trust_env=False
            ) as client:
                catalog = read_json(client, "GET", "/api/tags")
                if installed_digest(catalog, self.model) != self.digest:
                    return []
                while batch := list(islice(inputs, CANDIDATE_LIMIT + 1)):
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        return []
                    data = read_json(
                        client,
                        "POST",
                        "/api/embed",
                        timeout=min(3.0, remaining),
                        json={
                            "model": self.model,
                            "input": batch,
                            "truncate": True,
                            "keep_alive": "30s",
                        },
                    )
                    if not isinstance(data, dict) or data.get("model") != self.model:
                        return []
                    values = data.get("embeddings")
                    if not isinstance(values, list) or len(values) != len(batch):
                        return []
                    vectors.extend(values)
            if monotonic() > deadline or not vectors:
                return []
            return vectors if cosine_scores([vectors[0], *vectors], len(vectors) + 1) else []
        except (httpx.HTTPError, ValueError, OverflowError, RecursionError):
            return []


def read_json(client, method, path, **kwargs):
    with client.stream(method, path, **kwargs) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                raise ValueError("Ollama response exceeds the memory retrieval limit")
            body.extend(chunk)
    return json.loads(body)


def cosine_scores(vectors, count):
    if not isinstance(vectors, list) or len(vectors) != count:
        return []
    normalized = []
    dimensions = len(vectors[0]) if isinstance(vectors[0], list) else 0
    if not 0 < dimensions <= 4096:
        return []
    for vector in vectors:
        if (
            not isinstance(vector, list)
            or len(vector) != dimensions
            or any(
                type(component) not in (int, float) or not isfinite(component)
                for component in vector
            )
        ):
            return []
        norm = sqrt(sum(component * component for component in vector))
        if not norm or not isfinite(norm):
            return []
        normalized.append([component / norm for component in vector])
    query, *candidates = normalized
    return [sum(a * b for a, b in zip(query, vector, strict=True)) for vector in candidates]
