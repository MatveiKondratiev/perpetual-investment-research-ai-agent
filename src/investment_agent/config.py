"""Local configuration. Secrets stay in the ignored .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings needed by the API and future worker."""

    environment: str
    database_url: str
    temporal_address: str
    temporal_namespace: str
    temporal_task_queue: str
    source_root: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        source = environ if environ is not None else os.environ
        return cls(
            environment=source.get("APP_ENV", "local"),
            database_url=source.get(
                "DATABASE_URL",
                "postgresql+asyncpg://investment_agent:local-development-password@"
                "localhost:5432/investment_agent",
            ),
            temporal_address=source.get("TEMPORAL_ADDRESS", "localhost:7233"),
            temporal_namespace=source.get("TEMPORAL_NAMESPACE", "default"),
            temporal_task_queue=source.get("TEMPORAL_TASK_QUEUE", "investment-research"),
            source_root=source.get("SOURCE_ROOT", "DATA EXAMPLES"),
        )

