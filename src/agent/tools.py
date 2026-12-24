import json
from pathlib import Path

from src.rag.index import VectorIndex
from src.rag.search import search


TOOLS = [{
    "type": "function",
    "name": "search_regulations",
    "description": (
        "Search corporate regulations for a specific project-control question. Returns "
        "up to three excerpts with source filenames. Results may be incomplete or unavailable."
    ),
    "parameters": {
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 2000}},
        "required": ["query"],
        "additionalProperties": False,
    },
    "strict": True,
}]


def _error(kind: str, message: str) -> dict:
    return {"status": "failed", "fragments": [], "error": {"type": kind, "message": message}}


def search_regulations(query: str) -> dict:
    try:
        index = VectorIndex(Path(__file__).resolve().parents[2] / "data/chroma_db")
        fragments = [
            {"text": item["text"], "source": item["source"],
             **{key: item[key] for key in ("clause", "section_number", "section_title", "scope") if key in item}}
            for item in search(index, query, top_k=3)[:3]
        ]
        if not fragments:
            return _error("regulations_unavailable", "Поиск не вернул нормативных фрагментов.")
        return {"status": "completed", "query": query, "fragments": fragments}
    except Exception as error:
        result = _error(
            "regulations_unavailable",
            "Нормативный поиск недоступен. Проверьте непустой индекс и доступ к OpenAI Embeddings.",
        )
        result["error"]["exception_type"] = type(error).__name__
        return result


def execute_tool(name: str, arguments: str) -> dict:
    """Validate the sole allowed tool and dispatch to a fixed Python function."""
    if name != "search_regulations":
        return _error("unknown_tool", "Запрошенный инструмент не поддерживается.")
    try:
        if not isinstance(arguments, str) or len(arguments) > 12000:
            raise ValueError("Invalid arguments")
        values = json.loads(arguments)
        if not isinstance(values, dict) or set(values) != {"query"}:
            raise ValueError("Expected query only")
        query = values["query"]
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError("Invalid query")
    except (ValueError, TypeError):
        return _error("invalid_arguments", "Нужен непустой текст query длиной до 2000 символов.")
    result = search_regulations(query)
    result["query"] = query
    return result
