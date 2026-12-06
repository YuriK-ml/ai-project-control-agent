# AI Project Control Agent

**Keep your PMIS. Add AI-powered project control.**

AI Project Control Agent is an intelligent control layer over existing project-management systems (PMIS). It inspects one or several project schedules, identifies management-significant conditions, explains uncertainty and recommends follow-up actions. It does **not** replace the source PMIS.

The working MVP includes a **tool-using Project Agent** built with the OpenAI Responses API, plus a separate, retained **manual analysis workflow** and report-based draft letters in Streamlit. The Project Agent is the operational core of the envisioned **AI Project Control Platform**, a multi-level analytical layer for projects, programs, portfolios and PMOs. The higher levels are a product direction, **not** an implemented multi-agent system.

## Implemented capabilities

- Read local PLAN-R WBS/relations/EPS exports and Microsoft Project Server project/task/link exports through separate adapters.
- Normalize each schedule to an in-memory Canonical Project Model with version-scoped item references and typed *within-schedule* dependencies.
- Run deterministic Python checks for overdue incomplete work and completed-status/progress mismatches.
- Review one or several schedules on a common analysis date, optionally guided by a user's analysis request.
- **Agent control:** run a bounded LLM/tool loop; the model decides whether and when to call `search_regulations` rather than requiring the user to enable RAG for this mode.
- Return a validated management result with a schedule-level summary and structured issues: evidence, management assessment, priority and rationale, uncertainty, proposed action, and supported regulatory references.
- Persist per-run JSON traces with a run ID, tool and model events, tokens, status and structured findings under `data/analysis_runs/`.
- **Manual analysis:** produce the same project-scoped management result with one LLM request, optionally include user-enabled regulatory retrieval, then optionally prepare project-specific drafts from that saved report. Drafts can be reviewed and sent only through an explicit human-approved SMTP action.
- Build and query a locally persisted corporate DOCX knowledge base using OpenAI embeddings and ChromaDB.

The current agent toolset contains **one read-only tool**, `search_regulations`. Additional agent tools, autonomous messaging and writing to PMIS are **not implemented**. A separate human-controlled SMTP workflow is available for saved letters. Cross-schedule dependencies and shared-resource impact are not yet validated as end-to-end analytical functions.

## Architecture at a glance

```text
Local PLAN-R / Project Server exports
   -> PLAN-R adapter -> Canonical schedules -> Python findings
                                            |
                         +------------------+-------------------+
                         |                                      |
                  Agent control                           Manual analysis
                  Responses API loop                      One AI request
                  LLM chooses RAG tool                    User chooses RAG
                         |                                      |
             Shared management result                 Shared management result
                         |                                      |
             Run JSON + event trace                   Run JSON + optional drafts
                         |                                      |
                    Human review                           Human review

Approved DOCX -> ChromaDB index -> search_regulations (agent)
                               \-> optional retrieval (manual analysis)
```

| Component | Location |
| --- | --- |
| PLAN-R adapter and schedule discovery | `src/adapters/planr/adapter.py` |
| Project Server adapter and local discovery | `src/adapters/project_server/adapter.py` |
| Read-only Project Server exporter | `tools/export_project_server.ps1` |
| Canonical project model | `src/canonical/model.py` |
| Deterministic checks | `src/workflows/` |
| Shared model context | `src/agent/context.py` |
| Agent loop and tool dispatch | `src/agent/runner.py`, `src/agent/tools.py` |
| Management result schema and validation | `src/agent/result.py` |
| Run trace and JSON persistence | `src/agent/trace.py` |
| Manual analysis and letter drafts | `src/agent/analyzer.py`, `src/agent/letters.py` |
| Corporate RAG | `src/rag/` |
| Streamlit interface / existing CLI | `streamlit_app.py` / `app.py` |

See [Architecture](docs/ARCHITECTURE.md), [Current status](docs/MVP_STATUS.md), and [Roadmap](docs/ROADMAP.md).

## Local setup

Python 3.11 is the verified development environment.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

Set `OPENAI_API_KEY` in `.env` (or in the environment). The configured model is defined in `src/agent/analyzer.py` and shared by the analysis paths; your API account must have access to it. The embedding model is `text-embedding-3-small`. Model, embeddings and retrieval calls can incur API charges.

**Data are not bundled with the public repository.** Arrange approved test inputs before launching analysis:

