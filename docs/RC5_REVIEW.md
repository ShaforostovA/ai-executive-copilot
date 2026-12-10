# RC5 — дополнительное ревью безопасности и корректности

Дата: 10.12.2026. Объект: ветки `feat/claude/rc5-*` до `feat/claude/rc5-calendar-notifications@1748297`.
Исправления — ветка `feat/claude/rc5-review-hardening` (stacked, этап 8). Реальные Telegram, Calendar и GigaChat API не вызывались.

Шкала: **важно** — дефект, который мог привести к утечке, потере или дублированию уведомлений; **средне** — деградация надежности; **замечание** — ограничение, задокументировано.

## 1. Найденные и исправленные дефекты

| # | Область | Дефект | Важность | Исправление | Regression test |
|---|---|---|---|---|---|
| R1 | отсутствие пропусков | `AnalysisNotificationSource` выбирал строки окна lookback (2 мин) и новые строки одним запросом с `LIMIT`. Если за водяным знаком было больше `producer_batch_size` (100) уже обработанных анализов (пакетная синхронизация почты), пакет заполнялся ими, watermark не двигался, и новые уведомления владельца **больше никогда не создавались**. | важно | Два запроса: новые строки строго после `(created_at, id)` двигают watermark; «опоздавшие» строки окна lookback берутся только без строки в outbox (`NOT EXISTS` по dedup key). | `test_watermark_is_not_stalled_by_burst_behind_it` |
| R2 | отмена после unlink, приватность | Dispatcher читал привязку, закрывал сессию и затем ждал rate limiter (до `retry_after` при 429). Unlink или перепривязка к другому Telegram в этот момент не останавливали отправку: сообщение уходило в **отключенный или чужой** чат. `unlink` не отменял строки в статусе `SENDING`. | важно | Непосредственно перед Bot API: в одной транзакции `FOR UPDATE` строки outbox (проверка lease) и `FOR SHARE` привязки (`ACTIVE`, тот же `chat_id`). Unlink, завершившийся раньше, отменяет отправку (`CANCELLED not_linked`); начавшийся позже ждет окончания отправки. | `test_unlink_while_waiting_for_rate_limit_sends_nothing`, `test_relink_to_other_telegram_while_waiting_sends_nothing` |
| R3 | конкурентные workers | Если ожидание превышало lease (60 с), другой worker забирал строку и отправлял ее повторно; первый тоже отправлял и перезаписывал итог. | важно | Lease как токен владения: отправка и `finish()` только при совпадении `lease_until`; потерявший lease worker ничего не делает. | `test_lease_taken_over_during_wait_is_left_to_new_holder` |
| R4 | привязка | 403 от старого чата вызывал `unlink(owner)` и мог отозвать **новую** привязку владельца, сделанную в это время. | средне | `revoke_link(link_id)`: отзывается только использованная привязка, очередь отменяется только если она еще была активной. | `test_blocked_old_chat_does_not_revoke_new_link` |
| R5 | восстановление после перезапуска | Строка, на которой процесс падал, бесконечно забиралась заново после истечения lease (attempts не росли); исключение при рендеринге давало бесконечные `RETRY`. | средне | Повторный захват `SENDING` с истекшим lease считается попыткой; после `max_attempts` → `FAILED unknown`. Исключения рендеринга идут через `_retry_or_fail`. | `test_expired_lease_counts_as_attempt_and_fails_after_max`, `test_render_crash_is_retried_then_failed` |
| R6 | изоляция владельцев | Исключение producer одного владельца (поврежденные данные, ошибка календаря) прерывало цикл для **всех** владельцев. | средне | Producers выполняются по владельцам с изоляцией ошибок; в лог пишется только тип исключения. | `test_producer_failure_is_isolated_per_owner` |
| R7 | календарь | Временная ошибка чтения календаря отменяла все queued напоминания как `source_changed`. | средне | `CalendarSnapshot.transient`: reconcile оставляет строки в очереди, dispatcher повторяет (`RETRY source_unavailable`). Отключенный календарь по-прежнему отменяет. | `test_transient_calendar_outage_retries_instead_of_cancelling`, `test_disconnected_calendar_cancels_queued_reminder` |
| R8 | календарь, приватность | Правка уже доставленного напоминания использовала `telegram_message_id` в **текущем** чате; после перепривязки к другому Telegram мог быть изменен чужой (несвязанный) message ID. Два worker могли править одно сообщение. | средне | Правятся только сообщения, отправленные после `linked_at` текущей привязки; атомарная резервация правки (`payload.outdated`). | `test_outdated_edit_skips_messages_of_previous_link`, `test_outdated_edit_is_claimed_once` |
| R9 | календарь | RC4 считает all-day события (отпуск, день рождения) конфликтующими со всеми встречами дня → шум. | замечание | All-day события исключены из уведомлений о конфликтах и счетчика в дайджесте. | `test_all_day_events_are_not_schedule_conflicts` |

