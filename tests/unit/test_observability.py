import json
import logging

from investment_agent.observability import LOGGER, configure_structured_logging, log_event


def test_structured_log_keeps_correlation_fields_without_document_contents(caplog: object) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER.name):  # type: ignore[attr-defined]
        log_event(
            "agent.action_selected",
            job_id="job-123",
            tenant_id="tenant-a",
            step="ASSESS_EVIDENCE",
            action="CREATE_DRAFT",
        )

    payload = json.loads(caplog.records[-1].message)  # type: ignore[attr-defined]
    assert payload == {
        "action": "CREATE_DRAFT",
        "event": "agent.action_selected",
        "job_id": "job-123",
        "step": "ASSESS_EVIDENCE",
        "tenant_id": "tenant-a",
    }


def test_logging_configuration_keeps_the_project_logger_at_info_level() -> None:
    configure_structured_logging()

    assert LOGGER.level == logging.INFO
