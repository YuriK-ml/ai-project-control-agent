import re

from src.rag.index import EMBEDDING_MODEL, VectorIndex
from src.rag.loader import CHUNK_SCHEMA


def search(index: VectorIndex, query: str, top_k: int = 3) -> list[dict]:
    if not query.strip():
        raise ValueError("Введите запрос для поиска.")
    if top_k <= 0:
        raise ValueError("Число результатов должно быть положительным.")
    collection = index.collection()
    count = collection.count()
    if not count:
        raise ValueError("Индекс пуст. Нажмите «Построить индекс».")
    if collection.metadata.get("embedding_model") != EMBEDDING_MODEL:
        raise ValueError("Модель embeddings изменилась. Перестройте индекс.")
    if collection.metadata.get("chunk_schema") != CHUNK_SCHEMA:
        raise ValueError("Индекс несовместим с текущим форматом. Перестройте индекс по проверенным TXT.")
    options = {}
    clause = re.search(r"(?:\bпункт(?:а|е)?\s+|\bп\.\s*)(\d+(?:\.\d+)*)(?![\w.])", query, re.I)
    if clause:
        exact = collection.get(where={"clause": clause[1]}, include=[], limit=count)
        if exact["ids"]:
            options["where"] = {"clause": clause[1]}
            count = len(exact["ids"])
    result = collection.query(
        query_embeddings=index.embed([query]),
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"],
        **options,
    )
    return [
        {"text": text, "source": metadata["source"], "distance": distance,
         **{key: metadata[key] for key in ("clause", "section_number", "section_title", "scope", "chunk", "part", "kind")}}
        for text, metadata, distance in zip(
            result["documents"][0], result["metadatas"][0], result["distances"][0]
        )
    ]
