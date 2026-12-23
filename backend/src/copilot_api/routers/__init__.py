from fastapi import APIRouter

from copilot_api.notifications.router import router as notifications_router
from copilot_api.routers.assistant import router as assistant_router
from copilot_api.routers.auth import router as auth_router
from copilot_api.routers.calendar import calendar_router, integration_router
from copilot_api.routers.dashboard import router as dashboard_router
from copilot_api.routers.planner import planner_router
from copilot_api.routers.semantic import router as semantic_router
from copilot_api.routers.settings import router as settings_router
from copilot_api.routers.workflow import router as workflow_router
from copilot_api.routers.yandex import router as yandex_router
from copilot_api.telegram.router import router as telegram_router
from copilot_api.transcription.router import router as meetings_router

api_v1_router = APIRouter()
api_v1_router.include_router(settings_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(workflow_router)
api_v1_router.include_router(yandex_router)
api_v1_router.include_router(integration_router)
api_v1_router.include_router(calendar_router)
api_v1_router.include_router(planner_router)
api_v1_router.include_router(semantic_router)
api_v1_router.include_router(assistant_router)
api_v1_router.include_router(telegram_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(meetings_router)