```text
data/
  fixtures/planr/
    common/
      eps.json
      wbs-attributes.json
    schedule_01/
      wbs.json
      relations.json
    schedule_02/ ... 
    schedule_03/ ...
  documents/
    approved-regulation.docx
  chroma_db/
  analysis_runs/
  analysis_letters/
```

The UI knows the three PLAN-R directories (`schedule_01`–`schedule_03`) and discovers Project Server directories from its local project catalog. Each PLAN-R dataset must include nonempty relations with exactly one distinct `versionId`. PLAN-R names are resolved via EPS; Project Server names come from its project catalog. The canonical model can accept multiple schedules, but unbounded scale is not established: large inputs may exceed model context or cost limits. PLAN-R data are currently loaded from local JSON exports, not by a verified live synchronization service.

## Microsoft Project Server local exports

Use the existing agent and report contract for either source or a mixed selection. Project
Server `ProjectUid` occupies the compatibility field `version_id`; no separate version or
management-project hierarchy is inferred. Only projects with a local task export are offered.

```text
data/fixtures/project_server/
  projects.json
  <ProjectUid>/
    tasks.json
    task_links.json
    export_manifest.json
```

The adapter whitelists standard fields. `Actual*` and all custom fields are ignored.
`OutlinePosition`/`OutlineLevel` restore task parents. Baseline dates map to target dates;
this does not establish formal approval. Dates without an offset remain without a timezone,
and calendar-day comparisons do not shift them. Progress determines the computed status:
0 -> not_started, 0 < progress < 100 -> in_progress, 100 -> completed. Invalid progress
produces neither a fabricated percentage nor a status.

External task placeholders are retained with available source-project/task identifiers,
but excluded from owned work, findings and issue references. External links remain separate
identity evidence; full cross-project analysis is not implemented. Manifest completeness
flags are included in context and run metadata. A partial link export must not be interpreted
as a complete network. The current local development export contains 61 task records
(60 owned, one external) and 11 internal FS links; the link set is explicitly incomplete.

For a future complete read-only export, run in the corporate Windows environment under the
current authorized user (no credentials or corporate URL are stored in this repository):

```powershell
.\tools\export_project_server.ps1 `
  -BaseUrl 'https://your-server.example/pwa/_api/ProjectServer' `
  -ProjectUid '<ProjectUid>' `
  -OutputDirectory '.\data\fixtures\project_server'
