"""Deterministic Activities used before real PDF/OCR and Qwen adapters arrive."""

from __future__ import annotations

import os
import time
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError

from investment_agent.config import Settings
from investment_agent.domain.documents import DocumentKind
from investment_agent.llm.qwen import (
    LlmCardGenerator,
    LlmEvidenceAssessor,
    QwenConfigurationError,
    QwenClient,
    QwenSettings,
)
from investment_agent.observability import log_event
from investment_agent.services.publication_registry import (
    HttpPublicationRegistry,
    PublicationRegistrySettings,
)
from investment_agent.sources.collection import SourceCollection
from investment_agent.sources.collection import SourceCollectionError
from investment_agent.sources.evidence import SourceEvidenceExtractor
from investment_agent.sources.pdf_extraction import PdfExtractionError, PdfTextExtractor
from investment_agent.workflows.contracts import (
    AgentAction,
    AgentDecision,
    DraftCard,
    EvidenceFragment,
    PublicationReceipt,
    ResearchWorkflowInput,
)


def simulated_draft_delay_seconds(environ: dict[str, str] | None = None) -> float:
    """Return the opt-in delay used only by the worker-restart demonstration."""

    source = environ if environ is not None else os.environ
    raw_delay = source.get("SIMULATED_DRAFT_DELAY_SECONDS", "0")
    try:
        delay = float(raw_delay)
    except ValueError as error:
        raise ValueError("SIMULATED_DRAFT_DELAY_SECONDS must be a number") from error
    if not 0 <= delay <= 25:
        raise ValueError("SIMULATED_DRAFT_DELAY_SECONDS must be between 0 and 25")
    return delay


@activity.defn
def extract_source_evidence(workflow_input: ResearchWorkflowInput) -> tuple[EvidenceFragment, ...]:
    """Read the submitted local PDFs and preserve their document/page origins."""

    if not workflow_input.materials:
        return ()
    settings = Settings.from_env()
    try:
        evidence = SourceEvidenceExtractor(
            SourceCollection(Path(settings.source_root)),
            PdfTextExtractor(),
        ).extract(workflow_input.materials)
    except (PdfExtractionError, SourceCollectionError) as error:
        # A missing, unreadable, or unsafe local PDF is not repaired by a
        # retry. Temporal records this as a non-retryable Activity failure;
        # network and registry failures still use the bounded retry policy.
        raise ApplicationError(str(error), non_retryable=True) from error
    log_event(
        "source.evidence_extracted",
        job_id=workflow_input.job_id,
        tenant_id=workflow_input.tenant_id,
        step="EXTRACT_EVIDENCE",
        document_count=len(workflow_input.materials),
        fragment_count=len(evidence),
    )
    return evidence


@activity.defn
def assess_evidence(
    workflow_input: ResearchWorkflowInput,
    material_was_submitted: bool,
    evidence: tuple[EvidenceFragment, ...],
) -> AgentDecision:
    """Return a planned action without introducing timing or model randomness.

    BUILD-05 will replace this simulator with a schema-validated LLM adapter.
    Keeping the output contract now makes recovery and approval tests independent
    of university-network access and LLM variance.
    """

    action = (
        workflow_input.action_after_material if material_was_submitted else workflow_input.initial_action
    )
    settings = Settings.from_env()
    try:
        if evidence and settings.agent_decision_mode != "simulator":
            action_decision = LlmEvidenceAssessor(QwenClient(QwenSettings.from_env())).assess(
                workflow_input.company_name,
                workflow_input.research_question,
                evidence,
            )
            action_decision = _enforce_foundational_source_rule(action_decision, evidence)
            log_event(
                "agent.action_selected",
                job_id=workflow_input.job_id,
                tenant_id=workflow_input.tenant_id,
                step="ASSESS_EVIDENCE",
                action=action_decision.action,
                evidence_fragment_count=len(evidence),
                decision_provider="qwen",
            )
            return action_decision
    except QwenConfigurationError:
        # The deterministic simulator keeps lifecycle and load checks runnable
        # outside the university network. A real Qwen run is verified separately.
        pass
    log_event(
        "agent.action_selected",
        job_id=workflow_input.job_id,
        tenant_id=workflow_input.tenant_id,
        step="ASSESS_EVIDENCE",
        action=action,
        evidence_fragment_count=len(evidence),
        decision_provider="simulator",
    )
    if action is AgentAction.REQUEST_MATERIAL:
        return AgentDecision(
            action=action,
            reason="Для обязательных показателей нужна консолидированная МСФО-отчётность.",
            missing_items=("Консолидированная МСФО-отчётность за тот же год",),
        )
    if action is AgentAction.STOP:
        return AgentDecision(
            action=action,
            reason="Материал не относится к заявленной компании или не читается.",
        )
    return AgentDecision(
        action=AgentAction.CREATE_DRAFT,
        reason="Есть достаточно проверяемых фрагментов для черновика.",
    )


def _enforce_foundational_source_rule(
    decision: AgentDecision,
    evidence: tuple[EvidenceFragment, ...],
) -> AgentDecision:
    """Avoid blocking a usable first card on optional follow-up sources."""

    available_kinds = {fragment.kind for fragment in evidence}
    foundational_package = {
        DocumentKind.ANNUAL_REPORT,
        DocumentKind.IFRS_STATEMENTS,
    }
    if decision.action is AgentAction.REQUEST_MATERIAL and foundational_package <= available_kinds:
        return AgentDecision(
            action=AgentAction.CREATE_DRAFT,
            reason="Есть годовой отчёт и МСФО: необязательные пробелы попадут в черновик.",
        )
    return decision


@activity.defn
def generate_draft(
    workflow_input: ResearchWorkflowInput,
    version: int,
    revision_comment: str | None,
    evidence: tuple[EvidenceFragment, ...] = (),
) -> DraftCard:
    """Produce a deterministic placeholder card for the workflow checkpoint."""

    log_event(
        "draft.generation_started",
        job_id=workflow_input.job_id,
        tenant_id=workflow_input.tenant_id,
        step="GENERATE_DRAFT",
        draft_version=version,
        has_revision_comment=revision_comment is not None,
    )
    delay = simulated_draft_delay_seconds()
    if delay:
        # A controlled interruption point for the recovery demo. Production
        # behavior stays unchanged because the default value is zero.
        time.sleep(delay)
    settings = Settings.from_env()
    try:
        if evidence and settings.agent_decision_mode != "simulator":
            return LlmCardGenerator(QwenClient(QwenSettings.from_env())).generate(
                workflow_input.company_name,
                workflow_input.research_question,
                version,
                evidence,
                revision_comment,
            )
    except QwenConfigurationError:
        pass
    revision_note = f" Учтён комментарий: {revision_comment}" if revision_comment else ""
    return DraftCard(
        version=version,
        title=f"Черновик исследования: {workflow_input.company_name}",
        body=(
            f"Вопрос: {workflow_input.research_question}. "
            "Демо-черновик построен симулятором до подключения PDF и Qwen."
            f"{revision_note}"
        ),
    )


@activity.defn
def register_publication(job_id: str, card_version: int) -> PublicationReceipt:
    """Publish once through the external registry; retries keep the same key."""

    log_event(
        "publication.requested",
        job_id=job_id,
        step="PUBLISH",
        card_version=card_version,
    )
    receipt = HttpPublicationRegistry(PublicationRegistrySettings.from_env()).publish(
        job_id,
        card_version,
    )
    log_event(
        "publication.confirmed",
        job_id=job_id,
        step="PUBLISH",
        card_version=card_version,
        publication_key=receipt.publication_key,
        registry_id=receipt.registry_id,
    )
    return receipt
