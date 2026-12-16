from fastapi import HTTPException, Request

from copilot_api.core.request_guards import SlidingWindowRateLimiter
from copilot_api.telegram.settings import TelegramSettings, get_telegram_api_settings


def get_telegram_settings_dependency(request: Request) -> TelegramSettings:
    """App-scoped override (tests, demo server) or environment settings."""
    override = getattr(request.app.state, "telegram_settings", None)
    return override if isinstance(override, TelegramSettings) else get_telegram_api_settings()


def rate_limit(request: Request, name: str, attempts: int, key: str, message: str) -> None:
    """Per-process sliding window limiter stored lazily on app.state (no main.py change)."""
    limiters: dict[str, SlidingWindowRateLimiter] = (
        getattr(request.app.state, "rc5_rate_limiters", None) or {}
    )
    if not limiters:
        request.app.state.rc5_rate_limiters = limiters
    limiter = limiters.get(name)
    if limiter is None or limiter.attempts != attempts:
        limiter = SlidingWindowRateLimiter(attempts, 60.0)
        limiters[name] = limiter
    if not limiter.allow(key):
        raise HTTPException(status_code=429, detail=message)


def require_mock_demo(request: Request, settings: TelegramSettings) -> None:
    """Mock-only helpers exist only for local demo and tests, never in production."""
    environment = request.app.state.settings.environment
    if settings.transport != "mock" or environment == "production":
        raise HTTPException(status_code=404, detail="Not found.")
