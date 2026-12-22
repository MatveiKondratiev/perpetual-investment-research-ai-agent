# Long-Running Agent Harness — Final Report

## 1. Implemented scenario

The project is a local research assistant for a Russian public company. It
accepts an annual report and, when necessary, IFRS statements; extracts
page-addressable PDF evidence; asks an LLM to choose a permitted next action;
creates a draft research card; waits for a human decision; and registers the
approved result in a test publication registry.

The coursework focus is the durable route around the LLM, not the quality of
an investment conclusion. The user remains responsible for any investment
decision.

## 2. Environment and reproducibility

| Component | Implementation |
| --- | --- |
| Workflow engine | Temporal Server `1.28.1` |
| API and worker | Python `3.11`, FastAPI, Temporal Python SDK |
| Job projection | PostgreSQL `16.6` |
| Real model | University-hosted `qwen3.8-27b` |
| Local infrastructure | Docker Compose |

All library versions are pinned in `pyproject.toml`. The Qwen token is stored
only in ignored `.env`. Start the local stack with:

```powershell
.\scripts\run-local.ps1
```

Run unit tests and lint with:

```powershell
.\scripts\check.ps1
```

The latest local check completed with `61 passed` and no lint violations.

### Delivery semantics and reproduction commands

There is no separate message broker in this Temporal-based stack. Temporal
persists Workflow commands, Signals, Activity task dispatch, retries, and
timers in its event history. Activity execution is treated as *at least once*:
an Activity can be run again after an uncertain failure. The application makes
the resulting external publication idempotent with `publication_key` and
makes incoming human events idempotent with `Event-Id`.

The repository contains executable PowerShell scenarios, rather than manual
instructions, for the required failures and load:

```powershell
.\scripts\demo-publication-retry.ps1   # lost acknowledgement / duplicate publication
.\scripts\demo-worker-restart.ps1      # worker recovery
.\scripts\demo-human-events.ps1        # approval, revision, rejection, cancel, deadline
.\scripts\demo-bounded-retry.ps1       # retry budget
.\scripts\run-admission-experiments.ps1 # FIFO vs round-robin load experiment
```

## 3. State and durability

| Data | Storage | Guarantee |
| --- | --- | --- |
| Workflow history, timers, event waiting, Activity retries | Temporal history | Route resumes after a worker restart |
| Logical job and idempotency key | PostgreSQL | The same `(tenant_id, idempotency_key)` does not create a second job |
| PDF references | Read-only `DATA EXAMPLES` collection | The worker can re-read the same input |
| Draft before approval | Workflow state, exposed by query | A human can inspect the current version |
| Final external effect | Test publication registry | A stable `publication_key` prevents a second logical publication |

Temporal and the publication registry do not share a transaction. Therefore the
project does not claim exactly one physical HTTP call. A lost acknowledgement
may cause a repeat call, but the same `publication_key` creates only one
logical publication.

## 4. Lifecycle and external-event contract

```text
QUEUED → RUNNING → WAITING_EVENT(approval) → SUCCEEDED
                       ├→ revision → RUNNING → WAITING_EVENT
                       ├→ rejected
                       └→ cancelled

deadline → TIMED_OUT; exhausted retry budget → FAILED
```

`POST /jobs/{job_id}/events` accepts an `Event-Id` header and event payload.
The API supplies the trusted `job_id` from the URL and `tenant_id` from the
stored job. Each event ID is processed once. A terminal job returns
`ignored_terminal` for a late event and cannot reopen or republish.

Approval is correlated with a specific draft version using `approval_id`.
Cancellation has a named `POST /jobs/{job_id}/cancel` endpoint. Cancellation
applies at workflow boundaries: an already running external Activity may
finish, but no later step is started after the cancellation is processed.

The controlled agent can select only one of three actions:
`CREATE_DRAFT`, `REQUEST_MATERIAL`, or `STOP`. The route allows one material
request and two draft revisions.

## 5. Recovery and idempotency evidence

| Scenario | Observed result |
| --- | --- |
| Real LLM run | Two HeadHunter PDFs → Qwen → draft in `WAITING_EVENT / approval` |
| Worker restart while waiting and during an Activity | Workflow route survived and continued after worker restart |
| Lost acknowledgement after publication | Registry returned `503` after persistence; Temporal retried and registry returned `200` without a second logical publication |
| Repeated transient failure | Three bounded attempts, then terminal `FAILED` |
| Requested material | A safe PDF reference was added, evidence was extracted again, and a draft was created |

