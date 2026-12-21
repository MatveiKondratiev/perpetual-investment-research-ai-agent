"""A deliberately separate HTTP service for publication side effects."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Response, status

from investment_agent.registry_schemas import PublicationResponse, PublishCardRequest
from investment_agent.repositories.publications import InMemoryPublicationRepository
from investment_agent.services.publications import PublishCardCommand, PublicationService


@dataclass(slots=True)
class RegistryFaultPlan:
    """One opt-in fault used to verify an ambiguous external side effect.

    The registry persists a new publication, then returns 503 once. The caller
    cannot know whether the effect happened and must retry with the same
    idempotency key. A repeat request returns the original registry id.
    """

    fail_after_persist_remaining: int = 0
    fail_before_persist: bool = False

    def should_fail_before_persist(self) -> bool:
        return self.fail_before_persist

    def consume_failure(self, publication_was_created: bool) -> bool:
        if not publication_was_created or self.fail_after_persist_remaining <= 0:
            return False
        self.fail_after_persist_remaining -= 1
        return True


def create_registry_app(
    publication_service: PublicationService | None = None,
    fault_plan: RegistryFaultPlan | None = None,
) -> FastAPI:
    service = publication_service or PublicationService(InMemoryPublicationRepository())
    faults = fault_plan or RegistryFaultPlan(
        fail_after_persist_remaining=int(os.environ.get("REGISTRY_FAIL_AFTER_PERSIST_ONCE", "0")),
        fail_before_persist=os.environ.get("REGISTRY_FORCE_FAILURE", "0") == "1",
    )
    app = FastAPI(
        title="Test Publication Registry",
        version="0.1.0",
        description="External test effect for the durable research workflow.",
    )

    @app.post(
        "/publications",
        response_model=PublicationResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["publications"],
    )
    async def publish_card(
        payload: PublishCardRequest,
        response: Response,
        publication_key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=200),
        ],
    ) -> PublicationResponse:
        if faults.should_fail_before_persist():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Simulated transient registry outage before persistence.",
            )
        try:
            result = await service.publish(
                PublishCardCommand(
                    publication_key=publication_key,
                    job_id=payload.job_id,
                    card_version=payload.card_version,
                )
            )
        except ValueError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error

        if faults.consume_failure(result.created):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Simulated lost acknowledgement after publication persistence.",
            )
        if not result.created:
            response.status_code = status.HTTP_200_OK
        return PublicationResponse.from_domain(result.publication)

    return app


app = create_registry_app()
