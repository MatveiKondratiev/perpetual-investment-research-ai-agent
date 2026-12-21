"""HTTP client for the deliberately external test publication effect."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from investment_agent.workflows.contracts import PublicationReceipt


class PublicationRegistryError(RuntimeError):
    """The workflow cannot yet prove the external effect's final state."""


@dataclass(frozen=True, slots=True)
class PublicationRegistrySettings:
    base_url: str
    timeout_seconds: float

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "PublicationRegistrySettings":
        import os

        source = environ if environ is not None else os.environ
        return cls(
            base_url=source.get("PUBLICATION_REGISTRY_URL", "http://localhost:8010").rstrip("/"),
            timeout_seconds=float(source.get("PUBLICATION_REGISTRY_TIMEOUT_SECONDS", "10")),
        )


def publication_key(job_id: str, card_version: int) -> str:
    """Return the stable business key used by all Activity retries."""

    return f"{job_id}:{card_version}:publish"


class HttpPublicationRegistry:
    def __init__(
        self,
        settings: PublicationRegistrySettings,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client or httpx.Client(timeout=settings.timeout_seconds)

    def publish(self, job_id: str, card_version: int) -> PublicationReceipt:
        key = publication_key(job_id, card_version)
        try:
            response = self._http_client.post(
                f"{self._settings.base_url}/publications",
                headers={"Idempotency-Key": key},
                json={"job_id": job_id, "card_version": card_version},
            )
            response.raise_for_status()
            payload = response.json()
            registry_id = payload["registry_id"]
        except (KeyError, TypeError, ValueError, httpx.HTTPError) as error:
            raise PublicationRegistryError("Publication registry response is not usable") from error
        if not isinstance(registry_id, str) or not registry_id:
            raise PublicationRegistryError("Publication registry response has no registry_id")
        return PublicationReceipt(publication_key=key, registry_id=registry_id)
