from fastapi.testclient import TestClient

from investment_agent.registry_api import RegistryFaultPlan, create_registry_app
from investment_agent.repositories.publications import InMemoryPublicationRepository
from investment_agent.services.publications import PublicationService


def make_client() -> TestClient:
    return TestClient(create_registry_app(PublicationService(InMemoryPublicationRepository())))


def test_registry_creates_a_publication_once() -> None:
    client = make_client()
    headers = {"Idempotency-Key": "job-123:1:publish"}
    payload = {"job_id": "job-123", "card_version": 1}

    first = client.post("/publications", json=payload, headers=headers)
    repeated = client.post("/publications", json=payload, headers=headers)

    assert first.status_code == 201
    assert repeated.status_code == 200
    assert repeated.json()["registry_id"] == first.json()["registry_id"]


def test_registry_rejects_key_reuse_for_a_different_card() -> None:
    client = make_client()
    headers = {"Idempotency-Key": "job-123:1:publish"}

    assert client.post("/publications", json={"job_id": "job-123", "card_version": 1}, headers=headers).status_code == 201
    conflict = client.post(
        "/publications",
        json={"job_id": "job-456", "card_version": 1},
        headers=headers,
    )

    assert conflict.status_code == 409


def test_lost_acknowledgement_after_persist_creates_only_one_publication() -> None:
    """The caller must safely retry when it cannot observe the first result."""

    client = TestClient(
        create_registry_app(
            PublicationService(InMemoryPublicationRepository()),
            RegistryFaultPlan(fail_after_persist_remaining=1),
        )
    )
    request = {"job_id": "job-123", "card_version": 1}
    headers = {"Idempotency-Key": "job-123:1:publish"}

    first = client.post("/publications", json=request, headers=headers)
    repeated = client.post("/publications", json=request, headers=headers)

    assert first.status_code == 503
    assert "lost acknowledgement" in first.json()["detail"]
    assert repeated.status_code == 200
    assert repeated.json()["publication_key"] == "job-123:1:publish"


def test_forced_outage_happens_before_any_publication_is_persisted() -> None:
    client = TestClient(
        create_registry_app(
            PublicationService(InMemoryPublicationRepository()),
            RegistryFaultPlan(fail_before_persist=True),
        )
    )

    response = client.post(
        "/publications",
        json={"job_id": "job-123", "card_version": 1},
        headers={"Idempotency-Key": "job-123:1:publish"},
    )

    assert response.status_code == 503
    assert "before persistence" in response.json()["detail"]
