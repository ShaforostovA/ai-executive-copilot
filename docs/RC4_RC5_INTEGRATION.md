# RC4 + RC5 final integration status

Дата: 11.12.2026. Отдельная локальная integration branch, не разрешение на merge Claude MR.

## 1. Фактические SHAs

- RC4 final: `220f017eab2b099b41ca4f74c31d273e38d8fb7c`.
- RC5 review hardening: `4f89418f72dce3a9ced46cc9a152acf1aed5939b` (включает `9edc129` и documentation update).
- CI infrastructure: `77c8bd6` (все `backend/tests/integration`).
- RC6 architecture: `67bcff1`.
- Integration base: `integration/kimi/rc4-rc5`, обычный merge RC4 final + RC5 hardening, без изменения веток Claude.

## 2. Граф и безопасный merge order

```text
!32 CI runner
└── RC4: !28 → !29 → !30 → !31 → !33
    └── RC5: !35 → !36 → !37 → !38 → !39 → !40 → !41
        └── integration MR с !42 + merge revision 20261210_0004
            └── !34 RC6 semantic architecture
```

Нельзя объединять !42 отдельно без merge revision: после !41 `main` содержит обе migration ветви и получил бы два heads. После !41 нужен отдельный согласованный integration MR, включающий !42 и merge revision `20261210_0004`, либо сам !42 должен содержать эту revision при merge. Так сохраняются авторство и все commits, но main всегда имеет один Alembic head.

После каждого stacked MR следующий синхронизируется обычным `merge origin/main`, без force push. Полный regression выполняется и для integration MR. Каждый merge требует успешного обязательного CI.

## 3. Alembic

```text
20261126_0002 (RC3)
├── 20261210_0003 (RC4 calendar)
└── rc5_20261210_0001 → rc5_20261210_0002 (RC5 meeting lead time)
          \__________________________20261210_0004 (merge)
```

Merge revision пустая и не меняет опубликованные RC4/RC5 migrations. Ее родители — `20261210_0003` и `rc5_20261210_0002`.

Проверено на одноразовых PostgreSQL 17 databases:

- clean upgrade head;
- RC3 `20261126_0002` + synthetic user/source/analysis → head;
- RC4 `20261210_0003` + synthetic user/source/analysis → head;
- RC5 `rc5_20261210_0002` + synthetic user/source/analysis → head;
- downgrade base → upgrade head;
- `alembic heads` возвращает только `20261210_0004`.

User/source/analysis сохранены во всех upgrade paths. Production migration/restore не выполнялись.

## 4. Функциональная интеграция

- Calendar/Notifications routers и Calendar/Telegram cards сохранены.
- Dashboard source selection не зависит от порядка карточек.
- RC5 calendar feed использует новый стабильный `read_calendar_events` API, а не конструктор CalendarService.
- `selected_only=True` исключает deselected calendars из уведомлений; default Dashboard history сохраняется.
- `now` делает deadline checks детерминированными.
- Issue #11 design для email deadlines: `docs/DEADLINE_EXTRACTION.md`.
- Issue #12 public read contract: `docs/CALENDAR_PUBLIC_READ_API.md`.

## 5. Полный regression

| Проверка | Результат |
|---|---:|
| Backend unit | **124 passed + 1 intentional duplicate skip** |
| Все PostgreSQL integration files | **86 passed** |
| Backend всего | **210 passed** |
| Frontend Vitest | **101 passed** |
| Playwright desktop/mobile | **26 passed + 4 live skipped** |
| **Итого** | **337 passed** |
| Targeted RC4 adapter/calendar/review | **26 passed** |
| Ruff/format/compileall/pip check | PASS |
| ESLint/TypeScript/production build | PASS |
| Docker builds / Compose | PASS |
| npm audit | 0 vulnerabilities |

Calendar adapter действительно выполняется и использует RC4 tables. Покрыты mail/calendar notifications, upcoming/reschedule/cancel, changed notifications, conflicts, deadline categories, morning/evening digests, retry/backoff, concurrency, dedup, unlink, privacy, tenant isolation, AI budget и детерминированные digests без AI calls.

## 6. Блокеры

- Shared Runner quota: MR pipelines имеют `ci_quota_exceeded`; project runner еще не зарегистрирован. Ни один MR не объединен без success.
- Требуется project runner по `docs/SELF_HOSTED_RUNNER.md` и последовательный запуск pipelines по графу выше.
- Реальные Yandex/GigaChat/Telegram/VPS не использовались. Release tags/deployment не выполнялись.
- Email structured deadlines (#11) — только design, реализация отдельным MR после стабилизации.


## 7. Накопленные RC6/RC7/CI dependencies

Актуальный рекомендуемый порядок после восстановления runner:

```text
!32 CI infrastructure
└── RC4: !28 → !29 → !30 → !31 → !33
    └── RC5: !35 → !36 → !37 → !38 → !39 → !40 → !41
        └── integration MR с !42 + merge revision 20261210_0004
            └── !34 RC6 architecture
                └── !45 semantic providers
                    └── !46 semantic search + local assistant
                        └── следующий stabilization MR (grounding, retention, benchmark, unified CI)
                            └── RC8 !43/!44 и согласованный RC8.2
```

Стабилизация включает коммит !32, поэтому его изменения не создают конкурирующую CI configuration. Любой merge требует успешного обязательного CI. !42 по-прежнему нельзя объединять отдельно без merge revision, иначе `main` получит два Alembic heads.

`feat/claude/rc8-persistence` создается от `integration/kimi/rc4-rc5@9678fe2` с parent `20261210_0004` и revision `rc8_20261214_0001`. Только после публикации этой persistence и повторной проверки graph создается отдельная RC6 integration с `rc6_20261214_0001` (indexing outbox/state) и последующей conversation history. Новых integration branches без RC8 persistence не требуется.
