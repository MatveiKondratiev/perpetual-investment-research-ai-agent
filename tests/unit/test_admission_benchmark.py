from investment_agent.admission import AdmissionPolicy
from pathlib import Path

from investment_agent.experiments.admission_benchmark import (
    build_workload,
    diagnostic_rows,
    simulate,
    summary_rows,
    write_markdown_report,
)


def test_workload_is_reproducible_and_has_the_promised_shape() -> None:
    first = build_workload(101)

    assert first == build_workload(101)
    assert len(first) == 88
    assert [job.created_at for job in first] == sorted(job.created_at for job in first)
    assert sum(job.tenant_id == "tenant-a" for job in first) == 48
    assert sum(job.tenant_id == "tenant-b" for job in first) == 20
    assert sum(job.tenant_id == "tenant-c" for job in first) == 20


def test_simulation_completes_every_job_and_emits_all_tenant_class_summaries() -> None:
    result = simulate(AdmissionPolicy.ROUND_ROBIN, 101)
    rows = summary_rows(result, AdmissionPolicy.ROUND_ROBIN, 101)

    assert len(result.jobs) == 88
    assert {job.outcome for job in result.jobs} == {"SUCCEEDED"}
    assert {(row["tenant_id"], row["job_class"]) for row in rows} == {
        ("tenant-a", "short"),
        ("tenant-a", "long"),
        ("tenant-b", "short"),
        ("tenant-b", "long"),
        ("tenant-c", "short"),
        ("tenant-c", "long"),
    }
    assert all(row["n"] > 0 for row in rows)


def test_admission_diagnostics_cover_all_declared_limit_scenarios() -> None:
    rows = diagnostic_rows()

    assert [row["scenario"] for row in rows] == [
        "overload",
        "per_tenant_limit",
        "waiting_releases_slot",
    ]
    assert all(row["passed"] for row in rows)


def test_markdown_report_contains_required_load_metrics(tmp_path: Path) -> None:
    write_markdown_report(
        tmp_path,
        [(AdmissionPolicy.FIFO, 101, simulate(AdmissionPolicy.FIFO, 101))],
    )

    report = (tmp_path / "admission_report.md").read_text(encoding="utf-8")
    assert "p95 wait" in report
    assert "Oldest queued age" in report
    assert "Share of completed work" in report
