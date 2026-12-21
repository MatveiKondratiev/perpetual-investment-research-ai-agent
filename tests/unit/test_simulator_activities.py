from datetime import datetime, timezone

from investment_agent.services.publication_registry import publication_key
from investment_agent.domain.documents import DocumentKind
from investment_agent.workflows.activities import (
    _enforce_foundational_source_rule,
    assess_evidence,
    generate_draft,
    simulated_draft_delay_seconds,
)
from investment_agent.workflows.contracts import (
    AgentAction,
    AgentDecision,
    EvidenceFragment,
    ResearchWorkflowInput,
)


def workflow_input(initial_action: AgentAction) -> ResearchWorkflowInput:
    return ResearchWorkflowInput(
        job_id="job-123",
        tenant_id="demo-investor-a",
        company_name="HeadHunter",
        research_question="Что изменилось в экономике бизнеса?",
        deadline_at=datetime(2030, 1, 1, tzinfo=timezone.utc).isoformat(),
        initial_action=initial_action,
    )


def test_simulator_can_request_the_specific_missing_material() -> None:
    decision = assess_evidence(workflow_input(AgentAction.REQUEST_MATERIAL), False, ())

    assert decision.action is AgentAction.REQUEST_MATERIAL
    assert decision.missing_items == ("Консолидированная МСФО-отчётность за тот же год",)


def test_simulator_changes_to_draft_after_material() -> None:
    decision = assess_evidence(workflow_input(AgentAction.REQUEST_MATERIAL), True, ())

    assert decision.action is AgentAction.CREATE_DRAFT


def test_publication_key_is_stable_for_a_job_and_card_version() -> None:
    first = publication_key("job-123", 2)
    repeated = publication_key("job-123", 2)

    assert first == repeated
    assert first == "job-123:2:publish"


def test_draft_keeps_the_revision_comment_visible() -> None:
    draft = generate_draft(workflow_input(AgentAction.CREATE_DRAFT), 2, "Уточнить структуру выручки")

    assert draft.version == 2
    assert "Уточнить структуру выручки" in draft.body


def test_foundational_source_pair_turns_optional_request_into_a_draft() -> None:
    decision = AgentDecision(
        action=AgentAction.REQUEST_MATERIAL,
        reason="Need optional presentation",
        missing_items=("Investor presentation",),
    )
    evidence = (
        EvidenceFragment("annual:p1", "annual", DocumentKind.ANNUAL_REPORT, 1, "Annual"),
        EvidenceFragment("ifrs:p1", "ifrs", DocumentKind.IFRS_STATEMENTS, 1, "IFRS"),
    )

    adjusted = _enforce_foundational_source_rule(decision, evidence)

    assert adjusted.action is AgentAction.CREATE_DRAFT
    assert adjusted.missing_items == ()


def test_simulated_draft_delay_is_opt_in_and_bounded() -> None:
    assert simulated_draft_delay_seconds({}) == 0
    assert simulated_draft_delay_seconds({"SIMULATED_DRAFT_DELAY_SECONDS": "12"}) == 12
