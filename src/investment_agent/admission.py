"""Deterministic admission policy for expensive PDF/LLM steps.

This module has no threads or clock.  A later Temporal controller owns one
instance durably; keeping selection pure makes FIFO and round-robin behaviour
easy to test on precisely the same input stream.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AdmissionPolicy(StrEnum):
    FIFO = "FIFO"
    ROUND_ROBIN = "ROUND_ROBIN"


class AdmissionState(StrEnum):
    GRANTED = "GRANTED"
    QUEUED = "QUEUED"
    REJECTED_OVERLOAD = "REJECTED_OVERLOAD"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class PermitRequest:
    request_id: str
    job_id: str
    tenant_id: str
    step: str


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    request_id: str
    state: AdmissionState


class AdmissionController:
    """Select permissible work subject to global and per-tenant limits."""

    def __init__(
        self,
        policy: AdmissionPolicy,
        global_limit: int = 3,
        tenant_limit: int = 2,
        queue_limit: int = 120,
    ) -> None:
        if min(global_limit, tenant_limit, queue_limit) < 1:
            raise ValueError("All admission limits must be positive")
        self.policy = policy
        self.global_limit = global_limit
        self.tenant_limit = tenant_limit
        self.queue_limit = queue_limit
        self._waiting: list[PermitRequest] = []
        self._active: dict[str, PermitRequest] = {}
        self._tenant_order: list[str] = []
        self._last_granted_tenant: str | None = None

    @property
    def waiting_count(self) -> int:
        return len(self._waiting)

    @property
    def active_count(self) -> int:
        return len(self._active)

    def request(self, request: PermitRequest) -> AdmissionResult:
        if request.request_id in self._active or any(
            queued.request_id == request.request_id for queued in self._waiting
        ):
            raise ValueError("request_id must be unique")
        if request.tenant_id not in self._tenant_order:
            self._tenant_order.append(request.tenant_id)
        if self._can_grant(request):
            self._grant(request)
            return AdmissionResult(request.request_id, AdmissionState.GRANTED)
        if len(self._waiting) >= self.queue_limit:
            return AdmissionResult(request.request_id, AdmissionState.REJECTED_OVERLOAD)
        self._waiting.append(request)
        return AdmissionResult(request.request_id, AdmissionState.QUEUED)

    def release(self, request_id: str) -> tuple[AdmissionResult, ...]:
        if request_id not in self._active:
            raise ValueError("Only an active permit can be released")
        del self._active[request_id]
        return tuple(self._grant_waiting())

    def cancel_waiting(self, request_id: str) -> AdmissionResult:
        for index, request in enumerate(self._waiting):
            if request.request_id == request_id:
                self._waiting.pop(index)
                return AdmissionResult(request_id, AdmissionState.CANCELLED)
        raise ValueError("Only a waiting request can be cancelled")

    def _grant_waiting(self) -> list[AdmissionResult]:
        granted: list[AdmissionResult] = []
        while len(self._active) < self.global_limit:
            selected = self._select_next()
            if selected is None:
                break
            self._waiting.remove(selected)
            self._grant(selected)
            granted.append(AdmissionResult(selected.request_id, AdmissionState.GRANTED))
        return granted

    def _select_next(self) -> PermitRequest | None:
        allowed = [request for request in self._waiting if self._can_grant(request)]
        if not allowed:
            return None
        if self.policy is AdmissionPolicy.FIFO:
            return allowed[0]

        # The order of first appearance is part of controller state.  We scan
        # at most once around the circle after the tenant served most recently.
        start_index = 0
        if self._last_granted_tenant in self._tenant_order:
            start_index = (self._tenant_order.index(self._last_granted_tenant) + 1) % len(
                self._tenant_order
            )
        for offset in range(len(self._tenant_order)):
            index = (start_index + offset) % len(self._tenant_order)
            tenant_id = self._tenant_order[index]
            candidate = next((request for request in allowed if request.tenant_id == tenant_id), None)
            if candidate is not None:
                return candidate
        return None

    def _can_grant(self, request: PermitRequest) -> bool:
        return len(self._active) < self.global_limit and self._active_for(request.tenant_id) < self.tenant_limit

    def _active_for(self, tenant_id: str) -> int:
        return sum(active.tenant_id == tenant_id for active in self._active.values())

    def _grant(self, request: PermitRequest) -> None:
        self._active[request.request_id] = request
        if self.policy is AdmissionPolicy.ROUND_ROBIN:
            self._last_granted_tenant = request.tenant_id
