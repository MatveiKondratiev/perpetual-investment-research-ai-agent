# Perpetual Investment Research AI Agent

Course project for MLOps: a long-running AI workflow that prepares source-grounded research cards for Russian public companies.

## Current scope

The first version receives an annual report for one company. If the evidence is insufficient, it requests consolidated IFRS statements for the same year, prepares a draft card, waits for a human decision, and records the approved version. The user remains responsible for any investment decision.

Temporal is selected as the workflow engine. The MVP has an idempotent job intake, controlled workflow contract, human-event API, test publication registry, structured logs, and a durable FIFO/round-robin admission workflow. Local Temporal recovery, lifecycle, load, and observability checks are documented in `РЕЗУЛЬТАТЫ ПРОВЕРОК.md`.

## Architecture and state model

```text
HTTP API → PostgreSQL (job + idempotency key)
    │
    └→ Temporal ResearchWorkflow ─→ PDF / Qwen Activities
              │                         │
              │                    AdmissionWorkflow permits
              │
              ├→ waits for human Signal
              └→ test publication registry
```

Temporal persists the route, timers, event waiting, and retry history.
PostgreSQL persists the logical intake record. PDF/Qwen/registry calls are
Activities because they have external effects and may be retried.

```text
QUEUED → RUNNING → WAITING_EVENT(approval) → SUCCEEDED
                   ├→ revision → RUNNING
                   ├→ rejected
                   └→ cancelled

deadline → TIMED_OUT; exhausted bounded retry → FAILED
```

The agent can only choose `CREATE_DRAFT`, `REQUEST_MATERIAL`, or `STOP`.
The route limits material requests to one and revisions to two.

## Local start

```powershell
.\scripts\run-local.ps1
```

The first start downloads container images for Temporal and PostgreSQL.

Then open:

- API health: `http://localhost:8000/health`
- Temporal UI: `http://localhost:8080`

`docker compose down` stops the services but keeps the database volume. To remove local test data as well, use `docker compose down -v`.

## Local checks

```powershell
.\scripts\check.ps1
```

## External event contract

`POST /jobs/{job_id}/events` accepts a decision through an `Event-Id` header
and a JSON body such as `{"event_type":"APPROVED","approval_id":"..."}`.
The API adds the trusted `job_id` from the URL and `tenant_id` from the stored
job before it signals Temporal. The workflow processes each `Event-Id` once.
Late events for a terminal job return `ignored_terminal` and never reopen or
republish the job.

When a draft is waiting, `GET /jobs/{job_id}` returns its exact `approval_id`.
An `APPROVED` event must contain that value; an approval for another draft is
ignored. `POST /jobs/{job_id}/cancel` is the named cancellation operation and
uses the same `Event-Id` deduplication contract.

If the agent requests an additional source, `MATERIAL_SUBMITTED` carries a
safe local PDF reference, for example:

```json
{
  "event_type": "MATERIAL_SUBMITTED",
  "material": {
    "source_id": "ifrs-2025",
    "kind": "IFRS_STATEMENTS",
    "relative_path": "HeadHunter/2025/ifrs-2025.pdf"
  }
}
```

The workflow adds that reference to its durable source set and extracts the
evidence again before asking the agent for the next action.

The MVP is not a general-purpose chatbot. It uses the submitted question only
as context for a source-grounded investment-research card about the specified
company. The agent must stop rather than answer an unrelated question. The
standard question is:

```text
Что в представленных материалах подтверждает, ослабляет или меняет инвестиционный тезис компании?
```

If the submitted material or question is outside that boundary, the response
explains that the service accepts investment research for the specified company
and asks for an annual report.

## Durable admission

Before each expensive PDF, LLM, or publication Activity, a research workflow
requests a permit from the singleton `AdmissionWorkflow`. That workflow keeps
the policy state in Temporal history, applies a global limit of 3, a per-tenant
limit of 2, and a queue limit of 120 by default. It releases the permit before
waiting for a human decision. Policy and limits are configured through
`ADMISSION_POLICY`, `ADMISSION_GLOBAL_LIMIT`, `ADMISSION_TENANT_LIMIT`, and
`ADMISSION_QUEUE_LIMIT`.

