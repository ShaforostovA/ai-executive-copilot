# RC4 Yandex Calendar — architecture decision

Статус: provider layer реализован и mock-tested; live Yandex Calendar не вызывался. Shared contract/dependencies зафиксированы в GitLab Issue #6.

## 1. Официально поддерживаемый transport

[Yandex Calendar sync documentation](https://yandex.com/support/calendar/sync/sync-desktop.html) указывает CalDAV, отдельный app password типа Calendar, HTTPS `caldav.yandex.ru`, principal `/principals/users/<login>@yandex.ru/` и SSL.

Используются стандарты:

- RFC 4791 CalDAV: PROPFIND discovery и REPORT calendar-query;
- RFC 6578 collection sync: REPORT sync-collection и sync-token;
- RFC 5545 iCalendar: UID, DTSTART/DTEND, TZID, RRULE, EXDATE, RECURRENCE-ID, STATUS.

Не используются undocumented REST endpoints. Adapter не содержит PUT, DELETE, POST, MKCALENDAR или event editing. External calendar read-only.

## 2. Provider abstraction

`CalendarProvider` определяет `list_calendars`, `verify_credentials` и `fetch_events`.

- `YandexCalDAVClient` — production transport с Basic app-password auth, HTTPS validation, timeouts и bounded responses.
- `MockCalendarProvider` — synthetic calendars/events для local demo и tests.
- `CalendarInfo` — opaque stable calendar ID, href, display name, color, sync token.
- `CalendarEvent` — UID, stable occurrence ID, resource href, ETag, UTC start/end, original timezone, all-day, status, sequence и recurrence metadata.
- `CalendarBatch` — changed events, deleted resource hrefs, sync tokens и full-sync calendar IDs.

Credentials передаются только в adapter call и не включаются в models/logs/errors. Href discovery ограничен HTTPS same-origin, XML DOCTYPE/ENTITY отклоняется. Upstream response bodies не попадают в ошибки.

## 3. Discovery и verification

PROPFIND principal с `calendar-home-set`, затем PROPFIND home с `resourcetype`, `displayname`, `calendar-color`, `sync-token`. Verify вызывает только discovery и не загружает VEVENT content.

Actual Yandex home discovery и ответы production server остаются NOT TESTED до отдельного live acceptance. Наличие стандартного кода не доказывает совместимость конкретного аккаунта.

## 4. Events и recurrence

Calendar-query выполняется в UTC time-range. iCalendar parsing использует `icalendar`; RRULE expansion — `python-dateutil`. Легкие dependencies закреплены в lockfile.

- Aware datetime нормализуется в UTC с сохранением исходного TZID.
- All-day DATE сохраняет календарные даты как UTC midnight и не сдвигает день по локальному timezone.
- RRULE поддерживается через standards-compliant dateutil, включая INTERVAL/COUNT/UNTIL и другие правила библиотеки.
- EXDATE исключает occurrences.
- RECURRENCE-ID exceptions заменяют конкретный occurrence; cancelled status сохраняется для удаления в persistence.
- Стабильный occurrence key = UID + recurrence timestamp/master; он не меняется при сдвиге окна.
- Expansion ограничен 5000 instances для защиты ресурсов.

## 5. Incremental sync и deletion

При наличии sync-token выполняется sync-collection. Измененные VEVENT имеют ETag; removed resources передаются как deleted hrefs. При 404/410/501 token выполняется полный calendar-query.

Persistence должен:

- upsert changed occurrences по tenant/owner/calendar/occurrence;
- удалять occurrences измененного UID перед записью новой recurrence expansion;
- удалять cancelled events и deleted hrefs;
- при full sync удалять отсутствующие events только в том же query range;
- сохранять sync tokens только после успешного commit;
- не вызывать AI для unchanged ETag/sequence content.

## 6. Persistence и scheduler

MR `feat/kimi/calendar-persistence` реализует migration `20261210_0003_rc4_calendar.py`, selected calendars, sync state, manual/scheduled sync и API из Issue #6. Per-owner advisory lock переиспользован с mail через общий helper. Scheduler bounded, default disabled; Redis/Celery не добавляются.

Events обновляются по stable occurrence key, content hash предотвращает repeat AI. Cancelled/deleted/full-range missing events удаляются. Tokens коммитятся per-calendar после обработки, discovery их не продвигает. SourceMessage/AnalysisResult связываются через `source_id` для Dashboard и RC5 notifications.

Frontend и AI/Dashboard будут отдельными MR. RC5 Telegram может использовать source_type=`yandex_calendar` и итоговый API_CONTRACT без изменения calendar migration.
