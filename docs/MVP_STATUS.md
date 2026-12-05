# MVP Status

**Status as of 2026-12-05.** This page describes the current repository checkout; local commits may await publication to GitHub. Product motto: **Keep your PMIS. Add AI-powered project control.**

## Implemented in this repository

| Area | Verified code-level functionality |
| --- | --- |
| PLAN-R input | Load local WBS/relations/attributes/EPS JSON exports through the adapter |
| Project Server input | Local standard-field adapter, external identity retention, partial-link awareness; generic read-only paginated PowerShell exporter tested with mocks |
| Canonical representation | Version-scoped work items, schedule names and typed intra-schedule relations |
| Selection and user request | One or several configured schedules, shared date, optional analysis request |
| Deterministic controls | Overdue incomplete work; completed status inconsistent with progress |
| **Project Agent loop** | Responses API with model-selected tool calls, bounded by 8 model and 3 RAG calls |
| Agent tool | Read-only `search_regulations` search with up to three excerpts per invocation |
| **Management result** | Shared `summary`, `overall_actions`, per-project status/assessment and structured `projects[].issues[]` with facts, priorities, uncertainty, recommendations and references |
| **Trace** | Run ID, counts, tokens, technical/semantic events and JSON in `data/analysis_runs/` for both modes |
| Manual AI analysis | A one-request analysis using the shared management result contract |
| Manual RAG mode | User-controlled retrieval of three regulatory snippets, enabled by default |
| Corporate knowledge base | Approved DOCX ingestion, persistent local ChromaDB, embeddings and test search |
| Letters | User-triggered Russian drafts from any saved manual/agent report; separate run-linked persistence, offline reopening, explicit human review and SMTP SSL submission |
| Human mail decisions | Address book, persistent per-letter defer/reject/approve decisions, recipient snapshots and SMTP outcomes with explicit safe retries after proven non-acceptance; no autonomous sending or automatic retries |
| Interfaces | Streamlit supports both modes; existing CLI remains manual-only |
| Archive | Saved reports open without source fixtures, API keys or new model/retrieval calls; invalid files are isolated |
| Tests | Automated tests for adapters, schedules, RAG, agent logic, trace, references, letters and UI behavior |

There is **one working Project Agent**, not distinct Program/Portfolio/PMO agents. Calling the agent on multiple selected schedules does not by itself implement cross-project dependencies.

## Observed agent runs

On **2026-11-29**, control scenarios were exercised on locally supplied schedule data:

| Scenario | Schedules | Model calls | Regulatory searches | Tokens | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| Single schedule | 1 | 1 | 0 | 13,787 | 2 structured issues |
| Three schedules with tool use | 3 | 3 | 2 | 76,617 | 4 structured issues |
| Three schedules, final control run | 3 | 1 | 0 | 26,673 | 3 structured issues |

These are **observed runs**, not a reliability, cost or quality benchmark. The variation shows why repeatable evaluation is still needed. A completed run with zero RAG calls is valid: the model chose not to search regulations. Totals count all model calls in each run. No actual API dollar cost is asserted.

The automated suite can be invoked with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

It uses synthetic schedules, document fixtures, temporary indexes and API mocks; no paid external AI run is required. The table above records manual agent execution separately from automated test results. No fresh full-suite execution is claimed by this documentation update.

## Data and integration status

- PLAN-R ingest currently reads **saved local JSON API responses**. The adapter is implemented; end-to-end live API ingestion, authentication/pagination and scheduled synchronization still need integration work.
- RAG uses approved local corporate DOCX and ChromaDB. Retrieval is approximate and excerpts are not exhaustive.
- Individual dependencies are interpreted **inside** a schedule. Project Server external task/link identities are retained separately, without treating them as owned work. Cross-schedule dependencies and consolidated resources are not proven in the current experiments.
- The Project Agent returns recommendations and evidence; it does **not** autonomously send letters, request participant responses, change schedules or perform other external actions.
- The report-based letter generator is a separate user-initiated flow for both modes and the archive; it is not an autonomous Project Agent tool.
- Structured results and event traces are retained **per run in JSON**, not in PostgreSQL. There is not yet a stable project-status/issue-lifecycle database.
- A readable `summary` and prioritized issues are available. A comprehensive structured project-health snapshot for multi-level analysis remains a planned enhancement.

## Known limitations

Model outputs are checked for schema and exact reference validity, but their explanatory text still needs management review. Current and target dates are schedule fields, not confirmed actual dates or an approved baseline. Critical-path or cross-project impact should not be asserted without evidence.

The app requires manual initiation. Human approval and SMTP submission of reviewed letters are implemented separately from the agent. Recipient-delivery confirmation, incoming-mail processing, autonomous external execution, monitoring scheduler, event triggers, persistent issue resolution state, and upper-level program/portfolio/PMO analysis are not implemented.

Input size, API charges and retrieval quality constrain practical scale. Confidential project exports, corporate DOCX, local indexes, secrets and run traces are omitted from Git. Only synthetic or publication-approved anonymized data should be shown publicly.

## Immediate direction

1. Strengthen structured project state alongside issue reporting, so higher levels can reason about the status of **all** projects, including those without detected issues.
2. Implement one demonstrable human-supervised **Detect -> Propose -> Approve -> Act -> Verify** workflow, with actual and simulated actions clearly distinguished.
3. Add useful participant follow-up and later scheduled/event-driven monitoring within explicit permission and safety boundaries.
4. Prepare a judged demo, pitch and repeatable evaluations; then extend the storage and multi-level analytical capabilities without requiring a fixed multi-agent hierarchy.

See the [Roadmap](ROADMAP.md) for delivery priorities and [Architecture](ARCHITECTURE.md) for system boundaries.
