"""Serializable messages exchanged by the Temporal client, Workflow and Activities."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.domain.jobs import JobStatus


class AgentAction(StrEnum):
    CREATE_DRAFT = "CREATE_DRAFT"
    REQUEST_MATERIAL = "REQUEST_MATERIAL"
    STOP = "STOP"


class WorkflowEventType(StrEnum):
    MATERIAL_SUBMITTED = "MATERIAL_SUBMITTED"
    APPROVED = "APPROVED"
    REVISION_REQUESTED = "REVISION_REQUESTED"
    REJECTED = "REJECTED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"


@dataclass(frozen=True, slots=True)
class ResearchWorkflowInput:
    job_id: str
    tenant_id: str
    company_name: str
    research_question: str
    # Workflow arguments become durable Temporal history.  ISO-8601 is used
    # instead of a Python datetime because the default JSON payload converter
    # must be able to replay it without a custom codec.
    deadline_at: str
    initial_action: AgentAction
    materials: tuple[SourceDocument, ...] = ()
    action_after_material: AgentAction = AgentAction.CREATE_DRAFT


@dataclass(frozen=True, slots=True)
class AgentDecision:
    action: AgentAction
    reason: str
    missing_items: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EvidenceFragment:
    """A bounded, page-addressable source fact available to the agent."""

    evidence_id: str
    source_id: str
    kind: DocumentKind
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class WorkflowEvent:
    event_id: str
    job_id: str
    tenant_id: str
    event_type: WorkflowEventType
    comment: str | None = None
    approval_id: str | None = None
    material: SourceDocument | None = None


@dataclass(frozen=True, slots=True)
class AdmissionWorkflowInput:
    """Fixed policy and limits for the singleton durable scheduler."""

    policy: str
    global_limit: int
    tenant_limit: int
    queue_limit: int


@dataclass(frozen=True, slots=True)
class PermitDecision:
    """A scheduler answer delivered back to one research workflow."""

    request_id: str
    state: str


@dataclass(frozen=True, slots=True)
class DraftCard:
    version: int
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class PublicationReceipt:
    publication_key: str
    registry_id: str


@dataclass(frozen=True, slots=True)
class WorkflowSnapshot:
    job_id: str
    status: JobStatus
    phase: str | None
    awaiting: str | None
    approval_id: str | None
    draft_version: int
    late_event_ids: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class WorkflowResult:
    job_id: str
    status: JobStatus
    draft_version: int
    publication: PublicationReceipt | None
    reason: str | None = None

