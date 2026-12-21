from investment_agent.config import Settings


def test_settings_use_safe_local_defaults() -> None:
    settings = Settings.from_env({})

    assert settings.environment == "local"
    assert settings.temporal_address == "localhost:7233"
    assert settings.temporal_task_queue == "investment-research"


def test_settings_accept_explicit_runtime_values() -> None:
    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "DATABASE_URL": "postgresql+asyncpg://test",
            "TEMPORAL_ADDRESS": "temporal.test:7233",
            "TEMPORAL_NAMESPACE": "research",
            "TEMPORAL_TASK_QUEUE": "test-queue",
        }
    )

    assert settings.environment == "test"
    assert settings.database_url == "postgresql+asyncpg://test"
    assert settings.temporal_address == "temporal.test:7233"
    assert settings.temporal_namespace == "research"
    assert settings.temporal_task_queue == "test-queue"
