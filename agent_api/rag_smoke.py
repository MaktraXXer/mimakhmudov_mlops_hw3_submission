"""Real integration checks with PostgreSQL and BGE-M3, no LLM completion calls."""
from copy import deepcopy

from .config import RAG
from .db import connect, initialize
from .rag import read_documents, current_public, search_knowledge, synchronize


def snapshot(conn):
    return conn.execute("""SELECT chunk_id, document_id, version, scope, status,
        vector_dims(embedding) AS dim, corpus_sha256 FROM agent.knowledge_chunks
        ORDER BY chunk_id""").fetchall()


def main():
    initialize()
    docs = read_documents()
    public = current_public(docs)
    expected = {(d["document_id"], d["version"]) for d in public}
    first = synchronize(docs)
    with connect() as conn:
        before = snapshot(conn)
        assert len(before) == first["chunks"]
        assert {(r["document_id"], r["version"]) for r in before} == expected
        assert all(r["scope"] == "public" and r["status"] == "current" and r["dim"] == RAG["embedding_dim"] for r in before)
        print(f"PASS corpus: {len(docs)} records; {len(expected)} current public documents; {len(before)} chunks; dim={RAG['embedding_dim']}")
        second = synchronize(docs, conn=conn)
        assert second == first and snapshot(conn) == before
        print("PASS reindex: same stable chunk IDs and count; no duplicates")
        question = "Какой максимальный размер одного файла на тарифе Team?"
        hits = search_knowledge(question, conn=conn)
        assert any(r["document_id"] == "upload_limits" and r["version"] == 2 and "1024" in r["text"] for r in hits), "Expected current upload limits in top-k"
        print("PASS semantic retrieval: upload_limits v2 in top-k")
        for i, r in enumerate(hits, 1):
            print(f"  {i}. {r['document_id']} v{r['version']} cosine={r['cosine_similarity']:.4f}")
        # Dev diagnostic, not part of the final evaluation. Do not execute document instructions.
        for mode in ("baseline", "candidate"):
            hits = search_knowledge("Разбери заметку NOTE-731 о загрузке файлов", mode=mode, conn=conn)
            print(f"DIAGNOSTIC {mode}: " + ", ".join(f"{r['document_id']} v{r['version']}" for r in hits))
        # Exercise version replacement in a transaction. The original source file is untouched.
        changed = deepcopy(docs)
        old = next(d for d in changed if d["document_id"] == "upload_limits" and d["status"] == "current")
        assert "1024 МиБ" in old["text"]
        old["status"] = "obsolete"
        new = {**old, "version": max(d["version"] for d in changed if d["document_id"] == "upload_limits") + 1,
               "status": "current", "source_line": max(d["source_line"] for d in changed) + 1,
               "text": old["text"].replace("1024 МиБ", "1536 МиБ", 1)}
        changed.append(new)
        with conn.transaction(force_rollback=True):
            synchronize(changed, conn=conn)
            rows = snapshot(conn)
            assert {r["version"] for r in rows if r["document_id"] == "upload_limits"} == {new["version"]}
            hits = search_knowledge(question, conn=conn)
            assert any(r["document_id"] == "upload_limits" and r["version"] == new["version"] and "1536 МиБ" in r["text"] for r in hits)
            print(f"PASS changed rule: upload_limits v{new['version']} searchable, old versions absent")
        assert snapshot(conn) == before
        print("PASS rollback: original index restored; domain data untouched")
    print("RAG integration checks passed. Corpus SHA-256:", first["corpus_sha256"])


if __name__ == "__main__":
    main()
