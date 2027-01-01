# AI Project Control Agent — User Guide

**Version 1.0.0 — first release for pilot operation.**

## 1. General information

AI Project Control Agent supports project execution control: it analyses schedules, dependencies and deviations and produces management findings. People make decisions; the agent does not modify the source PMIS.

Open https://aiprjctrl.korobkovhub.ru/ and enter the credentials provided to you. The `full` role permits runs, job editing, external API searches and letter actions. `read_only` permits viewing, archive search and reading your own saved history; paid and modifying operations are blocked.

RU/EN changes interface labels, not schedules, saved reports or answers. The main sections are **Agent → Additional → Project Intelligence**. **User Guide** beside RU/EN opens this guide in a new tab without resetting the application. The guide page includes a **Download PDF** link.

A short explanation of the selected section appears below the main menu. The current menu component does not support individual hover tooltips for its options.

## 2. Agent

### 2.1. Job selection and parameters

In **Agent**, open **Control job** and select an existing Job or **New job**. The list shows its name, interval and state.

Under **Job parameters**, enter the following in order:

1. **Job name** and **Control interval**: every hour, every 3, 12 or 24 hours.
2. One or more PLAN-R or Microsoft Project Server **Schedules**.
3. **Report language**: Russian or English. For a saved job, this is independent of RU/EN.
4. An optional **Analysis request** specifying management priorities. Leave it blank for standard analysis.
5. **Enabled** if scheduled control is required. A new job is initially disabled.

Click **Create job** or **Save job**. Saving does not run analysis. Changing any saved job parameter disables **Run now** until changes are saved. Unsaved fields of the selected job survive navigation within the current session without automatically changing stored settings; preservation after F5 is not guaranteed. **Delete job** first requests confirmation with the job name: **Cancel** keeps the job; **Delete** removes its settings and schedule. Saved reports and letters remain.

### 2.2. RAG, execution and status

Agent has no manual RAG switch: Agent Loop decides whether to search regulations. Check index availability under **Additional → Knowledge base (RAG)**. Zero RAG calls can be valid; a nonzero count means tool invocations, not document count or a guarantee of supporting evidence.

**Run now** performs one analysis using saved parameters and today's date. Save edits first. A paused job can also run once.

For scheduled control, enable and save the job. Execution with the browser closed also requires an active server timer. Check the last and next runs, final status and **Open job report**. Interface timestamps use Moscow time; the analysis date is a separate calendar date.

The shared daily limit is **10 started Agent Loop attempts**, including errors and scheduled runs. Enabled jobs are paused when the limit is reached. The counter resets on the next Moscow calendar day, but jobs must be enabled manually. This is not a total financial limit for all application features.

## 3. Additional

### 3.1. Reports

Select a **Report** by time and job name. Older records show **Archived analysis**. **Open job report** in a job opens its latest result.

In the **Management report**, review the overall conclusion and **Overall management actions**, followed by project assessments, issue priorities, **Confirmed facts**, **Management assessment**, **Priority rationale**, **Uncertainty**, **Recommended action** and regulatory references. **Actual RAG calls** counts tool invocations; a failed search may also count. RU/EN preserves the report language and source names.

In **Project letters**, click **Prepare letters** to create one draft per project in the report language. Select a recipient, review the subject and body, then choose **Defer**, **Reject** or **Approve and send**. Sending requires explicit confirmation and configured SMTP; analysing a project or opening the letter page does not send mail.

Regenerating drafts requires confirmation and replaces earlier drafts and decisions; it does not send letters. A confirmed unsuccessful send can be retried manually. `sent` cannot be resent; an uncertain outcome requires checking mail manually first. **Manage reports** supports explicitly confirmed deletion of selected reports and associated letters. These actions are unavailable to `read_only`.

### 3.2. Project schedules

Select one project. The table shows WBS, hierarchy, names, dates without times, rounded progress, status and the external-task flag. Summary tasks are bold. You can sort, scroll, resize and hide columns. The table view remains when switching adjacent tabs within the current session; preservation after F5 is not guaranteed.

This is a read-only view of the current export without a new analysis. It may differ from a historical report. Dependencies are considered in analysis; the viewer does not recalculate links, lags, the critical path or schedules and is not a Gantt chart editor.

### 3.3. Knowledge base (RAG)

The knowledge base uses reviewed TXT prepared from DOCX and text-based PDF, as well as already reviewed text documents. Index status shows availability and chunk count. **Search documents** retrieves regulatory excerpts for the entered query. Each result appears in a separate collapsed panel labelled with its number, document and provision number when identified. Expand it to read the complete original excerpt with its context.