The real-model evidence is documented separately in
[`results/real_llm_run.md`](./results/real_llm_run.md). Real LLM behaviour is
not mixed with deterministic recovery or load experiments.

## 6. Lifecycle measurements

| Metric | Result |
| --- | ---: |
| Approval → `SUCCEEDED`, n=10, p50 | 422 ms |
| Approval → `SUCCEEDED`, n=10, p95 | 474 ms |
| Cancellation during a deliberately delayed step → `CANCELLED` | 5,040 ms |
| Registry calls after lost acknowledgement | 2 (`503`, then `200`) |
| Registry calls under permanent failure | 3, then `FAILED` |
| Duplicate logical publications | 0 |

The cancellation latency follows the deliberately configured five-second
Activity delay. The system does not interrupt a running Activity; it prevents
the next route step. Raw samples are in
[`results/lifecycle/event_latency.csv`](./results/lifecycle/event_latency.csv).
Worker-restart latency samples are generated by
`scripts/demo-worker-restart.ps1` into `results/recovery/restart_latency.csv`.
The latest run measured 5,302 ms to resume a job that was waiting for approval
and 42,409 ms to resume a job interrupted during an Activity. The second value
includes detection and retry of the interrupted Activity.

## 7. Backpressure and fair scheduling

A singleton durable `AdmissionWorkflow` grants permits before expensive PDF,
LLM, and publication Activities. It uses a global concurrency limit of three,
a per-tenant limit of two, and a bounded queue of 120 by default. A permit is
released before the workflow waits for human approval.

The deterministic experiment compares FIFO and round-robin on the same three
seeds, three tenants, two job classes (`short` about 1 second and `long` about
10 seconds), and three phases: steady load, burst, and recovery.

| Policy | p95 waiting time for smaller tenants | Throughput |
| --- | ---: | ---: |
| FIFO | 111–121 s | 0.52 jobs/s |
| Round-robin | 71–77 s | 0.46 jobs/s |

Round-robin improves burst waiting time for less active tenants at the cost of
lower throughput and longer waits for the overloaded tenant. It is not
universally faster; it is fairer under this workload. Raw CSV and the full
aggregation are in [`results/admission/`](./results/admission/).

Scheduling is non-preemptive at Activity boundaries. A short job cannot
interrupt an already running long step. `priority` is stored with each job but
does not change permit order in this MVP: adding priority without starvation
protection would make the policy less honest.

## 8. Responsibilities: infrastructure versus application code

| Temporal provides | Application code provides |
| --- | --- |
| Durable event history, workflow replay, Activity retries, durable timers, Signals, worker recovery | State model, retry limits, idempotency keys, late-event handling, fault injection, FIFO/round-robin policy, resource limits |

## 9. Direct answers to the required questions

**Where is job state stored?** The intake record and idempotency key are in
PostgreSQL. The durable state of the long-running route is in Temporal history.

**What happens between a state update and publication of the next event?** A
workflow replay reconstructs its durable state. An external effect may be
called again after an uncertain acknowledgement, so the receiver deduplicates
by `publication_key`.

**Which operations may repeat, and how are retry consequences limited?** PDF,
LLM, and registry Activities may repeat after a failure. Temporal limits them
to three attempts with backoff. Publication retries reuse the same logical key.

**How are cancellation, deadline expiry, and completion races resolved?** The
first terminal transition persisted by the workflow wins. Later signals are
visible no-ops. Cancellation is checked before each next Activity; a running
Activity may finish at its boundary.

**What ensures fairness, and what happens during sustained overload?** The
durable admission workflow applies global and per-tenant limits and can use
round-robin across tenants. Once the bounded queue is full, new work receives
the explicit `REJECTED_OVERLOAD` outcome.

**Which guarantees come from infrastructure and which from the application?**
Temporal provides durable orchestration, replay, retries, timers, and Signals.
The application defines allowed transitions, idempotency, external effect
deduplication, admission policy, and its limits.

## 10. Limitations

- This is a local MVP without cloud deployment or a graphical interface.
- The real Qwen run was performed separately; failure and load scenarios use
  deterministic simulators for reproducibility.
- A physical LLM or registry call can repeat after a lost response; only the
  logical publication is deduplicated.
- The university endpoint does not expose pricing, so no monetary cost is
  claimed; the number of calls is reported instead.
