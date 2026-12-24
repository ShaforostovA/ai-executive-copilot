from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from copilot_api.core.config import Settings


def create_database_engine(
    settings: Settings, *, application_name: str = "copilot-api"
) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        **(
            {"pool_size": 5, "max_overflow": 3, "pool_timeout": 4}
            if settings.deployment_profile == "lite"
            else {}
        ),
        connect_args={
            "timeout": settings.database_connect_timeout_seconds,
            "server_settings": {"application_name": application_name},
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
