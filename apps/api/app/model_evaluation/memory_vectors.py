"""Optional local embedding and external component adapters for synthetic evaluation."""

from itertools import islice
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from app.personal_memory.semantic import MIN_SIMILARITY, cosine_scores, installed_digest, read_json


class CaptureInputs:
    def __init__(self):
        self.texts: dict[str, None] = {}

    def scores(self, endpoint, query, candidates):
        self.texts.update(dict.fromkeys((query, *candidates)))
        return []


def embed_inputs(texts, endpoint, model, digest):
    url = urlsplit(endpoint)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "::1"}
        or not url.port
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or ":" not in model
        or model.casefold().endswith(("-cloud", ":cloud"))
        or len(digest) != 64
    ):
        raise ValueError(
            "Specify an explicit loopback address, exact local tag and manifest digest."
        )
    vectors = {}
    started = perf_counter()
    remaining = iter(texts)
    with httpx.Client(
        base_url=endpoint, timeout=45, trust_env=False, follow_redirects=False
    ) as client:
        if installed_digest(read_json(client, "GET", "/api/tags"), model) != digest:
            raise ValueError(
                "The supplied embedding manifest is unavailable on this Ollama instance."
            )
        while batch := list(islice(remaining, 24)):
            result = read_json(
                client,
                "POST",
                "/api/embed",
                json={
                    "model": model,
                    "input": batch,
                    "truncate": True,
                    "keep_alive": "30s",
                    "options": {"num_thread": 2, "num_gpu": 0},
                },
            )
            values = result.get("embeddings") if isinstance(result, dict) else None
            if (
                not isinstance(values, list)
                or len(values) != len(batch)
                or result.get("model") != model
                or not cosine_scores([values[0], *values], len(batch) + 1)
            ):
                raise ValueError("Ollama returned malformed benchmark embeddings.")
            vectors.update(zip(batch, values, strict=True))
    return vectors, perf_counter() - started


class VectorReplay:
    """Measure the ranking step separately from model and repository latency."""

    def __init__(self, vectors, scorer=cosine_scores):
        self.vectors = vectors
        self.scorer = scorer
        self.timings = []
        self.last_scores = {}

    def scores(self, endpoint, query, candidates):
        started = perf_counter()
        vectors = [self.vectors[text] for text in (query, *candidates)]
        scores = self.scorer(vectors, len(vectors))
        self.timings.append((perf_counter() - started) * 1000)
        self.last_scores = dict(zip(candidates, scores, strict=True))
        return scores


class SQLiteVec:
    def __init__(self, connection, vectors):
        import sqlite_vec

        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        self.connection = connection
        self.serialize = sqlite_vec.serialize_float32
        self.blobs = {id(value): self.serialize(value) for value in vectors.values()}

    def __call__(self, vectors, count):
        query, *candidates = (self.blobs[id(vector)] for vector in vectors)
        return [
            self.connection.execute(
                "SELECT 1 - vec_distance_cosine(?, ?)", (query, value)
            ).fetchone()[0]
            for value in candidates
        ]


class Mem0Dense:
    """Exercise Mem0's Qdrant component against the same precomputed vectors."""

    def __init__(self, vectors):
        import os

        if os.environ.get("MEM0_TELEMETRY", "").casefold() != "false" or not os.environ.get(
            "MEM0_DIR"
        ):
            raise ValueError("Disable Mem0 telemetry and set an isolated MEM0_DIR before import.")
        from mem0.vector_stores.qdrant import Qdrant

        self.ids = {id(vector): index for index, vector in enumerate(vectors.values())}
        dimension = len(next(iter(vectors.values())))
        self.store = Qdrant("synthetic_memory", dimension, path=":memory:")
        self.store.insert(
            list(vectors.values()),
            ids=list(self.ids.values()),
            payloads=[{"fixture_id": index} for index in self.ids.values()],
        )

    def __call__(self, vectors, count):
        query, *candidates = vectors
        ids = [self.ids[id(vector)] for vector in candidates]
        results = self.store.search("", query, top_k=len(ids), filters={"fixture_id": {"in": ids}})
        found = {int(result.id): result.score for result in results}
        return [found[index] for index in ids]


class HindsightFusion:
    """Exercise the upstream reciprocal-rank merger without an external store."""

    def __init__(self):
        from hindsight_api.engine.search.fusion import reciprocal_rank_fusion
        from hindsight_api.engine.search.types import RetrievalResult

        self.fuse = reciprocal_rank_fusion
        self.result = RetrievalResult
        self.timings = []

    def __call__(self, lexical, eligible, scores):
        started = perf_counter()

        def similarity(item):
            text = f"{item.topic}. {item.text}" if item.topic else item.text
            return scores.get(text, -1)

        semantic = [
            self.result(str(item.id), item.text, "world", similarity=similarity(item))
            for item in sorted(eligible, key=similarity, reverse=True)
            if similarity(item) >= MIN_SIMILARITY
        ]
        keywords = [self.result(str(item.id), item.text, "world") for item in lexical]
        selected = [item.retrieval.id for item in self.fuse([semantic, keywords])[:12]]
        self.timings.append((perf_counter() - started) * 1000)
        return selected
