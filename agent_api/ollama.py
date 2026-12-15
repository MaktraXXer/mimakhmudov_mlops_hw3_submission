"""Small HTTP client; all model computation is performed by Ollama on the host."""
import math

import httpx

from .config import OLLAMA_BASE_URL, RAG


def model_tags():
    with httpx.Client(base_url=OLLAMA_BASE_URL, timeout=10, trust_env=False) as client:
        return client.get("/api/tags").raise_for_status().json()["models"]


def embed(texts):
    texts = list(texts)
    if not texts:
        return []
    result = []
    with httpx.Client(base_url=OLLAMA_BASE_URL, timeout=120, trust_env=False) as client:
        for start in range(0, len(texts), 16):
            batch = texts[start:start + 16]
            response = client.post("/api/embed", json={
                "model": RAG["embedding_model"], "input": batch,
                "truncate": False,
            }).raise_for_status().json()
            vectors = response["embeddings"]
            if len(vectors) != len(batch):
                raise ValueError("Embedding count does not match input count")
            for vector in vectors:
                if (len(vector) != RAG["embedding_dim"] or
                        not all(isinstance(x, (float, int)) and math.isfinite(x) for x in vector) or
                        not any(vector)):
                    raise ValueError("Invalid embedding or wrong dimension")
            result.extend(vectors)
    return result
