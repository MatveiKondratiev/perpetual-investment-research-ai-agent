import asyncio
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from investment_agent.api import create_app
from investment_agent.repositories.jobs import InMemoryJobRepository
from investment_agent.services.jobs import JobService
from investment_agent.services.jobs import CreateJobCommand
from investment_agent.workflows.client import WorkflowStartError
from investment_agent.workflows.contracts import WorkflowEvent
from investment_agent.workflows.contracts import WorkflowSnapshot
from investment_agent.workflows.contracts import DraftCard
from investment_agent.domain.jobs import JobStatus


class FakeWorkflowLauncher:
    def __init__(self) -> None:
        self.started_job_ids: list[str] = []
        self.events: list[tuple[str, WorkflowEvent]] = []
        self.snapshots: dict[str, WorkflowSnapshot] = {}
        self.drafts: dict[str, DraftCard] = {}

    async def ensure_started(self, job: object) -> None:
        self.started_job_ids.append(job.job_id)  # type: ignore[attr-defined]

    async def submit_event(self, workflow_id: str, event: WorkflowEvent) -> None:
        self.events.append((workflow_id, event))

    async def snapshot(self, workflow_id: str) -> WorkflowSnapshot | None:
        return self.snapshots.get(workflow_id)

    async def draft(self, workflow_id: str) -> DraftCard | None:
        return self.drafts.get(workflow_id)


def make_client(launcher: FakeWorkflowLauncher | None = None) -> TestClient:
    return TestClient(
        create_app(JobService(InMemoryJobRepository()), launcher or FakeWorkflowLauncher())
    )


def request_payload() -> dict[str, object]:
    return {
        "tenant_id": "demo-investor-a",
        "company_name": "HeadHunter",
        "research_question": (
            "Что в представленных материалах подтверждает, ослабляет или меняет "
            "инвестиционный тезис компании?"
        ),
        "deadline_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        "priority": 10,
    }


def test_health_endpoint_exposes_only_safe_runtime_information() -> None:
    response = make_client().get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "investment-research-api",
        "environment": "local",
    }


def test_duplicate_create_returns_the_original_logical_job() -> None:
    client = make_client()
    headers = {"Idempotency-Key": "hh-2025-annual"}
    payload = request_payload()

    first = client.post("/jobs", json=payload, headers=headers)
    repeated = client.post("/jobs", json=payload, headers=headers)

    assert first.status_code == 202
    assert repeated.status_code == 200
    assert repeated.json()["job_id"] == first.json()["job_id"]
    assert repeated.json()["workflow_id"] == first.json()["workflow_id"]
    assert repeated.json()["status"] == "QUEUED"


def test_compatible_retry_rechecks_that_the_workflow_exists() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    headers = {"Idempotency-Key": "retry-start"}
    payload = request_payload()

    client.post("/jobs", json=payload, headers=headers)
    client.post("/jobs", json=payload, headers=headers)

    assert len(launcher.started_job_ids) == 2
    assert launcher.started_job_ids[0] == launcher.started_job_ids[1]


def test_reusing_a_key_for_a_different_job_is_rejected() -> None:
    client = make_client()
    headers = {"Idempotency-Key": "same-key"}
    first_payload = request_payload()
    changed_payload = {**first_payload, "company_name": "Different company"}

    assert client.post("/jobs", json=first_payload, headers=headers).status_code == 202
    conflict = client.post("/jobs", json=changed_payload, headers=headers)

    assert conflict.status_code == 409
    assert "different request payload" in conflict.json()["detail"]


def test_job_status_can_be_read_after_creation() -> None:
    client = make_client()
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "read-status"},
    )

    read = client.get(f"/jobs/{created.json()['job_id']}")

    assert read.status_code == 200
    assert read.json()["company_name"] == "HeadHunter"


def test_job_keeps_a_collection_of_source_document_references() -> None:
    client = make_client()
    payload = {
        **request_payload(),
        "materials": [
            {
                "source_id": "annual-2025",
                "kind": "ANNUAL_REPORT",
                "relative_path": "HeadHunter/2025/annual-2025.pdf",
            },
            {
                "source_id": "ifrs-2025",
                "kind": "IFRS_STATEMENTS",
                "relative_path": "HeadHunter/2025/ifrs-2025.pdf",
            },
        ],
    }

    created = client.post("/jobs", json=payload, headers={"Idempotency-Key": "source-set"})
    read = client.get(f"/jobs/{created.json()['job_id']}")

    assert created.status_code == 202
    assert read.json()["materials"] == payload["materials"]


def test_document_reference_rejects_path_traversal() -> None:
    client = make_client()
    payload = {
        **request_payload(),
        "materials": [
            {
                "source_id": "bad-path",
                "kind": "ANNUAL_REPORT",
                "relative_path": "../secrets.pdf",
            }
        ],
    }

    response = client.post("/jobs", json=payload, headers={"Idempotency-Key": "bad-source"})

    assert response.status_code == 422


