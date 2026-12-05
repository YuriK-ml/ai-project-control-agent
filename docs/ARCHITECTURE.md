# Architecture

## Product boundary

**AI Project Control Agent** is the working operational intelligence layer; the envisioned **AI Project Control Platform** adds analysis at program, portfolio and PMO levels. The principle is **"Keep your PMIS. Add AI-powered project control."**

The current repository has **one Project Agent implementation**, not a hierarchy of interacting specialized agents. The Streamlit application offers two separate modes:

- **Agent control**: a bounded tool-using Responses API loop for project-control analysis and validated management issues.
- **Manual analysis**: the retained single-model-request workflow with optional, user-selected RAG and human-triggered draft-letter preparation.

Both analytical modes are read-only with respect to PLAN-R and Project Server. A separate human-operated SMTP transport submits reviewed letters; it is not an agent tool. Source data are local JSON exports. A read-only Project Server export script is available; live corporate connectivity has not been exercised. No continuous ingest is implemented.

## Current data flow

```mermaid
flowchart TD
    P[Local PMIS JSON exports] --> A[Source-specific adapter]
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
    MA --> F[Shared management result]
    F -->|User action| L[Saved project letter drafts]
    R -->|User action| L
    R --> H[Human review]
    L --> H
```

## Modules and responsibilities

| Module | Responsibility |
| --- | --- |
| `src/adapters/planr/adapter.py` | Read WBS, relations, attributes, EPS and resolve schedule names |
| `src/adapters/project_server/adapter.py` | Local Project Server catalog, tasks, hierarchy, standard fields and Tasklinks |
| `tools/export_project_server.ps1` | Read-only paginated export with current-user Windows authentication and staged publication |
| `src/canonical/model.py` | In-memory `ProjectSchedule`, items, versions and typed dependencies |
| `src/workflows/schedule_actuality.py` | Deterministic due-date / progress-status findings |
| `src/agent/context.py` | Canonical schedule array, shared analysis date, findings and optional user task |
| `src/agent/runner.py` | Agent-loop orchestration, model/tool rounds, bounded calls |
| `src/agent/tools.py` | Only currently registered tool: read-only `search_regulations` |
| `src/agent/result.py` | Strict management-result contract, evidence-identity validation and text rendering |
| `src/agent/trace.py` | Technical / semantic events, token counts, status, per-run JSON |
| `src/agent/analyzer.py` | Existing one-request manual analysis |
| `src/agent/letters.py` | Project-scoped drafts from any saved report; separate immutable-run-linked draft files |
| `src/rag/` | DOCX extraction, embeddings, ChromaDB index and retrieval |
| `streamlit_app.py` | Both modes, knowledge-base panel, display and manual actions |
| `app.py` | Existing manual command-line analysis; not the agent-loop CLI |

## Project identity, schedule facts and uncertainty

`ProjectSchedule` includes `version_id`, human-readable name, items and *within-schedule* dependencies. A PLAN-R dataset must provide nonempty relations identifying a single version. EPS resolves PLAN-R schedule labels. Work references use (`version_id`, `item_id`); item codes are display identifiers and may repeat between schedules.

Project Server uses `ProjectUid` as the compatibility `version_id`; it is not a separate
version entity. `ProjectSchedule.source_system` defaults to `planr` and is set to
`project_server` by its adapter. Run-level `projects[]` metadata includes this source and
safe source-specific completeness/date/status semantics. `management_result` is unchanged.
Older archived project metadata without source fields remains valid without migration.

Task hierarchy is reconstructed from outline positions and validated levels, independently
of project identity. Only standard mapped fields enter the model. Actual and custom fields
never enter context or reports. Baseline dates map to target fields by business rule, without
claiming approval. Unzoned server dates remain naive; only run/assessment times are UTC.
Project Server statuses are computed from progress; they are not independent source facts.

`ScheduleItem.is_external`, `source_version_id` and `external_item_id` preserve external-task
identity. `ProjectSchedule.own_items` excludes external placeholders from owned counts.
Existing checks skip external items before applying unchanged rules. Context lists owned
work in `schedule` and external identities in `external_tasks`; issue validation accepts only
owned IDs. Internal links use `ScheduleDependency`; external links retain whitelisted raw
identity/lag fields in `external_dependencies`. No cross-project graph is constructed.
Missing endpoints, ambiguous IDs and malformed hierarchy fail explicitly. Invalid progress
remains absent and is counted in source quality metadata. Partial Tasklink exports are marked
in context, with explicit prompt limitations on absence-of-links or impact conclusions.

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
- `overall_actions[]`: genuinely common actions without duplicating project recommendations.
- `projects[]`: exactly one result per selected `version_id`, with Python-confirmed `name`,
  model-assigned `status` and `assessment`, UTC `assessed_at`, and `issues[]`.
- Each issue contains `title`, project-local `references`, `facts`, `management_assessment`,
  `priority`, `priority_reason`, `uncertainty`, `recommended_action`, `normative_sources`
  and Python-added UTC `observed_at`.

The model schema excludes names and timestamps; Python adds them after checking complete
project coverage and exact source identities. An empty issue list does not imply project
success. Cross-project issues are not supported. Both modes use `src/agent/result.py`.

`validate_result()` checks shape, source/project identifiers and regulatory-source presence. This is **structural and reference validation**, not automatic verification of every claim in generated prose. Empty `issues[]` is allowed. Agent results do not trigger draft generation, messaging or PMIS mutations.

## Trace and state

Every manual or agent run produces `data/analysis_runs/<run_id>.json` with analysis date, selected project identities, UTC timestamps, status, `management_result`, exact version-grouped `control_findings`, metrics and applicable technical/semantic events. No duplicate text result or full source schedules/documents are persisted. Missing usage metrics are null; LLM token totals exclude unavailable embedding usage. Writes flush and atomically replace a temporary file. This file is **a per-run trace**, not a database of stable problem identities or longitudinal project status. The trace directory is Git-ignored.

