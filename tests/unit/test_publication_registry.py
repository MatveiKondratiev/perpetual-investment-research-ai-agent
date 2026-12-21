import httpx
import pytest

from investment_agent.services.publication_registry import (
    HttpPublicationRegistry,
    PublicationRegistryError,
    PublicationRegistrySettings,
)


def settings() -> PublicationRegistrySettings:
    return PublicationRegistrySettings(base_url="http://registry.test", timeout_seconds=2)


def test_registry_client_uses_a_stable_idempotency_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://registry.test/publications"
        assert request.headers["Idempotency-Key"] == "job-123:2:publish"
        return httpx.Response(201, json={"registry_id": "registry-42"})

    client = HttpPublicationRegistry(
        settings(),
        httpx.Client(transport=httpx.MockTransport(handler)),
    )

    receipt = client.publish("job-123", 2)

    assert receipt.publication_key == "job-123:2:publish"
    assert receipt.registry_id == "registry-42"


def test_registry_client_rejects_an_unusable_effect_response() -> None:
    client = HttpPublicationRegistry(
        settings(),
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))),
    )

    with pytest.raises(PublicationRegistryError, match="not usable"):
        client.publish("job-123", 1)
