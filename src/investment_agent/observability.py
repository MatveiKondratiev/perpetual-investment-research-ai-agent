"""Small structured logging boundary shared by API, worker and Activities."""

from __future__ import annotations

import json
import logging
from typing import Any


LOGGER = logging.getLogger("investment_agent")
LOGGER.setLevel(logging.INFO)


def configure_structured_logging() -> None:
    """Configure container stdout once for compact JSON operational events."""

    logging.basicConfig(level=logging.INFO, format="%(message)s")


def log_event(event: str, **fields: Any) -> None:
    """Emit machine-readable operational evidence without source document text."""

    LOGGER.info(
        json.dumps(
            {"event": event, **fields},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
    )