The UI stores the current result in `st.session_state`. Manual and agent results remain separate session snapshots; letters are loaded from their own run-linked JSON files. The local ChromaDB regulatory index persists between sessions.

No PostgreSQL persistence, problem-state lifecycle, general approval-history ledger, multi-run deduplication or automatic follow-up exists. The simple current per-letter human decisions are stored separately.

The shared Streamlit renderer displays current and archived management results. The
**«Архив анализов»** view reads only validated new-format JSON, newest first, before any
fixture loading or knowledge-base initialization. It needs no API key or source schedule.
Corrupt files are isolated. Old `data/agent_runs/` files are neither migrated nor deleted.
Diagnostics remain in JSON rather than the main report. Archive viewing may explicitly request draft letters using only its saved JSON; viewing alone never calls a model.

New run metadata also records the exact `analysis_request` and configured `rag_mode`
(manual `enabled`/`disabled`, agent `auto`), separately from measured RAG call counts.
One shared report header displays these values. `load_run()` accepts older current-format
reports lacking either parameter without populating guesses or rewriting files.

## Manual mode (retained compatibility)

The manual `analyze_project()` performs a single model request using the same schema and validation as the agent. RAG is enabled by default in the UI, can be disabled, retrieves up to three fragments and must succeed for a RAG-enabled manual run. Simple service events and real metrics are saved without manufacturing an agent trace.

The shared **«Письма по проектам»** section is used for completed manual and agent reports,
including archive views. **«Подготовить письма»** makes a separate model call only if drafts
are absent. `generate_letters(run)` accepts the saved report rather than canonical schedules.
Each project receives only its own saved assessment, issues and control findings. No PLAN-R
reads, schedule reanalysis or RAG searches are performed. Missing evidence leads to a request
for clarification, not invented facts. The original analysis JSON is never rewritten.

Drafts persist atomically as `data/analysis_letters/<run_id>.json`, with `run_id`, UTC
`prepared_at`, model, measured input/output/total tokens (null when unavailable), and a
complete list of version-scoped letters with Python-confirmed names, subjects and bodies.
A short-lived per-run lock prevents simultaneous duplicate generation. Existing sets are
validated and read before checking API access; regeneration is not implemented. Human edits and SMTP results are stored separately from these immutable AI drafts.
Invalid sets are reported without overwriting them or changing the source report.

## Human approval and SMTP boundary

The analysis/agent architecture is unchanged. AI analyzes data and generates recommendations;
AI draft generation still requires a button. A person chooses a directory recipient, edits
the final text and explicitly selects defer, reject, or approve-and-send. The agent has no
mail tool and cannot approve or initiate SMTP delivery.

The implementation is ordinary Python functions independent of Streamlit:

| Module | Responsibility |
| --- | --- |
| `src/mail/recipients.py` | Load/add/edit stable ID, name and single-email directory entries |
| `src/mail/actions.py` | Load decisions, save deferral/rejection, reserve and record explicit approval/submission |
| `src/mail/smtp.py` | Validate environment settings, construct UTF-8 EmailMessage and use verified SMTP SSL |
| `src/mail/storage.py` | Atomic JSON publication and OS file locks on Windows/POSIX |

Streamlit only renders records, accepts user input and invokes these functions. Decisions
are not derived from widget/session state. Callers supply saved run/draft dictionaries;
no source schedules, model analysis or RAG are needed. The future VPS caller may configure
environment/path arguments and reuse the functions, but no server, REST API, scheduler or
additional process is implemented now.

`data/mail_recipients.json` is a list of `{id,name,email}` with no project/role mapping.
`data/letter_actions/<run_id>.json` contains per-version subject/body, recipient ID/name/email
as of the decision, state, UTC decision time and one send-attempt record. Original analysis
and AI draft files are immutable. Atomic writes and a short-lived OS lock serialize updates;
locks release on process exit. Malformed records fail closed rather than triggering a send.

Before networking, approval persists `sending` with the exact final message and recipient.
After a positive SMTP acceptance it records `sent`. A failure to persist the final result
leaves `sending`, so refresh or process restart cannot duplicate submission. Explicit SMTP
rejections are `send_failed`; a lost connection after submission is `send_unknown`. A failed
letter is editable and explicitly retryable only when transport evidence proves non-acceptance:
no message submission started, or a specific negative protocol reply was received. Generic
SMTP errors/timeouts during submission remain uncertain. Legacy records without phase metadata
qualify only by unambiguous refusal types such as SMTPAuthenticationError. `sent`, `sending`,
`send_unknown`, unclassified failures and `rejected` remain blocked. There are no automatic
retries or resets. Before a new explicitly approved attempt, the previous failure is retained
in the letter’s `previous_attempts` list; `send_attempt` identifies the latest attempt.
Deferral or rejection after a safe failure retains that same failure history.
SMTP acceptance is not recipient-delivery confirmation. The saved recipient snapshot remains
unchanged when an address-book entry is edited. Other letters retain independent decisions.

Settings are `SMTP_HOST`, configurable `SMTP_PORT` (default 465), `SMTP_USER`,
`SMTP_PASSWORD`, `SMTP_FROM`, loaded through the existing `.env` mechanism. Only one To,
no CC/BCC/attachments. Missing configuration disables submission while preserving viewing
and decision storage. SMTP error records contain exception types, not credentials or raw
server error responses. Real mail and OpenAI calls are mocked in all tests.

The feature assumes trusted local use. A public deployment must put sending behind user
authentication; that authentication and server deployment are deliberately out of scope.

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