```

`BaseUrl` is the REST ProjectServer API root, not merely the site URL. The script follows
all OData pages for projects, tasks and Tasklinks, fetches Start/End identities for every
link, and writes UTF-8 arrays plus an export manifest. There is no 11-link truncation.
Completeness means all returned pages and endpoints were successfully retrieved, not an
independent audit of server access restrictions. Publication is staged; failures preserve
the previous export. Live corporate authentication, response shapes and full cross-project
link behavior still require verification. The supplied 11 links suffice for current tests.

## Using Streamlit

Use **«Просмотр»** to switch between **«Новый анализ»**, **«Архив анализов»** and **«Настройки агента»**.

**Agent settings — «Настройки агента»**

1. Choose **«Новое задание»**, enter a name, select PLAN-R / Project Server schedules and choose an interval of 1, 3, 12 or 24 hours. An optional exact analysis task is limited to 2,000 characters and is independent of the manual-analysis task.
2. Click **«Создать задание»**. New jobs default to paused; check **«Включено»** explicitly to enable one. Choose a saved job to edit, pause/resume or delete it. Saving and opening settings never call OpenAI. Unavailable saved schedules are flagged.
3. **«Запустить сейчас»** uses the saved job parameters and today's local analysis date, including for a paused job. Save edits first. The same scheduler mechanism and unchanged Agent Loop are used by Streamlit and the scheduled CLI. A short session guard suppresses accidental repeated button clicks.
4. Each selected job shows its last start, next due time and result. **«Открыть отчёт задания»** opens its saved report; reports also remain in **«Архив анализов»**. Deleting a job does not delete reports or letters. The latest agent report is also shown independently of the selection. Technical traces remain in JSON.
5. The model still decides whether regulatory search is warranted. No agent RAG toggle or automatic mail generation/submission is added.

Configuration is stored in the Git-ignored `data/agent_settings.json` as `jobs[]`
(`id`, `name`, `schedules`, `interval_hours`, `analysis_request`, `enabled`). Execution
state is separate, in `data/agent_schedule_state.json`, keyed by job ID. It contains
last start/finish, next due time, status and archive run ID; timestamps remain UTC
and display in Moscow time. The shared `data/agent_settings.lock` is an OS process
lock, released on exit. All three local files are excluded from Git.

Legacy single-job settings are read without rewriting or automatic execution.
Their fields prefill a new, paused job editor. Explicit creation is required.
Missing configuration means no jobs and no automatic analysis. Invalid configuration
or state stops checking rather than guessing values.

The first due time is one interval after enabling a job. Changing its interval or
resuming it resets the due time from the save time. After any completed attempt
(including failure), the next time is one interval after finishing. A delayed poll
performs one run, not a backlog of missed intervals. Renaming or changing task text
keeps the existing due time. Run errors are recorded and other due jobs continue.
A durable `running` reservation precedes API calls; after a crash it becomes
`interrupted` on the next check and is deferred by one interval, avoiding immediate
replay with an unknown result. There is no exactly-once guarantee across a process
crash, nor a new retry queue.

Streamlit itself does not schedule background work. An external caller must invoke
`--run-due`. The process lock covers the full pass, so CLI passes, one-off job runs
and configuration edits cannot race; a competing CLI pass exits without new calls,
and the UI asks the user to retry later. Jobs run sequentially.

The implementation caps runs at **8 LLM requests** and **3 regulatory searches**; these are safety/expense limits, not target counts. Regulatory search failures can be reported and the agent can continue with available evidence. The current agent produces recommendations; it does not execute them.

**Manual analysis — «Провести анализ»**

1. Select schedules and date; **«Использовать RAG (корпоративные регламенты)»** is enabled by default and can be disabled for debugging.
2. Click **«Провести анализ»** and review the unified result: `summary`, `overall_actions` and `projects[]`.
3. Optionally click **«Подготовить письма»** to generate separate drafts from the saved analysis. Choose a recipient, review/edit the message, then defer, reject or explicitly approve SMTP submission.

Manual RAG retrieval is user-controlled and blocks that analysis when required evidence cannot be obtained. Letters are a separate explicit action available after either mode; the agent loop never generates them autonomously.

### Saved analysis archive

Switch **«Просмотр»** to **«Архив анализов»** and select a saved run (newest first).
The archive renders the same complete management report without model/retrieval calls or
reading schedule exports. Neither source fixtures nor an API key are needed for viewing.
Invalid files are reported individually; other reports remain accessible. The same **«Письма по проектам»** section is available for current and archived reports in either mode.
Click **«Подготовить письма»** only when a set has not yet been saved. Generation uses the saved
JSON alone: no source schedule exports, reanalysis or additional RAG searches. One draft per
project is saved in `data/analysis_letters/<run_id>.json`, separately from the immutable report.
The draft set contains its source run ID, UTC preparation time, model, available token counts
and letters with confirmed project names, subjects and bodies. Reopening or refreshing reads
existing drafts without an API key or another model call; regeneration is not offered. Drafts remain unchanged; human decisions and final messages are stored separately. SMTP submission requires an explicit approval click.

### Human-in-the-loop letters

The existing **«Письма по проектам»** section works for current manual/agent reports and
the archive. **«Подготовить письма»** is still the only way to request AI drafts. There
are no model or RAG calls while editing, choosing a recipient or making a decision.

1. Open **«Справочник адресатов»** to view, add or edit a name and a single email. Entries
   have stable IDs and are not associated with projects, roles or source systems.
2. For each letter, choose its recipient explicitly and edit the subject and body.
3. **«Отложить»** saves edits and the optional recipient for later continuation.
4. **«Отклонить»** records a terminal no-send decision.
5. **«Согласовать и отправить»** submits exactly the final message through SMTP SSL,
   only when recipient, content and configuration are valid.

Configure the existing local `.env` (see `.env.example`):

```env
SMTP_HOST=
SMTP_PORT=465
SMTP_USER=
SMTP_PASSWORD=
SMTP_FROM=
```

All four non-port settings are required; `SMTP_FROM` is a single sender email. The port
is configurable. Without SMTP settings, viewing, editing, deferral and rejection still
work. There is one To address, no CC/BCC, attachments, mass mailing or incoming mail.

`data/mail_recipients.json` stores the address book. `data/letter_actions/<run_id>.json`
stores each version's final subject/body, recipient ID/name/email snapshot, decision
and SMTP-attempt timestamps/results. Source analysis JSON and AI draft JSON never change.
Opening the same report in a new application session restores decisions from disk.
Changing the directory does not rewrite an already processed recipient snapshot.

States are `draft`, `deferred`, `rejected`, `sending`, `sent`, plus `send_failed` and
`send_unknown`. `sent` means the SMTP server accepted the message, **not guaranteed
recipient delivery**. A durable `sending` reservation is written before networking.
Interrupted/uncertain operations require manual checking and remain blocked, as do sent letters.
A definite non-acceptance (including SMTP authentication refusal) permits editing and an
explicit **«Повторить отправку»** click after fixing the cause. No automatic retries occur.
New attempts record the SMTP phase and retry eligibility; older failures qualify only for
unambiguous refusal types. Generic SMTP exceptions and timeouts after submission are not
assumed safe. Previous failures and their timestamps remain in `previous_attempts` alongside
the current `send_attempt`, in the same per-run action file.

Mail logic lives in ordinary `src/mail/` Python functions, with no Streamlit dependency
or session-state persistence. They can be reused by a future authorized server caller.
This MVP assumes trusted local use. A publicly accessible deployment must restrict
sending to an authenticated user; server mode, authentication and scheduling are not
implemented here. Address books, actions and `.env` are Git-ignored.

The interface formats execution, assessment, draft and mail-action timestamps in
`Europe/Moscow`, for example `06.12.2026, 01:54 МСК`. Missing or invalid times have
a safe placeholder. Stored UTC timestamps, logs, CLI behavior and the separate
calendar analysis date are unchanged.

Report headers show the analysis date, execution timestamps in Moscow time, mode, project names,
user task and configured RAG mode. New runs preserve the exact `analysis_request` (empty
string for the standard analysis) and `rag_mode`: `enabled`/`disabled` for manual runs,
`auto` for agent runs. This setting is separate from the measured `metrics.rag_calls`.
Older reports without these fields remain readable without migration or rewriting;
missing parameters are explicitly shown as not saved rather than inferred.

Each new manual or agent analysis writes one atomic JSON file in `data/analysis_runs/`.
It contains run metadata, selected project identities, the shared `management_result`,
`control_findings` grouped by version, measured metrics and applicable events. Project
`name` and UTC `assessed_at`, and issue UTC `observed_at`, are added by Python.
`analysis_date` is the schedule evaluation date, separate from execution timestamps.
Unknown token counts are `null`; measured totals cover LLM responses only and exclude
unavailable embedding usage. No duplicate `final_answer` or full input schedules/documents
are persisted. Old `data/agent_runs/` files are left untouched and are not opened or migrated.

The knowledge-base panel **«База знаний (RAG)»** offers separate DOCX indexing and test search. Indexing is explicit; the index persists across application restarts.

## CLI and tests

Run the existing Agent Loop independently of Streamlit or a browser, from the
repository root in Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m src.agent.cli --schedule schedule_02 --date 2026-12-05
.\.venv\Scripts\python.exe -m src.agent.cli --schedule schedule_01 schedule_02 schedule_03 --date 2026-12-05 --check
.\.venv\Scripts\python.exe -m src.agent.cli --schedule "project_server:<ProjectUid>" --date 2026-12-05 --check
.\.venv\Scripts\python.exe -m src.agent.cli --schedule schedule_02 "project_server:<ProjectUid>" --date 2026-12-05 --request "Review schedule execution and significant uncertainties"
```

