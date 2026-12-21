"""Reproducible FIFO versus round-robin admission experiment.

This is deliberately a deterministic simulator, not a load test of Qwen or
PDF extraction. It isolates the scheduling policy required by the assignment:
three tenants, two job classes, bounded capacity, steady/burst/recovery phases
and seeds that can be replayed exactly.
"""

from __future__ import annotations

import argparse
import csv
import heapq
import random
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median

from investment_agent.admission import AdmissionController, AdmissionPolicy, AdmissionState, PermitRequest

SHORT_SECONDS = 1.0
LONG_SECONDS = 10.0
TENANTS = ("tenant-a", "tenant-b", "tenant-c")


@dataclass(frozen=True, slots=True)
class LoadJob:
    request_id: str
    tenant_id: str
    job_class: str
    created_at: float

    @property
    def duration_seconds(self) -> float:
        return SHORT_SECONDS if self.job_class == "short" else LONG_SECONDS


@dataclass(frozen=True, slots=True)
class JobMetric:
    job_id: str
    tenant_id: str
    job_class: str
    created_at: float
    admitted_at: float | None
    started_at: float | None
    finished_at: float | None
    outcome: str
    wait_ms: int | None
    run_ms: int | None
    attempts: int


@dataclass(frozen=True, slots=True)
class SystemMetric:
    time: float
    queue_length: int
    active_slots: int
    completed: int
    rejected: int


@dataclass(frozen=True, slots=True)
class SimulationResult:
    jobs: tuple[JobMetric, ...]
    system: tuple[SystemMetric, ...]


