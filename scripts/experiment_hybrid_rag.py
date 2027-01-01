"""Isolated BM25 / existing embeddings / RRF experiment; never opens the live index.

Run with --index PATH --output PATH. Missing query embeddings require --allow-api.
Only the two fixed queries are embedded, in one batch; no generative model is used.
The parent copies the index and checks its hashes; Chroma runs in a child process
so Windows releases all handles before the temporary copy is removed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

QUERIES = [
    "Найди управленческие проблемы по проектам ИТ-0167-A и ИТ-0167-Б: просроченные работы, отклонения сроков, нулевой прогресс и межпроектные зависимости. Найди также положения корпоративных нормативных документов о контроле графиков, корректирующих действиях и пересмотре сроков проектов",
    "Какие действия должен выполнить руководитель ИТ-проекта на стадии „Реализация“ при выявлении существенных отклонений сроков, необходимости корректирующих мероприятий и перепланирования графика проекта?",
]
from src.rag.hybrid import BM25, fuse, tokenize


def fingerprint(directory):
    return {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(directory).rglob("*")) if p.is_file()}


def signature(row):
    return (row["source"], row["chunk"], row["part"], row["text"])


def compact(row, rank):
    return {"rank": rank, **{k: row[k] for k in (
        "id", "source", "clause", "section_number", "section_title", "scope", "part", "kind",
        "distance", "bm25_score", "rrf_score", "found_by") if k in row},
        "excerpt": row["text"][:500]}


def worker(args):
    from dotenv import load_dotenv
    from src.rag.index import EMBEDDING_MODEL, VectorIndex, openai_embeddings
    from src.rag.loader import CHUNK_SCHEMA
    from src.rag.search import search

    index = VectorIndex(args.index)
    collection = index.collection()
    assert collection.count() == 785, "Expected the existing 785-chunk index"
    assert collection.metadata.get("chunk_schema") == CHUNK_SCHEMA
    assert collection.metadata.get("embedding_model") == EMBEDDING_MODEL
    raw = collection.get(include=["documents", "metadatas"])
    records = [{"id": identity, "text": text, **metadata}
               for identity, text, metadata in zip(raw["ids"], raw["documents"], raw["metadatas"])]
    assert len(records) == 785 and len({r["id"] for r in records}) == 785
    lookup = {signature(row): row for row in records}
    assert len(lookup) == len(records), "Ambiguous chunk identity"
    cache = json.loads(args.embedding_cache.read_text(encoding="utf-8")) if args.embedding_cache.exists() else {}
    keys = [hashlib.sha256((EMBEDDING_MODEL + "\n" + q).encode()).hexdigest() for q in QUERIES]
    missing = [i for i, key in enumerate(keys) if key not in cache]
    calls = 0
    if missing:
        if not args.allow_api:
            raise RuntimeError("Query vectors are missing; explicitly pass --allow-api for one embeddings batch")
        load_dotenv(ROOT / ".env")
        vectors = openai_embeddings([QUERIES[i] for i in missing])
        calls = 1
        for i, vector in zip(missing, vectors):
            cache[keys[i]] = vector
        args.embedding_cache.parent.mkdir(parents=True, exist_ok=True)
        args.embedding_cache.write_text(json.dumps(cache), encoding="utf-8")
    bm25 = BM25(records)
    report = {"chunks": len(records), "documents": sorted({r["source"] for r in records}),
              "embedding_model": EMBEDDING_MODEL, "chunk_schema": CHUNK_SCHEMA,
              "embedding_api_calls": calls, "new_query_vectors": len(missing),
              "parameters": {"candidates_per_method": 20, "rrf_k": 60, "bm25_k1": 1.5, "bm25_b": 0.75},
              "controls": [compact(r, 0) for r in records if r["clause"] in ("4.2.1.3.2", "6")],
              "queries": []}
    for query, key in zip(QUERIES, keys):
        index.embed = lambda texts, q=query, k=key: [cache[k]] if texts == [q] else (_ for _ in ()).throw(ValueError("Unexpected embedding input"))
        retrieved = search(index, query, top_k=20)
        semantic = [{**lookup[signature(row)], "distance": row["distance"]} for row in retrieved]
        lexical = bm25.rank(query)
        hybrid = fuse(semantic, lexical)
        rankings = {"embeddings": semantic, "bm25": lexical, "hybrid": hybrid}
        report["queries"].append({"query": query,
            "top10": {method: [compact(r, i) for i, r in enumerate(rows[:10], 1)] for method, rows in rankings.items()},
            "candidates": {method: [compact(r, i) for i, r in enumerate(rows[:20], 1)] for method, rows in rankings.items()},
            "control_positions": {method: [compact(r, i) for i, r in enumerate(rows, 1)
                if r["clause"] in ("4.2.1.3.2", "6")] for method, rows in rankings.items()}})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("chunks", "embedding_api_calls", "new_query_vectors")}, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--embedding-cache", type=Path, required=True)
    parser.add_argument("--allow-api", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args)
        return
    index_path = args.index.resolve()
    if any(p.resolve().is_relative_to(index_path) for p in (args.output, args.embedding_cache)):
        raise ValueError("Experiment output/cache must be outside the source index")
    if args.output.resolve() == args.embedding_cache.resolve():
        raise ValueError("Report and embedding cache must use different files")
    before = fingerprint(args.index)
    with tempfile.TemporaryDirectory(prefix="rag-hybrid-") as temp:
        snapshot = Path(temp) / "index"
        shutil.copytree(args.index, snapshot)
        command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--index", str(snapshot),
                   "--output", str(args.output.resolve()), "--embedding-cache", str(args.embedding_cache.resolve())]
        if args.allow_api:
            command.append("--allow-api")
        try:
            subprocess.run(command, check=True)
        finally:
            if before != fingerprint(args.index):
                raise RuntimeError("Source index changed during experiment")
    print("Source index unchanged; experiment used a disposable local copy.")


if __name__ == "__main__":
    main()
