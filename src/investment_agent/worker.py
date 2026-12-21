"""Temporal Worker process for the locally self-hosted Temporal Service."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.worker import Worker

from investment_agent.config import Settings
from investment_agent.observability import configure_structured_logging
from investment_agent.workflows.activities import (
    assess_evidence,
    extract_source_evidence,
    generate_draft,
    register_publication,
)
from investment_agent.workflows.research import ResearchWorkflow
from investment_agent.workflows.admission import ADMISSION_WORKFLOW_ID, AdmissionWorkflow
from investment_agent.workflows.contracts import AdmissionWorkflowInput


async def run_worker() -> None:
    configure_structured_logging()
    settings = Settings.from_env()
    client = await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
    )
    try:
        await client.start_workflow(
            AdmissionWorkflow.run,
            AdmissionWorkflowInput(
                policy=settings.admission_policy,
                global_limit=settings.admission_global_limit,
                tenant_limit=settings.admission_tenant_limit,
                queue_limit=settings.admission_queue_limit,
            ),
            id=ADMISSION_WORKFLOW_ID,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError:
        pass
    # PDF/OCR and HTTP Activities block. The durable AdmissionWorkflow grants
    # at most three permits; the executor enforces the same physical ceiling.
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="research-activity") as executor:
        worker = Worker(
            client,
            task_queue=settings.temporal_task_queue,
            workflows=[ResearchWorkflow, AdmissionWorkflow],
            activities=[
                extract_source_evidence,
                assess_evidence,
                generate_draft,
                register_publication,
            ],
            activity_executor=executor,
            max_concurrent_activities=3,
        )
        await worker.run()


if __name__ == "__main__":
    asyncio.run(run_worker())
