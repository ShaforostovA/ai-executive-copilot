# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""RC5 ↔ RC4 adapter: RC4CalendarFeed reads real RC4 tables through CalendarService.events.

Skipped on the RC5 branch alone; runs once RC4 (`copilot_api.services.calendar`) is merged.
Rows are inserted directly (no CalDAV, no credentials) as RC4 sync would store them.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import delete, update

pytest.importorskip("copilot_api.services.calendar")

from rc5_support import (  # noqa: E402, F401
    add_connection,
    create_owner,
    database_url,
    rc5_migrated,
    session_factory,
)
from test_rc5_calendar_postgres import calendar_stack, rows, save_settings  # noqa: E402
from test_rc5_outbox_postgres import link_owner  # noqa: E402

from copilot_api.infrastructure.database import models  # noqa: E402
from copilot_api.notifications.calendar_feed import (  # noqa: E402
    CALENDAR_NOT_CONNECTED,
    RC4CalendarFeed,
)

pytestmark = pytest.mark.asyncio


async def add_rc4_event(factory, owner, calendar, start, *, summary, uid, status="CONFIRMED"):
    record_id = uuid4()
    occurrence = f"{uid}:{start:%Y%m%dT%H%M%SZ}"
    async with factory() as session:
        session.add(
            models.CalendarEventRecord(
                id=record_id,
                organization_id=owner.organization_id,
                owner_id=owner.user_id,
                calendar_id=calendar,
                source_message_id=None,
                uid=uid,
                occurrence_id=occurrence,
                resource_href=f"/calendars/synthetic/{uid}.ics",
                etag='"synthetic"',
                content_hash=uuid5(calendar, occurrence).hex,
                summary=summary,
                description="Конфиденциальное описание",
                location=None,
                start_at=start,
                end_at=start + timedelta(minutes=60),
                time_zone="Europe/Moscow",
                all_day=False,
                status=status,
            )
        )
        await session.commit()
    return record_id


async def test_rc4_feed_reads_owner_scoped_events(session_factory) -> None:
    owner = await create_owner(session_factory)
    other = await create_owner(session_factory, email="other@example.test")
    feed = RC4CalendarFeed()
    assert feed.integrated
    now = datetime.now(UTC)
    async with session_factory() as session:
        snapshot = await feed.snapshot(session, owner.organization_id, owner.user_id, now, now)
    assert not snapshot.available and snapshot.reason == CALENDAR_NOT_CONNECTED

    connection = await add_connection(session_factory, owner, provider="yandex_calendar")
    calendar = uuid4()
    async with session_factory() as session:
        session.add(
            models.CalendarCollection(
                id=calendar,
                connection_id=connection,
                calendar_id="synthetic",
                href="/calendars/synthetic/",
                name="Рабочий",
                selected=True,
            )
        )
        await session.commit()
    meeting = await add_rc4_event(
        session_factory, owner, calendar, now + timedelta(minutes=10), summary="Совет", uid="a"
    )
    overlap = await add_rc4_event(
        session_factory, owner, calendar, now + timedelta(minutes=20), summary="Звонок", uid="b"
    )
    deadline = await add_rc4_event(
        session_factory,
        owner,
        calendar,
        now + timedelta(hours=30),
        summary="Дедлайн по отчету",
        uid="c",
    )
    await add_rc4_event(
        session_factory,
        owner,
        calendar,
        now + timedelta(minutes=5),
        summary="Отменено",
        uid="d",
        status="CANCELLED",
    )

    async with session_factory() as session:
        snapshot = await feed.snapshot(
            session, owner.organization_id, owner.user_id, now, now + timedelta(hours=72)
        )
        empty = await feed.snapshot(
            session, other.organization_id, other.user_id, now, now + timedelta(hours=72)
        )
    assert snapshot.available and not empty.available
    assert {item.event_id for item in snapshot.occurrences} == {meeting, overlap, deadline}
    ((first, second),) = snapshot.conflict_pairs()
    assert {first.event_id, second.event_id} == {meeting, overlap}
    assert snapshot.deadline_event_ids == frozenset({deadline})

    await link_owner(session_factory, owner)
    await save_settings(session_factory, owner)
    worker, transport, _ = calendar_stack(session_factory, feed)
    await worker.run_cycle()
    categories = sorted(row.category for row in await rows(session_factory))
    assert categories == ["DEADLINE", "MEETING", "SCHEDULE_CONFLICT"]  # "b" is 20 min away
    texts = "\n".join(message.text for message in transport.sent)
    assert "Конфиденциальное описание" not in texts and "/calendars/" not in texts
    assert await worker.run_cycle() == (0, 0)

    # RC4 sync moves the deadline event and deletes the cancelled meeting (RC4 deletes the
    # CalendarEventRecord and its SourceMessage for CANCELLED/removed events).
    async with session_factory() as session:
        moved_start = now + timedelta(hours=50)
        await session.execute(
            update(models.CalendarEventRecord)
            .where(models.CalendarEventRecord.id == deadline)
            .values(start_at=moved_start, end_at=moved_start + timedelta(minutes=60))
        )
        await session.execute(
            delete(models.CalendarEventRecord).where(models.CalendarEventRecord.id == meeting)
        )
        await session.commit()
    await worker.run_cycle()
    edits = [item.text for item in transport.edited]
    assert any("отменено" in text for text in edits)  # delivered meeting reminder
    assert any("изменилось" in text for text in edits)  # delivered deadline reminder
    assert "(срок изменен)" in transport.sent[-1].text
    deadlines = await rows(session_factory, "DEADLINE")
    assert len(deadlines) == 2 and all(row.status == "SENT" for row in deadlines)
