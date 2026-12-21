import json

import httpx
import pytest

from investment_agent.llm.qwen import (
    LlmCardGenerator,
    LlmEvidenceAssessor,
    QwenClient,
    QwenConfigurationError,
    QwenResponseError,
    QwenSettings,
)
from investment_agent.domain.documents import DocumentKind
from investment_agent.workflows.contracts import EvidenceFragment
from investment_agent.workflows.contracts import AgentAction


def settings() -> QwenSettings:
    return QwenSettings(
        base_url="http://qwen.test/v1",
        api_key="local-test-token",
        model="qwen3.8-27b",
        timeout_seconds=5,
    )


def test_assessor_posts_openai_compatible_request_and_validates_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://qwen.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer local-test-token"
        body = json.loads(request.content)
        assert body["model"] == "qwen3.8-27b"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                "```json\n"
                                '{"action":"CREATE_DRAFT","reason":"Достаточно источников",'
                                '"missing_items":[],"evidence_ids":["p1"]}\n```'
                            )
                        }
                    }
                ]
            },
        )

    client = QwenClient(settings(), httpx.Client(transport=httpx.MockTransport(handler)))
    decision = LlmEvidenceAssessor(client).assess(
        company_name="HeadHunter",
        research_question="Что изменилось в бизнесе?",
        evidence=[
            EvidenceFragment(
                evidence_id="p1",
                source_id="annual-2025",
                kind=DocumentKind.ANNUAL_REPORT,
                page_number=1,
                text="Фрагмент отчёта",
            )
        ],
    )

    assert decision.action is AgentAction.CREATE_DRAFT
    assert decision.missing_items == ()


def test_assessor_rejects_non_json_llm_answer() -> None:
    client = QwenClient(
        settings(),
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "Обычный текст вместо JSON"}}]},
                )
            )
        ),
    )

    with pytest.raises(QwenResponseError, match="JSON schema"):
        LlmEvidenceAssessor(client).assess(
            company_name="HeadHunter",
            research_question="Что изменилось в бизнесе?",
        evidence=[
            EvidenceFragment(
                evidence_id="p1",
                source_id="annual-2025",
                kind=DocumentKind.ANNUAL_REPORT,
                page_number=1,
                text="Фрагмент отчёта",
            )
        ],
        )


def test_settings_require_local_secret_values() -> None:
    with pytest.raises(QwenConfigurationError):
        QwenSettings.from_env({})


def test_client_retries_without_template_kwargs_for_a_compatibility_gateway() -> None:
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "chat_template_kwargs" in body:
            return httpx.Response(400, json={"error": "unknown field"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = QwenClient(settings(), httpx.Client(transport=httpx.MockTransport(handler)))

    assert client.complete([{"role": "user", "content": "hello"}]) == "ok"
    assert len(calls) == 2
    assert "chat_template_kwargs" in calls[0]
    assert "chat_template_kwargs" not in calls[1]


def test_card_generator_formats_a_source_grounded_card() -> None:
    response_content = json.dumps(
        {
            "title": "HeadHunter: draft",
            "short_conclusion": "Revenue is recurring.",
            "business_mechanism": ["Subscriptions"],
            "measurable_links": ["Revenue and paid clients"],
            "catalysts": ["New client growth"],
            "risks_and_review_signals": ["Churn increase"],
            "missing_information": ["Latest quarterly report"],
            "evidence_ids": ["p1"],
        }
    )
    client = QwenClient(
        settings(),
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": response_content}}]},
                )
            )
        ),
    )
    evidence = [
        EvidenceFragment(
            evidence_id="p1",
            source_id="annual-2025",
            kind=DocumentKind.ANNUAL_REPORT,
            page_number=1,
            text="Source fragment",
        )
    ]

    card = LlmCardGenerator(client).generate(
        company_name="HeadHunter",
        research_question="What changed?",
        version=1,
        evidence=evidence,
        revision_comment=None,
    )

    assert card.version == 1
    assert card.title == "HeadHunter: draft"
    assert "## Короткий вывод" in card.body
    assert "p1" in card.body


def test_card_generator_rejects_a_nonexistent_evidence_id() -> None:
    response_content = json.dumps(
        {
            "title": "Draft",
            "short_conclusion": "Summary",
            "business_mechanism": [],
            "measurable_links": [],
            "catalysts": [],
            "risks_and_review_signals": [],
            "missing_information": [],
            "evidence_ids": ["invented"],
        }
    )
    client = QwenClient(
        settings(),
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": response_content}}]},
                )
            )
        ),
    )

    with pytest.raises(QwenResponseError, match="not present"):
        LlmCardGenerator(client).generate(
            company_name="HeadHunter",
            research_question="What changed?",
            version=1,
            evidence=[
                EvidenceFragment(
                    evidence_id="p1",
                    source_id="annual-2025",
                    kind=DocumentKind.ANNUAL_REPORT,
                    page_number=1,
                    text="Source fragment",
                )
            ],
            revision_comment=None,
        )