**Build index** creates a new version from the prepared TXT files. It becomes active only after success; failure preserves the previous index. Search uses an embeddings API, and building the index is also separately chargeable. Both operations require `full`; do not rebuild unnecessarily. For document updates, see [Preparing documents and updating the RAG knowledge base](https://github.com/YuriK-ml/ai-project-control-agent/blob/main/docs/RAG_UPDATE_GUIDE_EN.md).

Enter the search query in the multiline field to edit or copy long text. The draft and selected excerpt count survive navigation within the session; F5 may reset an unsent draft. Search runs only through **Search documents**. Expand **Regulatory search history** for the current login’s last 20 successful queries, Moscow timestamps and excerpt counts. **Open** restores the query and settings without running a search. History persists between sessions separately from Project Intelligence; retrieved text is not stored in it.

## 4. Project Intelligence

### 4.1. Search and AI consultations

The independent unit of archive search and selection is a **management issue (Issue)** from a saved report, rather than the whole report. An Issue contains related task references, confirmed facts, management assessment, priority rationale, uncertainty and the recommended action. Open the full report to review all fields. Issues selected with checkboxes are used as materials for the AI consultation within the context limits.

1. Choose **Information sources**: **All sources**, **Corporate regulatory documents** or **Project report archive**. Documents contain regulatory provisions; the archive contains historical AI assessments, not independently verified facts.
2. Enter a **Search query** specifying what to find. For regulations, select **Number of regulatory excerpts**: 3, 5, 10 or 15; the default is 10. **Hybrid regulatory search** is enabled by default, combining meaning and keywords. Turn it off for standard semantic search. This affects only regulations in Project Intelligence.
3. Click **Search sources**. Each click clears the current **Question for AI** and suggested draft, including repeated searches; the search query, settings and saved consultations remain. This searches without generating an AI answer. Archive search is available to `read_only`; regulatory search may use a paid embeddings API and requires `full`.
4. Review original excerpts. Archive results are grouped by project → dated analysis → issues, with 20 per page. **Sort order** offers newest analysis date first or relevance. The report ID is in a tooltip; **Open saved report** opens the complete result.
5. Check **Include in AI context** only for the materials needed. Expanding details is independent; selections survive page and section changes.
6. Enter a **Question for AI** describing what to explain from the selected materials. It is not filled automatically and can be edited independently without clearing selection. **Suggest a question from selected materials** previews a template-based draft using the topic and selected material types, without an LLM call. **Replace with suggested question** explicitly copies the draft into the field; you can then edit it.
7. Click **Generate AI answer**. It is disabled without selection, with an empty AI question or without permission. There is no hidden repeat search: only selected materials and the AI question are used.
8. Read the answer below. **Sources used** expand separately: reference numbers match verified IDs, and text comes from the saved original excerpt.

Changing the search query, sources, search mode or excerpt count makes the earlier selection stale: search again. Editing the AI question does not. Context allows up to 10 materials, 4,000 characters each and 24,000 including metadata. If exceeded, the actual material size or total size is shown. Deselect materials; an oversized material must be excluded. There is no silent truncation.

**AI consultations: X of 10 used** is the current-session limit on generative attempts, separate from Agent Loop runs. Started requests that fail count; preparation errors do not. Regulatory search has a separate limit of 10 attempts per session. Opening history does not consume these limits.

The collapsible **History** block contains **Search queries** and **AI consultations**. It stores the last 30 unique query/settings combinations and 30 successful answers with the excerpts actually used. **Open** on a query restores its text and settings without searching; click **Search sources** to repeat it. **Open** on a consultation displays the saved answer, time and sources without API calls, even if the knowledge base later changes. **Close preview** hides only the opened consultation without deleting it or changing the current query, materials or AI question. Opening another consultation replaces the previous preview.

History survives F5, new sessions and application restarts. It belongs to the verified Basic Auth login: shared credentials mean shared history, not privacy for separate people. Do not enter secrets. An old answer is not treated as current for a new question or a different material selection.

### 4.2. Portfolio Analytics

Only the placeholder **Future functionality. Portfolio analytics is under development** is available. No tables, calculations or conclusion generation run here.

## 5. Frequently asked questions and limitations

- **Why did the agent not use RAG?** It chooses the tool when needed. No call is not itself an error; check whether the conclusion is justified.
- **Why is the required provision ranked lower?** Semantic ranking does not guarantee first place. Refine the query, excerpt count or a known provision number and read the provisions themselves.
- **Why is the AI button disabled?** You need current results, selected materials, a nonempty AI question and `full` access.
- **Why does an archive differ from a schedule?** The archive preserves a past analysis; the viewer shows the latest export. Similar wording does not prove that an incident continued or was resolved.
- **What do call limits mean?** The agent's daily limit, session consultations and regulatory search are counted separately; they are not one spending budget.
- **What should I do after an error?** Read the stage and code. Avoid unnecessary paid retries. If history saving fails, copy the answer; a damaged history file is not overwritten. Ask the administrator to check access, API, index or storage.

Data comes from local exports. The system does not calculate the critical path, calendar rescheduling or resource optimisation. Management findings, regulatory justification and letters require human review.