Replace `<ProjectUid>` with an exported project's GUID. Both sources use the same
local fixture directories and adapters as Streamlit; no source refresh occurs.
`--schedule` is required and accepts one or several identifiers. Omit `--date` to
use the current local calendar date; `--request` is optional. The CLI loads the
root `.env`, prepares schedules and deterministic findings through the same
function as Streamlit, then calls the unchanged `run_agent()` once. Existing
LLM/RAG call limits apply. Normal analysis can incur OpenAI API charges.

`--check` only loads and validates inputs and runs deterministic checks, printing
item and finding counts. It makes no OpenAI calls and creates no analysis-run JSON.
Normal runs save the existing report envelope in `data/analysis_runs/<run_id>.json`
and print a short summary with names, date, issue/call counts and the saved path.
Errors and `failed`/`incomplete` agent results return a nonzero exit code. Neither
mode generates or sends letters, retries automatically, or starts a scheduler.

### Scheduled CLI and Ubuntu 24.04 systemd

Windows PowerShell, from the repository root:

```powershell
.\.venv\Scripts\python.exe -m src.agent.cli --run-due
.\.venv\Scripts\python.exe -m src.agent.cli --schedule schedule_02 --date 2026-12-05 --check
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`--run-due` reads all parameters from saved jobs; it cannot be combined with
`--schedule`, `--date`, `--request` or `--check`. With no due enabled jobs it makes
no OpenAI calls. It returns 1 for failed/incomplete jobs, 2 for configuration/storage
errors, and 0 for successful or empty checks (including a concurrent pass skipped
because the process lock is held). Existing single-run CLI commands are unchanged.
Running due jobs can incur normal OpenAI costs; no mail is sent automatically.

Two example units live in `deploy/systemd/`. They assume the repository and its
Linux virtual environment are already prepared at `/opt/ai-project-control-agent`,
with a dedicated existing `ai-agent` user. Adjust `User`, `WorkingDirectory` and
`ExecStart` if needed. That user needs read access to code, `.env`, fixtures and
knowledge data, plus write access to `data/` (including the existing RAG index).
Do not copy a Windows `.venv` to Linux; install `requirements.txt` into a Linux venv.
The Python CLI loads the root `.env`; credentials are not embedded in unit files.

After preparing those paths and permissions, installation is explicit:

```bash
cd /opt/ai-project-control-agent
sudo install -m 644 deploy/systemd/ai-project-control-agent.service /etc/systemd/system/
sudo install -m 644 deploy/systemd/ai-project-control-agent.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/ai-project-control-agent.service /etc/systemd/system/ai-project-control-agent.timer
sudo systemctl daemon-reload
sudo systemctl enable --now ai-project-control-agent.timer
systemctl list-timers ai-project-control-agent.timer
sudo journalctl -u ai-project-control-agent.service -n 50 --no-pager
# To stop automatic polling:
sudo systemctl disable --now ai-project-control-agent.timer
```

The timer requests a check each minute; Python decides which jobs are due. An
already active oneshot service is not started in parallel. `Persistent=true`
requests a check after missed timer activations, not a separate analysis for each
missed minute; see the [systemd timer documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).
No service installation or live Linux validation is performed by Windows tests.

The existing CLI uses the shared result contract and retains its fixed analysis date (`2026-11-14`); it is **not** a CLI entry point for `run_agent()`.

```powershell
.\.venv\Scripts\python.exe app.py --schedule schedule_01
.\.venv\Scripts\python.exe app.py --schedule schedule_01 schedule_02 schedule_03
.\.venv\Scripts\python.exe app.py --schedule schedule_01 --show-context
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Automated tests rely on synthetic schedules, temporary documents/indexes and mocked model services. See [Current status](docs/MVP_STATUS.md) for the scope of verification and observed manual agent runs.

