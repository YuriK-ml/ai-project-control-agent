# Architecture

## Product boundary

**AI Project Control Agent** is the working operational intelligence layer; the envisioned **AI Project Control Platform** adds analysis at program, portfolio and PMO levels. The principle is **"Keep your PMIS. Add AI-powered project control."**

The current repository has **one Project Agent implementation**, not a hierarchy of interacting specialized agents. The Streamlit application offers two separate modes:

- **Agent control**: a bounded tool-using Responses API loop for project-control analysis and validated management issues.
- **Manual analysis**: the retained single-model-request workflow with optional, user-selected RAG and human-triggered draft-letter preparation.

Both are read-only with respect to PLAN-R and have no communications transport. Source data are local JSON exports. No verified continuous PLAN-R API ingest is present.

## Current data flow

```mermaid
flowchart TD
    P[Local PLAN-R JSON exports] --> A[PLAN-R adapter]
    A --> C[Canonical schedules in memory]
    C --> W[Deterministic Python checks]
    C --> X[Shared analysis context]
    W --> X
    X --> M{Mode}
    M --> AC[Project Agent loop]
    M --> MA[Manual AI analysis]
    D[Approved DOCX] --> I[Local ChromaDB index]
    I -->|Tool request when needed| AC
    I -->|Optional user-enabled retrieval| MA
    AC --> V[Schema and reference validation]
    V --> R[Structured management issues and summary]
    R --> T[Run ID and JSON trace]
    MA --> F[Four-section manual report]
    F -->|User action| L[Separate letter drafts]
    R --> H[Human review]
    L --> H
```

## Modules and responsibilities

| Module | Responsibility |
| --- | --- |
| `src/adapters/planr/adapter.py` | Read WBS, relations, attributes, EPS and resolve schedule names |
| `src/canonical/model.py` | In-memory `ProjectSchedule`, items, versions and typed dependencies |
| `src/workflows/schedule_actuality.py` | Deterministic due-date / progress-status findings |
| `src/agent/context.py` | Canonical schedule array, shared analysis date, findings and optional user task |
| `src/agent/runner.py` | Agent-loop orchestration, model/tool rounds, bounded calls |
| `src/agent/tools.py` | Only currently registered tool: read-only `search_regulations` |
| `src/agent/result.py` | Strict management-result contract, evidence-identity validation and text rendering |
| `src/agent/trace.py` | Technical / semantic events, token counts, status, per-run JSON |
| `src/agent/analyzer.py` | Existing one-request manual analysis |
| `src/agent/letters.py` | Separate project-scoped letters from the manual result |
| `src/rag/` | DOCX extraction, embeddings, ChromaDB index and retrieval |
| `streamlit_app.py` | Both modes, knowledge-base panel, display and manual actions |
| `app.py` | Existing manual command-line analysis; not the agent-loop CLI |

## Project identity, schedule facts and uncertainty

`ProjectSchedule` includes `version_id`, human-readable name, items and *within-schedule* dependencies. A dataset must provide nonempty relations identifying a single version. EPS resolves schedule labels. Work references use (`version_id`, `item_id`); item codes are display identifiers and may repeat between schedules.

Each schedule gets its own deterministic findings; the model receives the full canonical schedules together and may also inspect items not flagged by Python. Current/target schedule dates must not be silently treated as actual dates or approved baseline dates. Parent/summary values may be aggregated or stale. Dependencies have supplied type and lag; critical-path effects are not derived.

Joint multi-schedule analysis **is implemented**, but automatic discovery of *cross-schedule* dependencies, organization-wide resource constraints or true multi-project impact **is not yet validated**.

## Agent loop and tool use

The Project Agent's `run_agent()` calls the OpenAI Responses API with:

1. A shared schedule context and agent instructions.
2. A strict management-result JSON schema.
3. A declared `search_regulations(query)` tool, which the LLM **chooses to invoke only when useful**.
4. Returned tool observations appended to the next model request; the final answer is produced when no further function calls are made.

