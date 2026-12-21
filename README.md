# Perpetual Investment Research AI Agent

Course project for MLOps: a long-running AI workflow that prepares source-grounded research cards for Russian public companies.

## Current scope

The first version receives an annual report for one company. If the evidence is insufficient, it requests consolidated IFRS statements for the same year, prepares a draft card, waits for a human decision, and records the approved version. The user remains responsible for any investment decision.

Temporal is selected as the workflow engine. The MVP has an idempotent job intake, controlled workflow contract, human-event API, test publication registry, structured logs, and FIFO/round-robin admission policy. Local Temporal recovery, lifecycle, load, and observability checks have been executed; see `РЕЗУЛЬТАТЫ ПРОВЕРОК.md`.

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
again and verifies that both jobs complete without losing their route.

```powershell
.\scripts\demo-worker-restart.ps1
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
- `ОТЧЁТ ПО ЗАДАНИЮ.md` — final report: guarantees, measurements, limitations, and answers required by the assignment.

Local source documents and personal investment data are excluded from Git.