## Limitations, data protection and next steps

- Analysis is triggered explicitly or by enabled interval jobs polled through `--run-due`, and is **read-only with respect to PMIS**. Reviewed letters can be explicitly submitted through SMTP. Event-driven monitoring, autonomous participant requests, PMIS mutation and follow-up verification are not implemented.
- Only within-schedule dependency interpretation has been exercised. The agent does not establish critical paths or cross-project impacts without supporting evidence.
- The current shared `management_result.summary` is an analytical overview, not yet a comprehensive structured project-health record for higher organizational levels.
- Strict schemas and identifier checks do not guarantee that every free-text management conclusion is factually correct. Human review remains necessary.
- RAG searches are approximate, DOCX extraction is incomplete for complex layouts, and real project data must be approved before being transmitted to external APIs.
- Sensitive fixtures, corporate DOCX, secrets, indexes and agent-run JSON are excluded from Git. Use synthetic or expressly approved anonymized material in public demonstrations.

Near-term priorities: richer structured project state, a controlled **Detect -> Propose -> Approve -> Act -> Verify** demonstration, and then scheduled/event-based monitoring as warranted. The long-term AI Project Control Platform uses retained structured project results plus strategy, program and PMO context for on-demand multi-level analysis; it does **not** require a separate autonomous agent at every level.

The championship's [Agent Card, Extended Concept and Business Canvas](https://drive.google.com/drive/folders/1QvSTpUIiETx8VihGPDNdkkbU97skuQG4) are maintained separately from repository technical documentation.
