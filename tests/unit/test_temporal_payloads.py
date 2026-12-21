import asyncio

from temporalio import converter

from investment_agent.domain.documents import DocumentKind, SourceDocument
from investment_agent.workflows.contracts import AgentAction, ResearchWorkflowInput


def test_workflow_input_is_serializable_by_temporal_default_converter() -> None:
    workflow_input = ResearchWorkflowInput(
        job_id="job-123",
        tenant_id="tenant-a",
        company_name="HeadHunter",
        research_question="What changed in the company business?",
        deadline_at="2030-01-01T00:00:00+00:00",
        initial_action=AgentAction.CREATE_DRAFT,
        materials=(
            SourceDocument(
                source_id="annual-2025",
                kind=DocumentKind.ANNUAL_REPORT,
                relative_path="HeadHunter/2025/annual-2025.pdf",
            ),
        ),
    )

    payloads = asyncio.run(converter.default().encode([workflow_input]))

    assert len(payloads) == 1
