"""Archive projections; never infer incident identity from similar wording."""

import json
import re
from collections import Counter
from datetime import date

from src.agent.trace import list_runs


def archive_rows(directory):
    runs, errors = list_runs(directory)
    rows = []
    for run in runs:
        if run["status"] != "completed":
            continue
        metadata = {p["version_id"]: p for p in run["projects"]}
        for project in run["management_result"]["projects"]:
            source = metadata[project["version_id"]].get("source_system", "unknown")
            rows.append({"project_key": (source, project["version_id"]),
                         "name": project["name"], "run_id": run["run_id"],
                         "analysis_date": run["analysis_date"],
                         "assessment": project["assessment"], "issues": project["issues"]})
    return rows, len(errors)


def select_rows(rows, projects, start, end):
    if start > end:
        raise ValueError("Invalid date interval")
    return [r for r in rows if r["project_key"] in projects
            and start <= date.fromisoformat(r["analysis_date"]) <= end]


def summarize(rows):
    priorities = Counter()
    repeated = {}
    occurrences = []
    for row in rows:
        for issue in row["issues"]:
            priorities[issue["priority"]] += 1
            entry = {"project": row["name"], "run_id": row["run_id"],
                     "analysis_date": row["analysis_date"], "title": issue["title"],
                     "priority": issue["priority"], "action": issue["recommended_action"]}
            occurrences.append(entry)
            # An exact textual/reference signature is only a repeated formulation,
            # never a claim that an incident persists or has been resolved.
            signature = (row["project_key"], issue["title"],
                         json.dumps(issue["references"], sort_keys=True, ensure_ascii=False))
            repeated.setdefault(signature, []).append(entry)
    return {"projects": len({r["project_key"] for r in rows}),
            "runs": len({r["run_id"] for r in rows}),
            "issue_occurrences": len(occurrences), "distinct_formulations": len(repeated),
            "priorities": dict(priorities), "issues": occurrences,
            "repeated": [entries for entries in repeated.values()
                         if len({e["run_id"] for e in entries}) > 1]}


def search_archive(rows, query, limit=5):
    """Small, transparent lexical search. No embeddings or persistent index."""
    tokens = set(re.findall(r"[^\W_]{3,}", query.casefold()))
    ranked = []
    for row in rows:
        for issue in row["issues"]:
            text = "\n".join([issue["title"], *issue["facts"], issue["management_assessment"],
                              issue["recommended_action"]])
            words = set(re.findall(r"[^\W_]{3,}", text.casefold()))
            score = len(tokens & words)
            if score:
                ranked.append((score, {"kind": "archive", "source": row["name"],
                                      "run_id": row["run_id"], "analysis_date": row["analysis_date"],
                                      "title": issue["title"], "text": text[:2400]}))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in ranked[:max(0, min(limit, 10))]]