`priority` is stored with every job but does not change permit order in the
current MVP. Scheduling is non-preemptive at Activity boundaries: a short job
cannot interrupt a long step that has already started.

## Lifecycle demo

After the local stack is running, this creates a HeadHunter job, waits until
the workflow requests approval, sends the approval event, and verifies the
single successful publication:

```powershell
.\scripts\demo-lifecycle.ps1
```

## Recovery demo

This test stores a publication but makes the registry return one `503`, as if
the acknowledgement had been lost. Temporal retries the Activity with the same
publication key; the registry accepts the retry without creating another
publication.

```powershell
.\scripts\demo-publication-retry.ps1
```

## Worker restart recovery

This proof kills only the local Worker container while a job is waiting and
while a draft Activity is intentionally delayed. It then starts the Worker
again and verifies that both jobs complete without losing their route. It also
writes two recovery-latency samples to `results/recovery/restart_latency.csv`.

```powershell
.\scripts\demo-worker-restart.ps1
```

## Requested material route

This deterministic check makes the workflow request a PDF, submits one safe
local reference, re-extracts evidence, and reaches a draft. It does not call
Qwen, so it remains reproducible outside the university network.

```powershell
.\scripts\demo-material-request.ps1
```

## Durable admission of real jobs

This check reduces the global permit limit to one and starts three real jobs.
It verifies that jobs visibly wait for an admission permit before their costly
step, then all progress after permits are released.

```powershell
.\scripts\demo-durable-admission.ps1
```

## Lifecycle measurements

This writes raw approval and cancellation latency samples to
`results/lifecycle/event_latency.csv` and prints p50/p95.

```powershell
.\scripts\measure-lifecycle-metrics.ps1
```

## Bounded retry

This test makes every registry request fail before persistence. The workflow
retries exactly three times, then reaches `FAILED` instead of looping forever.

```powershell
.\scripts\demo-bounded-retry.ps1
```

## Structured trace

This demonstration creates one test job and prints its correlated worker events
by `job_id`, without document content or secrets.

```powershell
.\scripts\demo-observability.ps1
```

## FIFO versus fair queue

The deterministic experiment does not call Qwen or require Docker. It writes
raw CSV for FIFO and round-robin policies, three fixed seeds, three tenants,
and short/long jobs.

```powershell
.\scripts\run-admission-experiments.ps1
```

## Repository map

- `ПАСПОРТ ПРОЕКТА.md` — product purpose, scope, and decisions.
- `ПРОДУКТОВАЯ ПРОРАБОТКА.md` — user scenario and card contract.
- `ОБЗОР, РЕТРОСПЕКТИВА И ПЛАНИРОВАНИЕ.md` — sprint history and plan.
- [GitHub Project](https://github.com/users/MatveiKondratiev/projects/2/views/1) — live board with movable issues.
- `БЭКЛОГ.md` — board rule and transition criterion.
- `ТЕХНИЧЕСКОЕ ПРОЕКТИРОВАНИЕ.md` — state model, durable workflow guarantees, API, and test plan.
- `РЕШЕНИЕ ПО ОРКЕСТРАТОРУ.md` — the recommendation for the workflow engine.
- `РЕЕСТР РЕШЕНИЙ.md` — accepted decisions, recommendations, and open questions.
- `ПЛАН РЕАЛИЗАЦИИ.md` — implementation sequence after the orchestrator is approved.
- `КАРТА СООТВЕТСТВИЯ ЗАДАНИЮ.md` — requirement-to-experiment traceability for the course rubric.
- `СПЕЦИФИКАЦИЯ ЭКСПЕРИМЕНТОВ.md` — reproducible recovery and fairness/load experiment plan.
- `РЕЗУЛЬТАТЫ ПРОВЕРОК.md` — observed results and concise conclusions for the defense.
- `ОТЧЁТ ПО ЗАДАНИЮ.md` — Russian working version of the final report.
- `REPORT.md` — final English report: guarantees, measurements, limitations, and answers required by the assignment.

Local source documents and personal investment data are excluded from Git.
