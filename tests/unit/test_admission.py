from investment_agent.admission import (
    AdmissionController,
    AdmissionPolicy,
    AdmissionState,
    PermitRequest,
)


def request(request_id: str, tenant_id: str) -> PermitRequest:
    return PermitRequest(request_id, f"job-{request_id}", tenant_id, "GENERATE_DRAFT")


def test_fifo_keeps_arrival_order_when_a_slot_is_released() -> None:
    controller = AdmissionController(AdmissionPolicy.FIFO, global_limit=1, tenant_limit=1)
    assert controller.request(request("a-1", "tenant-a")).state is AdmissionState.GRANTED
    assert controller.request(request("a-2", "tenant-a")).state is AdmissionState.QUEUED
    assert controller.request(request("b-1", "tenant-b")).state is AdmissionState.QUEUED

    granted = controller.release("a-1")

    assert [result.request_id for result in granted] == ["a-2"]


def test_round_robin_gives_the_next_tenant_a_turn_after_release() -> None:
    controller = AdmissionController(AdmissionPolicy.ROUND_ROBIN, global_limit=1, tenant_limit=1)
    assert controller.request(request("a-1", "tenant-a")).state is AdmissionState.GRANTED
    assert controller.request(request("a-2", "tenant-a")).state is AdmissionState.QUEUED
    assert controller.request(request("b-1", "tenant-b")).state is AdmissionState.QUEUED

    granted = controller.release("a-1")

    assert [result.request_id for result in granted] == ["b-1"]


def test_per_tenant_limit_does_not_block_another_tenant() -> None:
    controller = AdmissionController(AdmissionPolicy.FIFO, global_limit=3, tenant_limit=1)

    assert controller.request(request("a-1", "tenant-a")).state is AdmissionState.GRANTED
    assert controller.request(request("a-2", "tenant-a")).state is AdmissionState.QUEUED
    assert controller.request(request("b-1", "tenant-b")).state is AdmissionState.GRANTED

    assert controller.active_count == 2
    assert controller.waiting_count == 1


def test_queue_rejects_overload_without_dropping_an_existing_request() -> None:
    controller = AdmissionController(AdmissionPolicy.FIFO, global_limit=1, tenant_limit=1, queue_limit=1)
    controller.request(request("a-1", "tenant-a"))
    assert controller.request(request("a-2", "tenant-a")).state is AdmissionState.QUEUED

    rejected = controller.request(request("b-1", "tenant-b"))

    assert rejected.state is AdmissionState.REJECTED_OVERLOAD
    assert controller.waiting_count == 1


def test_waiting_request_can_be_cancelled_before_receiving_a_slot() -> None:
    controller = AdmissionController(AdmissionPolicy.FIFO, global_limit=1, tenant_limit=1)
    controller.request(request("a-1", "tenant-a"))
    controller.request(request("b-1", "tenant-b"))

    cancelled = controller.cancel_waiting("b-1")

    assert cancelled.state is AdmissionState.CANCELLED
    assert controller.waiting_count == 0