Дополнительно: reconcile читает календарь один раз на владельца, а не на каждую строку очереди.

## 2. Проверено, дефектов нет

**Одноразовая привязка Telegram.**
- Токен: `secrets.token_urlsafe(32)` (256 бит), в БД только SHA-256, TTL 10 минут, предыдущие токены владельца аннулируются при выпуске нового и при unlink.
- Потребление токена атомарно: `SELECT … FOR UPDATE`, затем `consumed_at`. Параллельный `/start` с тем же токеном создает одну привязку (`test_concurrent_start_with_same_token_links_once`). Формат токена проверяется до обращения к БД.
- Только личный чат и `chat_id == telegram_user_id`. Привязка создается в статусе PENDING и активируется только подтверждением владельца в веб-приложении (сессия + CSRF). Username, email и имя не используются для сопоставления.
- Частичные уникальные индексы: одна открытая привязка на владельца и на Telegram user. Перебор `/start` ограничен (`start_attempts_per_window`).

**Изоляция tenant/owner и общая очередь.** Каждая строка outbox несет `organization_id` + `owner_id` (FK на `organizations` и `users`), уникальность dedup — в пределах владельца. Все чтения при доставке выполняются по паре из строки: активная привязка, настройки, `EventReader` (фильтр по обеим таблицам `analysis_results` и `source_messages`), календарь (`CalendarService.events` RC4 фильтрует по `organization_id` и `owner_id`), проблемы интеграций. Строка с подмененным `analysis_id` чужой организации рендерится как отсутствующая → `SKIPPED`, ничего не отправляется (`test_shared_queue_never_crosses_organizations`). Команды бота заново определяют владельца по Telegram user id + chat id; callback-кнопки проверяют то же. API `/telegram/*` и `/notifications/*` берут владельца только из серверной сессии.

**Отсутствие повторов.** Dedup key на владельца для всех источников; календарь — по occurrence и версии. At-least-once: дубль возможен только при неоднозначном сетевом сбое после отправки или падении процесса между отправкой и записью итога; это задокументировано, exactly-once не обещается.

**Токены.** Bot token — `SecretStr`, только на сервере; в URL запросов, но `RedactTelegramTokenFilter` вырезает его из логов `httpx`/`httpcore`; исключения transport создаются без URL (`from None`); в `last_error` пишутся только коды. Тест `test_live_transport_logs_contain_no_secrets`.

**Приватность.** `MINIMAL` по умолчанию; тело письма и описание события не отправляются ни в каком режиме (описание события отбрасывается при разборе); CalDAV href, calendar_id, UID, пароли приложений не попадают в сообщения.

**Rate limits.** 429 → пауза на `retry_after` для всего процесса, попытка не засчитывается; глобальный лимит 25 msg/s и 1,1 с на чат.

**Миграции.** `rc5_20261210_0001` и `rc5_20261210_0002` только добавляют объекты; пробный merge с RC4 → пустая merge revision → 1 head; `downgrade base`/`upgrade head` и путь RC3 (`20261126_0002`) → объединенный head → обратно без изменения почтовых данных (см. `docs/RC4_RC5_JOINT_ACCEPTANCE.md`).

## 3. Остаточные ограничения (не дефекты, задокументированы)

- Rate limiter действует в пределах процесса: несколько экземпляров worker умножают глобальный лимит. Рекомендуется один `telegram-service` на VPS.
- Ответы бота на команды не проходят через limiter worker (единичные ответы пользователю; 429 логируется).
- При перепривязке того же владельца к другому Telegram отложенные уведомления уходят в новый чат (данные того же владельца); уведомление, ожидавшее отправки в момент перепривязки, отменяется.
- Резервация правки устаревшего напоминания (`payload.outdated = editing`) после падения процесса не снимается: такое напоминание не будет отредактировано (best-effort).
- RC4 `CalendarService.events` не фильтрует по `calendar_calendars.selected`; если RC4 хранит события снятых с выбора календарей, они попадут и в уведомления. Вопрос передан Kimi (Issue «RC4 → RC5: публичное чтение событий»).

## 4. Итог проверок (ветка `feat/claude/rc5-review-hardening`)

- Backend: **195 passed** (115 unit + 80 PostgreSQL), 1 module skipped (adapter RC4 без RC4); три последовательных прогона integration без нестабильностей.
- Пробный merge с `origin/feat/kimi/rc4-final-regression@220f017` (локально, не push): **208 passed**, 1 head.
- Frontend: lint, typecheck, Vitest 94 passed.
- CI: **CI BLOCKED**.