Limits are `MAX_LLM_CALLS = 8` and `MAX_RAG_CALLS = 3`. The implementation uses `store=False` and passes encrypted reasoning content within an in-memory run history. It does not persist hidden reasoning. Tool dispatch checks the tool name and arguments. When regulatory search fails or has no results, no requirement is invented; the agent can finalize with uncertainty.

The accepted agent result contains:

- `summary`: readable management overview for the selected schedules.
- `issues[]`: `title`, exact `references`, confirmed `facts`, `management_assessment`, `priority` (high / medium / low), `priority_reason`, `uncertainty`, `recommended_action` and `normative_sources`.
- `projects[]`: project IDs and display names added by Python after validation.

`validate_result()` checks shape, source/project identifiers and regulatory-source presence. This is **structural and reference validation**, not automatic verification of every claim in generated prose. Empty `issues[]` is allowed. Agent results do not trigger draft generation, messaging or PMIS mutations.

## Trace and state

Every agent run produces `data/agent_runs/<run_id>.json` with analysis date, schedule/finding counts, timestamps, status, model/tool call counts, token totals, `management_result`, technical events, semantic events and a user-facing text rendering. This file is **a per-run trace**, not a database of stable problem identities or longitudinal project status. The trace directory is Git-ignored.

The UI stores the current result in `st.session_state`. The manual mode separately stores the latest manual result and draft letters in session state. The local ChromaDB regulatory index persists between sessions.

No PostgreSQL persistence, problem-state lifecycle, approval ledger, multi-run deduplication or automatic follow-up exists yet.

## Manual mode (retained compatibility)

The manual `analyze_project()` performs a single model request with four arrays: `attention_required`, `analysis`, `missing_information`, `recommended_checks`. Optional RAG is explicitly selected in the UI, retrieves up to three fragments and must succeed for a RAG-enabled manual run.

After a successful manual analysis, **«Подготовить письма»** makes a separate model call to produce project-specific drafts. Multi-version observations are excluded from individual letter inputs to prevent accidental cross-project contamination. Drafts remain unsent.

## Corporate RAG and security

The regulatory subsystem reads approved DOCX paragraphs/tables, builds chunks (up to 1,000 characters, 200 overlap), creates OpenAI embeddings, and stores the vector index locally in ChromaDB. The knowledge-base index is built through an explicit UI action, not recreated on every agent run. Tool searches return up to three snippets with filenames. A source or clause may be cited only when supported by a returned excerpt.

Schedule exports, DOCX sources, local indexes, secrets and agent traces are excluded from the repository. Outbound model/embedding requests can include organizational data, so approved datasets and access controls are required before deployment. Public demonstrations must use synthetic or publication-approved anonymized content.

## Target platform: multi-level analysis, not mandatory multi-agent orchestration

The platform's **future** structured storage is expected to separate stable project identity from source version, analysis run, project-health snapshot, issue, issue lifecycle and action/audit records. PostgreSQL is a candidate, **not an installed dependency**.

Upper levels normally consume prepared Project Agent results rather than re-reading schedules:

- **Program**: project contributions, shared milestones and cross-project dependencies toward program outcomes.
- **Portfolio**: project/program contributions to strategic objectives, priorities and material risks.
- **PMO**: projects within an office's responsibility, applicable governance requirements and recurring management issues.

Projects can belong to multiple analytical groupings; multiple PMOs can have overlapping areas of interest. Each level needs its own strategy/goal documents, membership and relationship data; project issues **alone** cannot establish strategic performance. Upper-level analysis can be invoked on demand using LLM/RAG and tools; separate agent loops are optional if the requirements justify them. A request for deeper evidence may be routed back to a project-level review.

None of these upper-level functions is implemented by the current repository.

## Near-term engineering focus

Keep the single Project Agent stable, add an adequately **structured overall project state** (not only issue lists), and demonstrate a controlled **Detect -> Propose -> Approve -> Act -> Verify** path. Actual external actions require human confirmation and explicit integrations; a local demo action must be labeled as a simulation. Scheduled/event-triggered runs and further PMIS adapters follow only after the action and data contracts are sound.
