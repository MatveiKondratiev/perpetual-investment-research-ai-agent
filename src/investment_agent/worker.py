"""Temporal Worker process for the locally self-hosted Temporal Service."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from temporalio.client import Client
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


async def run_worker() -> None:
    configure_structured_logging()
    settings = Settings.from_env()
    client = await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
    )
    # PDF/OCR and HTTP Activities will block; the executor keeps them out of
    # Temporal's asyncio event loop. The later AdmissionController limits which
    # jobs may use these three physical slots.
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="research-activity") as executor:
        worker = Worker(
            client,
            task_queue=settings.temporal_task_queue,
            workflows=[ResearchWorkflow],
            activities=[extract_source_evidence, assess_evidence, generate_draft, register_publication],
            activity_executor=executor,
            max_concurrent_activities=3,
        )
        await worker.run()


if __name__ == "__main__":
    asyncio.run(run_worker())
