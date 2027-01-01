"""Request-scoped Mem0 projection of eligible JARVIS memory records."""

import logging
import os
from contextlib import ExitStack
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from typing import Protocol

from app.model_providers.security import redact_secrets
from app.personal_memory.semantic import MIN_SIMILARITY

logger = logging.getLogger(__name__)
MEM0_CANDIDATE_LIMIT = 96
MEM0_VERSION = "2.2.1"


class Vectors(Protocol):
    model: str

    def vectors(self, endpoint, texts, *, budget_seconds): ...


class SnapshotEmbeddings:
    def __init__(self, texts, vectors):
        self.by_text = dict(zip(texts, vectors, strict=True))

    def embed(self, text, memory_action=None):
        return self.by_text[text]


class DisabledInference:
    def generate_response(self, *args, **kwargs):
        raise RuntimeError("Mem0 inference is disabled for approved memory snapshots.")


def load_memory():
    """Refuse configurations that can activate telemetry or download auxiliary models."""
    directory = os.environ.get("MEM0_DIR")
    if (
        os.environ.get("MEM0_TELEMETRY", "").casefold() != "false"
        or not directory
        or not Path(directory).is_absolute()
        or Path(directory).drive.startswith("\\\\")
        or find_spec("fastembed") is not None
        or find_spec("spacy") is not None
        or version("mem0ai") != MEM0_VERSION
    ):
        raise ValueError("Mem0 requires a local-only, explicitly configured environment.")

    from mem0 import Memory
    from mem0.memory import telemetry

    if telemetry.MEM0_TELEMETRY:
        raise ValueError("Mem0 telemetry was already enabled in this process.")
    return Memory


class Mem0Recall:
    def __init__(self, embeddings: Vectors):
        self.embeddings = embeddings

    def rank(self, endpoint, query, candidates):
        """Return ordered candidate positions, or None when the backend is unavailable."""
        try:
            memory_type = load_memory()
            query = redact_secrets(query).strip()[:160]
            positions = {}
            for index, text in enumerate(candidates):
                cleaned = redact_secrets(text).strip()[:800].strip()
                if cleaned:
                    positions.setdefault(cleaned, index)
            if not query or not positions:
                return []

            texts = list(dict.fromkeys((query, *positions)))
            vectors = self.embeddings.vectors(endpoint, texts, budget_seconds=7.0)
            if not vectors:
                return None

            # Explicit local constructors perform no inference. Only the precomputed,
            # digest-verified vectors below are available to the snapshot.
            model = self.embeddings.model
            local_url = endpoint.rstrip("/") + "/v1"
            with ExitStack() as resources:
                memory = resources.enter_context(
                    memory_type.from_config(
                        {
                            "vector_store": {
                                "provider": "qdrant",
                                "config": {
                                    "path": ":memory:",
                                    "collection_name": "jarvis_recall",
                                    "embedding_model_dims": len(vectors[0]),
                                },
                            },
                            "history_db_path": ":memory:",
                            "llm": {
                                "provider": "lmstudio",
                                "config": {
                                    "model": model,
                                    "lmstudio_base_url": local_url,
                                },
                            },
                            "embedder": {
                                "provider": "lmstudio",
                                "config": {
                                    "model": model,
                                    "lmstudio_base_url": local_url,
                                },
                            },
                        }
                    )
                )
                resources.callback(memory.vector_store.client.close)
                # The pinned Qdrant adapter lazily probes an optional download-capable
                # BM25 encoder. JARVIS already supplies its scoped lexical arm.
                memory.vector_store._bm25_encoder = False
                memory.llm.client.close()
                memory.embedding_model.client.close()
                memory.llm = DisabledInference()
                memory.embedding_model = SnapshotEmbeddings(texts, vectors)
                added = memory.add(
                    [{"role": "user", "content": text} for text in positions],
                    user_id="jarvis_snapshot",
                    infer=False,
                )["results"]
                indexed = {item["id"]: positions[item["memory"]] for item in added}
                matches = memory.search(
                    query,
                    filters={"user_id": "jarvis_snapshot"},
                    top_k=len(indexed),
                    threshold=MIN_SIMILARITY,
                )["results"]
                return [indexed[item["id"]] for item in matches]
        except Exception:
            # The optional SDK may fail independently of the canonical memory store.
            # Its exceptions can contain memory content, so do not log them.
            logger.warning("Mem0 recall unavailable; using native recall")
            return None
