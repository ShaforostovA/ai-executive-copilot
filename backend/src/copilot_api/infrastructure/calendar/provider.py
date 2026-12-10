from abc import ABC, abstractmethod
from datetime import datetime

from copilot_api.infrastructure.calendar.models import (
    CalendarBatch,
    CalendarInfo,
)


class CalendarProvider(ABC):
    @abstractmethod
    async def list_calendars(self, username: str, password: str) -> list[CalendarInfo]:
        raise NotImplementedError

    async def verify_credentials(self, username: str, password: str) -> None:
        await self.list_calendars(username, password)

    @abstractmethod
    async def fetch_events(
        self,
        username: str,
        password: str,
        calendars: list[CalendarInfo],
        start: datetime,
        end: datetime,
    ) -> CalendarBatch:
        raise NotImplementedError
