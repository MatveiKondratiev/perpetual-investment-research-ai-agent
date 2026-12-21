import asyncio

from temporalio import workflow
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner

from investment_agent.workflows.admission import AdmissionWorkflow
from investment_agent.workflows.research import ResearchWorkflow


def test_workflow_can_be_loaded_in_temporal_sandbox() -> None:
    async def prepare() -> None:
        definition = workflow._Definition.from_class(ResearchWorkflow)
        assert definition is not None
        SandboxedWorkflowRunner().prepare_workflow(definition)

    asyncio.run(prepare())


def test_admission_workflow_can_be_loaded_in_temporal_sandbox() -> None:
    async def prepare() -> None:
        definition = workflow._Definition.from_class(AdmissionWorkflow)
        assert definition is not None
        SandboxedWorkflowRunner().prepare_workflow(definition)

    asyncio.run(prepare())
