# Issue #11 — structured deadlines для писем

Статус: design только, не блокирует RC4+RC5 integration. Реализация требует отдельный небольшой MR после стабилизации текущего дерева.

## Контракт

В `GigaChatAnalysis` добавить optional `deadline_at: datetime | None = null`. Значение возвращается только при явном сроке в исходном письме: дата/время и timezone либо точный offset. Нельзя угадывать срок по `created_at`, встрече, теме или `next_step`.

Если источник не содержит точного срока, поле `null`. Если текст содержит только относительное время без надежной привязки к дате, `null`; относительный срок может быть вычислен только при явной опорной дате в самом письме.

`AttentionItem.deadline_at` и `AnalysisResult.deadline_at TIMESTAMPTZ NULL` используют то же значение. Старые анализы и responses получают `null`, поэтому additive response backward compatible.

## AI schema/prompt

- Pydantic `datetime` сохраняет ISO 8601 timezone. Naive values отклоняются.
- Prompt требует возвращать точную дату/время и timezone только из текста; не выдумывать deadline.
- Невалидный structured output не создает LIVE analysis и не вызывает повторный completion сверх budget.
- Измененное письмо с новым сроком — новый analysis по существующему content-hash/budget rules. Неизменное письмо не расходует AI.

## Persistence/notification

Будущая уникальная Alembic migration после `20261210_0004`: nullable `analysis_results.deadline_at`. Не менять RC4/RC5 revisions или merge revision.

RC5 может создавать напоминания за 24h и 2h без нового AI call:

```text
deadline:<analysis_item_id>:<offset_minutes>
```

Дедуп по analysis ID и offset, а не по содержимому письма. Если deadline изменился, новый analysis item дает новую пару, старые напоминания отменяются/заменяются по правилам RC5. Tenant/owner и privacy settings обязательны. Пустое `deadline_at` не создает уведомлений.

Общий раздел дайджеста «Ближайшие дедлайны» может объединять email `deadline_at` и calendar `deadline_event_ids` без дополнительных GigaChat calls. Нельзя извлекать сроки из текста в worker отдельной эвристикой.

## Tests

- deadline с timezone, null, naive rejection, invalid date и отсутствие hallucinated deadline;
- old AnalysisResult с null остается valid;
- upsert/change только по changed content и AI budget;
- 24h/2h dedup, changed deadline replacement, tenant isolation и privacy mute;
- нет AI calls для digest generation.
