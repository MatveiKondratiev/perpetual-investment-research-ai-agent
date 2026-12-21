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
    admission_policy: str
    admission_global_limit: int
    admission_tenant_limit: int
    admission_queue_limit: int
    agent_decision_mode: str
    simulated_initial_action: str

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
            admission_policy=source.get("ADMISSION_POLICY", "ROUND_ROBIN"),
            admission_global_limit=int(source.get("ADMISSION_GLOBAL_LIMIT", "3")),
            admission_tenant_limit=int(source.get("ADMISSION_TENANT_LIMIT", "2")),
            admission_queue_limit=int(source.get("ADMISSION_QUEUE_LIMIT", "120")),
            # Test switches keep recovery and routing checks independent from
            # university-network access to Qwen. Ordinary local runs use auto.
            agent_decision_mode=source.get("AGENT_DECISION_MODE", "auto"),
            simulated_initial_action=source.get("SIMULATED_INITIAL_ACTION", "CREATE_DRAFT"),
        )

