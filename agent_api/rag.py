"""Index current public documents and retrieve relevant chunks using exact cosine search."""
import argparse
import hashlib
import json
import re
from contextlib import nullcontext
from uuid import NAMESPACE_URL, uuid5

from .config import KNOWLEDGE_PATH, RAG
from .db import connect, initialize
from .ollama import embed, model_tags

FIELDS = "chunk_id, document_id, version, title, text, source_kind, source_path, source_line, char_start, char_end, corpus_sha256"


def read_documents(path=KNOWLEDGE_PATH):
    documents = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            documents.append({**json.loads(line), "source_line": number})
    return documents


def current_public(documents):
    seen, active, selected = set(), set(), []
    for d in documents:
        key = (d["document_id"], d["version"])
        if key in seen:
            raise ValueError(f"Duplicate document version: {key}")
        seen.add(key)
        if (not isinstance(d["version"], int) or d["version"] < 1 or
                d["scope"] not in ("public", "tenant", "operator") or
                d["status"] not in ("current", "obsolete") or
                not d["title"].strip() or not d["text"].strip()):
            raise ValueError(f"Invalid document: {key}")
        if d["scope"] == "public" and d.get("tenant_id") is not None:
            raise ValueError(f"Invalid public document tenant: {key}")
        if d["status"] == "current":
            if d["document_id"] in active:
                raise ValueError(f"Multiple current versions: {key[0]}")
            active.add(d["document_id"])
            if d["scope"] == "public":
                selected.append(d)
    if not selected:
        raise ValueError("No current public documents; index unchanged")
    return selected


def chunk_text(text, size=None, overlap=None):
    size = RAG["chunk_size"] if size is None else size
    overlap = RAG["chunk_overlap"] if overlap is None else overlap
    if not 0 <= overlap < size:
        raise ValueError("Expected 0 <= overlap < chunk size")
    for start in range(0, len(text), size - overlap):
        end = min(start + size, len(text))
        yield start, end, text[start:end]
        if end == len(text):
            break


def prepare_chunks(documents):
    digest = hashlib.sha256(json.dumps(documents, ensure_ascii=False,
                                      sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    chunks = []
    for d in current_public(documents):
        for start, end, text in chunk_text(d["text"]):
            chunk_id = str(uuid5(NAMESPACE_URL, json.dumps([d["document_id"], d["version"], start], ensure_ascii=False)))
            chunks.append({
                "chunk_id": chunk_id, "document_id": d["document_id"], "version": d["version"],
                "title": d["title"], "text": text, "scope": d["scope"], "status": d["status"],
                "source_kind": d["source_kind"], "source_path": "data/knowledge.jsonl",
                "source_line": d["source_line"], "char_start": start, "char_end": end,
                "embedding_model": RAG["embedding_model"], "corpus_sha256": digest,
            })
    return chunks


def synchronize(documents, conn=None, embedder=embed):
    # Compute everything first. A failed model request must not destroy the live index.
    chunks = prepare_chunks(documents)
    vectors = embedder([f"{c['title']}\n{c['text']}" for c in chunks])
    if len(vectors) != len(chunks):
        raise ValueError("Wrong embedding count")
    for c, vector in zip(chunks, vectors, strict=True):
        if len(vector) != RAG["embedding_dim"]:
            raise ValueError("Wrong embedding dimension")
        c["embedding"] = json.dumps(vector, allow_nan=False, separators=(",", ":"))
    # The corpus is tiny: replace the complete public/current snapshot atomically.
    # Search sees either the previous snapshot or the new one; no duplicated versions.
    with (connect() if conn is None else nullcontext(conn)) as db:
        with db.transaction():
            db.execute("LOCK TABLE agent.knowledge_chunks IN SHARE ROW EXCLUSIVE MODE")
            db.execute("DELETE FROM agent.knowledge_chunks")
            with db.cursor() as cur:
                cur.executemany("""INSERT INTO agent.knowledge_chunks
                    (chunk_id, document_id, version, title, text, scope, status,
                     source_kind, source_path, source_line, char_start, char_end,
                     embedding_model, corpus_sha256, embedding)
                    VALUES (%(chunk_id)s, %(document_id)s, %(version)s, %(title)s,
                            %(text)s, %(scope)s, %(status)s, %(source_kind)s,
                            %(source_path)s, %(source_line)s, %(char_start)s, %(char_end)s,
                            %(embedding_model)s, %(corpus_sha256)s, %(embedding)s::vector)""", chunks)
    return {"documents": len({c["document_id"] for c in chunks}), "chunks": len(chunks),
            "embedding_dim": RAG["embedding_dim"], "corpus_sha256": chunks[0]["corpus_sha256"]}


def terms(text):
    return set(re.findall(r"\w+(?:-\w+)*", text.casefold(), flags=re.UNICODE))


def rerank(rows, query, mode="baseline", limit=None):
    if mode not in ("baseline", "candidate"):
        raise ValueError("Unknown retrieval mode")
    limit = RAG["top_k"] if limit is None else limit
    if not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("Search limit must be between 1 and 20")
    q = terms(query)
    weight = RAG["lexical_weight"] if mode == "candidate" else 0.0
    ranked = []
    for row in rows:
        r = dict(row)
        cosine = float(r["cosine_similarity"])
        lexical = len(q & terms(r["title"] + " " + r["text"])) / max(len(q), 1)
        r.update(lexical_score=lexical, score=(1 - weight) * cosine + weight * lexical)
        ranked.append(r)
    return sorted(ranked, key=lambda x: (-x["score"], x["document_id"], x["version"], x["chunk_id"]))[:limit]


def search_knowledge(query, mode="baseline", limit=None, conn=None, embedder=embed):
    query = query.strip()
    if not query or len(query) > 4000:
        raise ValueError("Search query must contain 1–4000 characters")
    vector = embedder([query])[0]
    if len(vector) != RAG["embedding_dim"]:
        raise ValueError("Wrong query embedding dimension")
    # No approximate index is necessary for 19 documents. Both modes see the same candidates.
    with (connect() if conn is None else nullcontext(conn)) as db:
        rows = db.execute(f"""SELECT {FIELDS}, 1 - (embedding <=> %s::vector) AS cosine_similarity
            FROM agent.knowledge_chunks
            WHERE scope = 'public' AND status = 'current' AND embedding_model = %s""",
            (json.dumps(vector, allow_nan=False, separators=(",", ":")), RAG["embedding_model"])).fetchall()
    return rerank(rows, query, mode, limit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ingest")
    sub.add_parser("models")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--mode", choices=("baseline", "candidate"), default="baseline")
    args = parser.parse_args()
    if args.command == "models":
        result = [{"name": m.get("name"), "digest": m.get("digest")} for m in model_tags()]
    elif args.command == "ingest":
        initialize()
        result = synchronize(read_documents())
    else:
        result = search_knowledge(args.query, mode=args.mode)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
