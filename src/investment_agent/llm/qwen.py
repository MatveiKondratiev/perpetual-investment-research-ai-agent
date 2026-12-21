"""Small Qwen adapter with a strict contract for the agent's next action."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from investment_agent.workflows.contracts import AgentAction, AgentDecision, DraftCard, EvidenceFragment


class QwenConfigurationError(ValueError):
    """The local .env does not contain a complete Qwen configuration."""


class QwenResponseError(ValueError):
    """The HTTP response or LLM output cannot be used safely."""


@dataclass(frozen=True, slots=True)
class QwenSettings:
    base_url: str
    api_key: str
    model: str
    timeout_seconds: float
    disable_thinking: bool = True

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "QwenSettings":
        source = environ if environ is not None else os.environ
        base_url = source.get("QWEN_BASE_URL", "").strip().rstrip("/")
        api_key = source.get("QWEN_API_KEY", "").strip()
        if not base_url or not api_key:
            raise QwenConfigurationError("QWEN_BASE_URL and QWEN_API_KEY must be set in local .env")
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=source.get("QWEN_MODEL", "qwen3.8-27b"),
            timeout_seconds=float(source.get("QWEN_TIMEOUT_SECONDS", "90")),
            disable_thinking=source.get("QWEN_DISABLE_THINKING", "true").lower()
            not in {"0", "false", "no"},
        )


class _DecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["CREATE_DRAFT", "REQUEST_MATERIAL", "STOP"]
    reason: str = Field(min_length=1, max_length=1_000)
    missing_items: list[str] = Field(default_factory=list, max_length=5)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)


class _CardPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    short_conclusion: str = Field(min_length=1, max_length=1_500)
    business_mechanism: list[str] = Field(default_factory=list, max_length=5)
    measurable_links: list[str] = Field(default_factory=list, max_length=5)
    catalysts: list[str] = Field(default_factory=list, max_length=5)
    risks_and_review_signals: list[str] = Field(default_factory=list, max_length=5)
    missing_information: list[str] = Field(default_factory=list, max_length=8)
    evidence_ids: list[str] = Field(default_factory=list, max_length=30)


class QwenClient:
    def __init__(self, settings: QwenSettings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http_client = http_client or httpx.Client(timeout=settings.timeout_seconds)

    def complete(self, messages: Sequence[dict[str, str]], max_tokens: int = 800) -> str:
        request_body: dict[str, Any] = {
            "model": self._settings.model,
            "messages": list(messages),
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        if self._settings.disable_thinking:
            request_body["chat_template_kwargs"] = {"enable_thinking": False}
        response = self._post(request_body)
        # Some OpenAI-compatible gateways do not forward vLLM template
        # options. They receive one compatibility retry without that option.
        if response.status_code == 400 and "chat_template_kwargs" in request_body:
            request_body.pop("chat_template_kwargs")
            response = self._post(request_body)
        try:
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
            message = payload["choices"][0]["message"]
            content = message.get("content")
        except (KeyError, IndexError, TypeError, ValueError, httpx.HTTPStatusError) as error:
            raise QwenResponseError("Qwen returned an unusable chat-completions response") from error
        if not isinstance(content, str) or not content.strip():
            finish_reason = payload.get("choices", [{}])[0].get("finish_reason", "unknown")
            has_reasoning = bool(message.get("reasoning_content"))
            raise QwenResponseError(
                "Qwen returned an empty completion "
                f"(finish_reason={finish_reason}, reasoning_content={has_reasoning})"
            )
        return content

    def _post(self, request_body: dict[str, Any]) -> httpx.Response:
        return self._http_client.post(
            f"{self._settings.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._settings.api_key}"},
            json=request_body,
        )


class LlmEvidenceAssessor:
    """Ask Qwen for one allowed action, then validate its answer locally."""

    def __init__(self, client: QwenClient) -> None:
        self._client = client

    def assess(
        self,
        company_name: str,
        research_question: str,
        evidence: Sequence[EvidenceFragment],
    ) -> AgentDecision:
        content = self._client.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Ты выбираешь следующий шаг в контролируемом исследовании компании. "
                        "Верни только JSON без Markdown. Допустимы action: CREATE_DRAFT, "
                        "REQUEST_MATERIAL, STOP. REQUEST_MATERIAL должен назвать конкретный "
                        "недостающий обязательный материал; STOP — только для неустранимой проблемы. "
                        "Если вопрос не относится к инвестиционному исследованию указанной компании "
                        "по переданным материалам, выбирай STOP и коротко объясняй границу сервиса. "
                        "Если уже есть годовой отчёт и консолидированная МСФО-отчётность, выбирай "
                        "CREATE_DRAFT: необязательные пробелы нужно перечислить в карточке, а не "
                        "запрашивать новый документ."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "company_name": company_name,
                            "research_question": research_question,
                                "evidence": [
                                    {
                                        "evidence_id": fragment.evidence_id,
                                        "source_id": fragment.source_id,
                                        "document_kind": fragment.kind.value,
                                        "page_number": fragment.page_number,
                                        "text": fragment.text,
                                    }
                                    for fragment in evidence
                                ],
                            "required_schema": {
                                "action": "CREATE_DRAFT | REQUEST_MATERIAL | STOP",
                                "reason": "short explanation",
                                "missing_items": ["specific source if needed"],
                                "evidence_ids": ["ids used for the decision"],
                            },
                        },
                        ensure_ascii=False,
                    ),
                },
            ]
        )
        try:
            parsed = _DecisionPayload.model_validate_json(_strip_code_fence(content))
        except ValidationError as error:
            raise QwenResponseError("Qwen decision does not match the required JSON schema") from error
        return AgentDecision(
            action=AgentAction(parsed.action),
            reason=parsed.reason,
            missing_items=tuple(parsed.missing_items),
        )


class LlmCardGenerator:
    """Generate a source-grounded, non-advisory research-card draft."""

    def __init__(self, client: QwenClient) -> None:
        self._client = client

    def generate(
        self,
        company_name: str,
        research_question: str,
        version: int,
        evidence: Sequence[EvidenceFragment],
        revision_comment: str | None,
    ) -> DraftCard:
        content = self._client.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Ты готовишь исследовательскую карточку российской публичной компании. "
                        "Не давай рекомендации купить, продать или выбрать цену. Используй только "
                        "переданные фрагменты. Верни только JSON без Markdown. Каждый смысловой "
                        "Давай проверяемые факты; интерпретацию добавляй только когда она "
                        "действительно нужна и формулируй осторожно. Верни компактный ответ: не "
                        "более трёх пунктов в каждом списке. Укажи evidence_ids общим списком "
                        "использованных фрагментов. Если данных не хватает, укажи это в "
                        "missing_information, а не додумывай факт."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "company_name": company_name,
                            "research_question": research_question,
                            "revision_comment": revision_comment,
                            "evidence": [_evidence_payload(fragment) for fragment in evidence],
                            "required_schema": {
                                "title": "string",
                                "short_conclusion": "string",
                                "business_mechanism": ["short fact or cautious interpretation"],
                                "measurable_links": ["short metric or relationship"],
                                "catalysts": ["short event or condition"],
                                "risks_and_review_signals": ["short risk or review signal"],
                                "missing_information": ["specific missing source or value"],
                                "evidence_ids": ["ids used"],
                            },
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            max_tokens=1_600,
        )
        try:
            parsed = _CardPayload.model_validate_json(_strip_code_fence(content))
        except ValidationError as error:
            raise QwenResponseError("Qwen card does not match the required JSON schema") from error
        allowed_ids = {fragment.evidence_id for fragment in evidence}
        if not set(parsed.evidence_ids).issubset(allowed_ids):
            raise QwenResponseError("Qwen card references evidence not present in the input")
        return DraftCard(
            version=version,
            title=parsed.title,
            body=_format_card_body(parsed),
        )


def _evidence_payload(fragment: EvidenceFragment) -> dict[str, object]:
    return {
        "evidence_id": fragment.evidence_id,
        "source_id": fragment.source_id,
        "document_kind": fragment.kind.value,
        "page_number": fragment.page_number,
        "text": fragment.text,
    }


def _format_card_body(payload: _CardPayload) -> str:
    sections = [
        ("Короткий вывод", [payload.short_conclusion]),
        ("Механизм бизнеса", payload.business_mechanism),
        ("Измеримые звенья", payload.measurable_links),
        ("Катализаторы", payload.catalysts),
        ("Риски и сигналы пересмотра", payload.risks_and_review_signals),
        ("Чего не хватает", payload.missing_information),
        ("Использованные фрагменты", payload.evidence_ids),
    ]
    return "\n\n".join(
        f"## {heading}\n" + "\n".join(f"- {item}" for item in items)
        for heading, items in sections
        if items
    )


def _strip_code_fence(content: str) -> str:
    stripped = content.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        stripped = stripped.split("\n", maxsplit=1)[-1]
        stripped = stripped.rsplit("```", maxsplit=1)[0]
    return stripped.strip()