def build_workload(seed: int) -> tuple[LoadJob, ...]:
    """Return the same 88-job input stream for a given seed."""

    rng = random.Random(seed)
    jobs: list[LoadJob] = []
    serial = 0

    # Steady: six jobs per tenant across thirty seconds, equally split by class.
    for tenant_id in TENANTS:
        classes = ["short"] * 3 + ["long"] * 3
        rng.shuffle(classes)
        for offset, job_class in enumerate(classes):
            serial += 1
            jobs.append(LoadJob(f"{serial:03d}", tenant_id, job_class, float(offset * 5)))

    # Burst: total 70 jobs. a sends 42; b and c send 14 each.
    burst: list[tuple[str, str]] = []
    for tenant_id, count in zip(TENANTS, (42, 14, 14), strict=True):
        burst.extend((tenant_id, "short") for _ in range(count // 2))
        burst.extend((tenant_id, "long") for _ in range(count // 2))
    rng.shuffle(burst)
    for tenant_id, job_class in burst:
        serial += 1
        jobs.append(LoadJob(f"{serial:03d}", tenant_id, job_class, 31.0))

    return tuple(sorted(jobs, key=lambda job: job.created_at))


def simulate(policy: AdmissionPolicy, seed: int) -> SimulationResult:
    """Run one discrete-event scheduling experiment without wall-clock time."""

    workload = build_workload(seed)
    requests = {
        job.request_id: PermitRequest(
            request_id=job.request_id,
            job_id=f"job-{job.request_id}",
            tenant_id=job.tenant_id,
            step="GENERATE_DRAFT",
        )
        for job in workload
    }
    controller = AdmissionController(policy, global_limit=3, tenant_limit=2, queue_limit=120)
    starts: dict[str, float] = {}
    finishes: dict[str, float] = {}
    outcomes: dict[str, str] = {}
    active: list[tuple[float, str]] = []
    system: list[SystemMetric] = []
    completed = 0
    rejected = 0
    cursor = 0

    def start(request_id: str, now: float) -> None:
        starts[request_id] = now
        job = next(item for item in workload if item.request_id == request_id)
        heapq.heappush(active, (now + job.duration_seconds, request_id))

    def sample(now: float) -> None:
        system.append(
            SystemMetric(
                time=now,
                queue_length=controller.waiting_count,
                active_slots=controller.active_count,
                completed=completed,
                rejected=rejected,
            )
        )

    while cursor < len(workload) or active:
        next_arrival = workload[cursor].created_at if cursor < len(workload) else float("inf")
        next_finish = active[0][0] if active else float("inf")
        now = min(next_arrival, next_finish)

        while active and active[0][0] <= now:
            finished_at, request_id = heapq.heappop(active)
            finishes[request_id] = finished_at
            outcomes[request_id] = "SUCCEEDED"
            completed += 1
            for granted in controller.release(request_id):
                start(granted.request_id, finished_at)

        while cursor < len(workload) and workload[cursor].created_at == now:
            job = workload[cursor]
            result = controller.request(requests[job.request_id])
            if result.state is AdmissionState.GRANTED:
                start(job.request_id, now)
            elif result.state is AdmissionState.REJECTED_OVERLOAD:
                outcomes[job.request_id] = result.state
                rejected += 1
            cursor += 1
        sample(now)

    metrics = tuple(
        JobMetric(
            job_id=f"job-{job.request_id}",
            tenant_id=job.tenant_id,
            job_class=job.job_class,
            created_at=job.created_at,
            admitted_at=starts.get(job.request_id),
            started_at=starts.get(job.request_id),
            finished_at=finishes.get(job.request_id),
            outcome=outcomes.get(job.request_id, "UNKNOWN"),
            wait_ms=(round((starts[job.request_id] - job.created_at) * 1000)
                     if job.request_id in starts else None),
            run_ms=(round((finishes[job.request_id] - starts[job.request_id]) * 1000)
                    if job.request_id in finishes else None),
            attempts=1,
        )
        for job in workload
    )
    return SimulationResult(metrics, tuple(system))


def percentile(values: list[int], quantile: float) -> int:
    """Nearest-rank percentile, explicit for small deterministic samples."""

    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round((len(ordered) - 1) * quantile)))
    return ordered[index]


def summary_rows(result: SimulationResult, policy: AdmissionPolicy, seed: int) -> list[dict[str, object]]:
    grouped: dict[tuple[str, str], list[JobMetric]] = defaultdict(list)
    for job in result.jobs:
        grouped[(job.tenant_id, job.job_class)].append(job)
    rows: list[dict[str, object]] = []
    finish_times = [job.finished_at for job in result.jobs if job.finished_at is not None]
    duration = max(finish_times, default=0.0)
    for (tenant_id, job_class), jobs in sorted(grouped.items()):
        waits = [job.wait_ms for job in jobs if job.wait_ms is not None]
        rows.append(
            {
                "policy": policy.value,
                "seed": seed,
                "tenant_id": tenant_id,
                "job_class": job_class,
                "n": len(waits),
                "waiting_p50_ms": round(median(waits)) if waits else 0,
                "waiting_p95_ms": percentile(waits, 0.95),
                "max_wait_ms": max(waits, default=0),
                "throughput_per_second": round(len(finish_times) / duration, 4) if duration else 0,
            }
        )
    return rows


def diagnostic_rows() -> list[dict[str, object]]:
    """Run the three small limit checks declared in the experiment spec."""

    rows: list[dict[str, object]] = []

    overload = AdmissionController(AdmissionPolicy.FIFO, global_limit=1, tenant_limit=1, queue_limit=5)
    overload_states = [
        overload.request(
            PermitRequest(f"overload-{index}", f"job-overload-{index}", "tenant-a", "GENERATE_DRAFT")
        ).state
        for index in range(10)
    ]
    rejected = sum(state is AdmissionState.REJECTED_OVERLOAD for state in overload_states)
    rows.append(
        {
            "scenario": "overload",
            "observed": f"active={overload.active_count}; queued={overload.waiting_count}; rejected={rejected}",
            "expected": "active=1; queued=5; rejected=4",
            "passed": rejected == 4 and overload.active_count == 1 and overload.waiting_count == 5,
        }
    )

    quota = AdmissionController(AdmissionPolicy.FIFO, global_limit=3, tenant_limit=2, queue_limit=10)
    a_states = [
        quota.request(PermitRequest(f"quota-a-{index}", f"job-quota-a-{index}", "tenant-a", "GENERATE_DRAFT")).state
        for index in range(3)
    ]
    b_state = quota.request(
        PermitRequest("quota-b-1", "job-quota-b-1", "tenant-b", "GENERATE_DRAFT")
    ).state
    rows.append(
        {
            "scenario": "per_tenant_limit",
            "observed": f"tenant-a={','.join(state.value for state in a_states)}; tenant-b={b_state.value}",
            "expected": "tenant-a=GRANTED,GRANTED,QUEUED; tenant-b=GRANTED",
            "passed": a_states == [AdmissionState.GRANTED, AdmissionState.GRANTED, AdmissionState.QUEUED]
            and b_state is AdmissionState.GRANTED,
        }
    )

    waiting = AdmissionController(AdmissionPolicy.FIFO, global_limit=1, tenant_limit=1, queue_limit=10)
    waiting.request(PermitRequest("waiting-a", "job-waiting-a", "tenant-a", "GENERATE_DRAFT"))
    waiting.request(PermitRequest("waiting-b", "job-waiting-b", "tenant-b", "GENERATE_DRAFT"))
    granted_after_wait = waiting.release("waiting-a")
    rows.append(
        {
            "scenario": "waiting_releases_slot",
            "observed": f"next_granted={','.join(item.request_id for item in granted_after_wait)}",
            "expected": "next_granted=waiting-b",
            "passed": [item.request_id for item in granted_after_wait] == ["waiting-b"],
        }
    )
    return rows


def write_result(output_dir: Path, policy: AdmissionPolicy, seed: int) -> SimulationResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    result = simulate(policy, seed)
    _write_csv(output_dir / f"job_metrics_{policy.value.lower()}_{seed}.csv", result.jobs)
    _write_csv(output_dir / f"system_metrics_{policy.value.lower()}_{seed}.csv", result.system)
    _write_csv(
        output_dir / f"summary_{policy.value.lower()}_{seed}.csv",
        summary_rows(result, policy, seed),
    )
    return result


def _write_csv(path: Path, rows: tuple[object, ...] | list[dict[str, object]]) -> None:
    dictionaries = [asdict(row) if not isinstance(row, dict) else row for row in rows]
    if not dictionaries:
        return
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=dictionaries[0].keys())
        writer.writeheader()
        writer.writerows(dictionaries)


def write_markdown_report(
    output_dir: Path,
    runs: list[tuple[AdmissionPolicy, int, SimulationResult]],
) -> None:
    """Write the load metrics required for the defense beside the raw CSV."""

    lines = [
        "# Admission experiment results",
        "",
        "The table aggregates the three fixed seeds. `n` is the actual number of completed jobs.",
        "",
        "| Policy | Tenant | Class | n | p50 wait, ms | p95 wait, ms | max wait, ms |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    grouped: dict[tuple[str, str, str], list[JobMetric]] = defaultdict(list)
    for policy, _, result in runs:
        for job in result.jobs:
            grouped[(policy.value, job.tenant_id, job.job_class)].append(job)
    for (policy, tenant, job_class), jobs in sorted(grouped.items()):
        waits = [job.wait_ms for job in jobs if job.wait_ms is not None]
        lines.append(
            f"| {policy} | {tenant} | {job_class} | {len(waits)} | "
            f"{round(median(waits)) if waits else 0} | {percentile(waits, 0.95)} | {max(waits, default=0)} |"
        )

    lines.extend(
        [
            "",
            "| Policy | Throughput, jobs/sec | Max queue | Oldest queued age, ms | Rejected | Expired |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for policy in AdmissionPolicy:
        policy_runs = [result for current, _, result in runs if current is policy]
        if not policy_runs:
            continue
        completed = sum(sum(job.outcome == "SUCCEEDED" for job in result.jobs) for result in policy_runs)
        total_duration = sum(
            max((job.finished_at or 0) for job in result.jobs) for result in policy_runs
        )
        throughput = completed / total_duration if total_duration else 0
        max_queue = max(metric.queue_length for result in policy_runs for metric in result.system)
        oldest_queued = max(
            (job.wait_ms or 0) for result in policy_runs for job in result.jobs
        )
        rejected = sum(
            job.outcome == AdmissionState.REJECTED_OVERLOAD for result in policy_runs for job in result.jobs
        )
        lines.append(
            f"| {policy.value} | {throughput:.4f} | {max_queue} | {oldest_queued} | {rejected} | 0 |"
        )

    lines.extend(["", "## Share of completed work", "", "| Policy | Tenant | Completed | Share |", "| --- | --- | ---: | ---: |"])
    for policy in AdmissionPolicy:
        jobs = [job for current, _, result in runs if current is policy for job in result.jobs]
        if not jobs:
            continue
        total = sum(job.outcome == "SUCCEEDED" for job in jobs)
        for tenant in TENANTS:
            completed = sum(job.outcome == "SUCCEEDED" and job.tenant_id == tenant for job in jobs)
            share = completed / total if total else 0
            lines.append(f"| {policy.value} | {tenant} | {completed} | {share:.1%} |")

    (output_dir / "admission_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run deterministic admission experiments.")
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/admission"))
    parser.add_argument("--seeds", type=int, nargs="+", default=[101, 202, 303])
    args = parser.parse_args()
    runs: list[tuple[AdmissionPolicy, int, SimulationResult]] = []
    for policy in (AdmissionPolicy.FIFO, AdmissionPolicy.ROUND_ROBIN):
        for seed in args.seeds:
            runs.append((policy, seed, write_result(args.output_dir, policy, seed)))
    _write_csv(args.output_dir / "admission_diagnostics.csv", diagnostic_rows())
    write_markdown_report(args.output_dir, runs)


if __name__ == "__main__":
    main()