def test_job_status_reads_a_live_workflow_snapshot_when_available() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "live-status"},
    )
    job = created.json()
    launcher.snapshots[job["workflow_id"]] = WorkflowSnapshot(
        job_id=job["job_id"],
        status=JobStatus.WAITING_EVENT,
        phase=None,
        awaiting="approval",
        approval_id="approval:example:1",
        draft_version=1,
    )

    read = client.get(f"/jobs/{job['job_id']}")

    assert read.json()["status"] == "WAITING_EVENT"
    assert read.json()["awaiting"] == "approval"
    assert read.json()["approval_id"] == "approval:example:1"


def test_approval_is_forwarded_with_its_stable_external_event_id() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "approval-job"},
    )

    sent = client.post(
        f"/jobs/{created.json()['job_id']}/events",
        json={"event_type": "APPROVED", "approval_id": "owner-approval-1"},
        headers={"Event-Id": "evt-owner-approval-1"},
    )

    assert sent.status_code == 202
    assert sent.json()["status"] == "accepted"
    workflow_id, event = launcher.events[0]
    assert workflow_id == created.json()["workflow_id"]
    assert event.event_id == "evt-owner-approval-1"
    assert event.job_id == created.json()["job_id"]
    assert event.tenant_id == "demo-investor-a"
    assert event.event_type.value == "APPROVED"


def test_current_draft_can_be_read_for_human_review() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "draft-read"},
    )
    job = created.json()
    launcher.drafts[job["workflow_id"]] = DraftCard(
        version=1,
        title="HeadHunter draft",
        body="## Короткий вывод\n- Проверяемый факт",
    )

    response = client.get(f"/jobs/{job['job_id']}/draft")

    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert "Проверяемый факт" in response.json()["body"]


def test_event_for_unknown_job_is_rejected() -> None:
    client = make_client()

    response = client.post(
        "/jobs/no-such-job/events",
        json={"event_type": "CANCEL_REQUESTED"},
        headers={"Event-Id": "evt-cancel"},
    )

    assert response.status_code == 404


def test_named_cancel_operation_forwards_a_cancel_event() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "named-cancel"},
    )

    response = client.post(
        f"/jobs/{created.json()['job_id']}/cancel",
        headers={"Event-Id": "evt-named-cancel"},
    )

    assert response.status_code == 202
    assert launcher.events[0][1].event_type.value == "CANCEL_REQUESTED"


def test_late_event_for_a_terminal_workflow_is_ignored_without_resignal() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "terminal-event"},
    )
    job = created.json()
    launcher.snapshots[job["workflow_id"]] = WorkflowSnapshot(
        job_id=job["job_id"],
        status=JobStatus.CANCELLED,
        phase=None,
        awaiting=None,
        approval_id=None,
        draft_version=1,
    )

    late = client.post(
        f"/jobs/{job['job_id']}/events",
        json={"event_type": "APPROVED", "approval_id": "too-late"},
        headers={"Event-Id": "evt-late"},
    )

    assert late.status_code == 202
    assert late.json()["status"] == "ignored_terminal"
    assert launcher.events == []


def test_event_that_loses_a_terminal_race_is_reported_as_ignored() -> None:
    class RaceLauncher(FakeWorkflowLauncher):
        async def submit_event(self, workflow_id: str, event: WorkflowEvent) -> None:
            self.snapshots[workflow_id] = WorkflowSnapshot(
                job_id=workflow_id,
                status=JobStatus.CANCELLED,
                phase=None,
                awaiting=None,
                approval_id=None,
                draft_version=1,
            )
            raise WorkflowStartError("workflow completed while signalling")

    launcher = RaceLauncher()
    client = make_client(launcher)
    created = client.post(
        "/jobs",
        json=request_payload(),
        headers={"Idempotency-Key": "terminal-race"},
    )

    late = client.post(
        f"/jobs/{created.json()['job_id']}/events",
        json={"event_type": "APPROVED", "approval_id": "race-owner"},
        headers={"Event-Id": "evt-race"},
    )

    assert late.status_code == 202
    assert late.json()["status"] == "ignored_terminal"


def test_concurrent_retries_create_one_logical_job() -> None:
    repository = InMemoryJobRepository()
    service = JobService(repository)
    deadline = datetime.now(timezone.utc) + timedelta(days=1)
    command = CreateJobCommand(
        tenant_id="demo-investor-a",
        idempotency_key="parallel-create",
        company_name="HeadHunter",
        research_question="Что изменилось в экономике бизнеса компании?",
        deadline_at=deadline,
        priority=0,
    )

    async def create_twice() -> tuple[str, str]:
        first, second = await asyncio.gather(service.create(command), service.create(command))
        return first.job.job_id, second.job.job_id

    first_id, second_id = asyncio.run(create_twice())

    assert first_id == second_id


def test_question_is_saved_as_context_for_the_controlled_agent() -> None:
    launcher = FakeWorkflowLauncher()
    client = make_client(launcher)

    response = client.post(
        "/jobs",
        json={**request_payload(), "research_question": "Сколько весит Солнце?"},
        headers={"Idempotency-Key": "outside-scope"},
    )

    assert response.status_code == 202
    assert launcher.started_job_ids
