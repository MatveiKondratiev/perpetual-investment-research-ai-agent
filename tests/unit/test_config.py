from investment_agent.config import Settings


def test_settings_use_safe_local_defaults() -> None:
    settings = Settings.from_env({})

    assert settings.environment == "local"
    assert settings.temporal_address == "localhost:7233"
    assert settings.temporal_task_queue == "investment-research"
    assert settings.admission_policy == "ROUND_ROBIN"
    assert settings.admission_global_limit == 3
    assert settings.admission_tenant_limit == 2
    assert settings.admission_queue_limit == 120
    assert settings.agent_decision_mode == "auto"
    assert settings.simulated_initial_action == "CREATE_DRAFT"


def test_settings_accept_explicit_runtime_values() -> None:
    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "DATABASE_URL": "postgresql+asyncpg://test",
            "TEMPORAL_ADDRESS": "temporal.test:7233",
            "TEMPORAL_NAMESPACE": "research",
            "TEMPORAL_TASK_QUEUE": "test-queue",
            "ADMISSION_POLICY": "FIFO",
            "ADMISSION_GLOBAL_LIMIT": "5",
            "ADMISSION_TENANT_LIMIT": "2",
            "ADMISSION_QUEUE_LIMIT": "25",
        }
    )

    assert settings.environment == "test"
    assert settings.database_url == "postgresql+asyncpg://test"
    assert settings.temporal_address == "temporal.test:7233"
    assert settings.temporal_namespace == "research"
    assert settings.temporal_task_queue == "test-queue"
    assert settings.admission_policy == "FIFO"
    assert settings.admission_global_limit == 5
    assert settings.admission_tenant_limit == 2
    assert settings.admission_queue_limit == 25
    assert settings.agent_decision_mode == "auto"
    assert settings.simulated_initial_action == "CREATE_DRAFT"
