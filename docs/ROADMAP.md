# Roadmap

**Keep your PMIS. Add AI-powered project control.**

The competition project remains **AI Project Control Agent**. Its planned evolution is **AI Project Control Platform**: multi-level intelligence over established PMIS, not a mandatory hierarchy of autonomous agents. This roadmap describes **intentions, not delivered functionality or guaranteed dates**.

## Near-term: finish one sustainable Project Agent

### 1. Structure overall project state

Extend the current validated management output (`summary` + `issues[]`) with a compact, evidence-backed structured project-health record. Cover the selected project's condition, relevant milestones, progress/date signals, limitations, uncertainty and source version/date. Do not treat an absence of issues as proof of project success.

Keep current reference validation and read-only operation intact; avoid unnecessary new persistence layers until record identities and lifecycle requirements are clear.

### 2. Complete one human-supervised action loop

Human review and SMTP submission of project letters are now implemented. Verification currently means SMTP acceptance, not recipient delivery or issue resolution. Extend evaluation toward a complete **Detect -> Propose -> Approve -> Act -> Verify** scenario:

- Detect a material issue or missing status.
- Propose one concrete and auditable follow-up.
- Request explicit human approval before external effects.
- Execute only an approved action through a limited, clearly identified tool.
- Verify the tool outcome and log it.

A local simulated action can be a valid demonstration step if identified as a simulation; never present it as real PMIS editing or email delivery. Expand tools only when their necessity is shown by the scenario.

### 3. Move toward proactive project control

After the supervised action path is stable, explore asking participants for missing information, follow-up of unresolved issues, timed reviews and event triggers. Manual start remains useful, and automated execution must obey the same approval and audit boundaries.

## Next: durable project intelligence

Design storage for stable project IDs, source version IDs, dated project-state snapshots, issue identity and lifecycle, action proposals, approvals, outcomes and trace references. PostgreSQL is a likely option, **not part of the current stack**.

Support multiple independent executions of the same Project Agent implementation, potentially on separate schedule groups, while controlling cost, freshness, duplicate issues and permissions. This is operational scalability, not a commitment to distinct agent species.

Evaluate cross-schedule dependencies and shared resource effects with explicit data linking and test scenarios. Do not infer cross-project impact from independently collected schedule facts.

## Platform expansion: on-demand multi-level analysis

Higher-level analysis should primarily use **structured Project Agent output**, not open and reprocess all schedule details. It must also use contextual information beyond project issue lists:

- **Programs:** goals, joint outcomes, inter-project relationships and milestones.
- **Portfolios:** strategic objectives, value contributions, initiative membership and priorities; a project may contribute to more than one portfolio.
- **PMOs:** area of project responsibility, corporate methodology, quality-of-governance signals; several PMOs may overlap in a company.

An upper-level report may request deeper project analysis when needed. LLM, RAG and tailored read-only tools may suffice; use a separate specialized agent loop **only if actual workflow requirements justify it**. Manual/on-demand upper-level analysis is an acceptable product design.

The current repository does **not** implement these levels.

## Integration and evaluation

- Harden live PLAN-R API connectivity, pagination and refresh; preserve the adapter/canonical contracts.
- Validate the implemented local Project Server adapter and read-only paginated exporter against refreshed corporate exports, real Windows authentication and cross-project endpoint shapes before extending inter-project analysis.
- Improve regulatory retrieval quality only against representative labeled queries; preserve source support and citation limitations.
- Add repeatable agent evaluations for control accuracy, prioritization, tool choices, cross-run consistency, latency, token use and actual measured cost.
- Keep corporate permissions, safe examples and auditability central to demo and eventual deployment.

## Championship deliverables

Prepare an authentic product demonstration using synthetic or expressly approved anonymized data; a concise pitch; current Agent Card, Business Canvas and Extended Concept; and explicit separation of implemented, tested and planned capabilities.

The latest externally shared concept documents are available in the [championship project folder](https://drive.google.com/drive/folders/1QvSTpUIiETx8VihGPDNdkkbU97skuQG4).

## Delivery discipline

One Project Agent is the engineering priority. Ship in small, testable increments. Retain the working manual analysis/letter path. Build additional agent processes or infrastructure **only** when a verified scenario requires them.
