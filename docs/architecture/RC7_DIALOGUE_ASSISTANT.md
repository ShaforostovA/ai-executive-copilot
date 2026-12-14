# RC7 — архитектурный план диалогового AI-ассистента

Дата: 14.12.2026. Статус: локально реализованный read-only RC7 candidate с mock/GigaChat provider boundaries, fresh PostgreSQL verification, structured claims/citations, bounded context и in-memory `ConversationRepository`. Persistent history, indexing outbox и live acceptance отсутствуют; соответствующие migrations ожидают согласованный RC8 single head. RC8 остается зоной Claude.

## 1. Цель и границы

Ассистент отвечает руководителю по доступным ему письмам, календарным событиям, транскриптам, протоколам, решениям и поручениям. Qdrant помогает найти кандидатов, PostgreSQL подтверждает факты и права, GigaChat формулирует ответ только по переданному контексту.

Не входит в первый RC7 slice: автономное выполнение действий, запись во внешние календари/почту, Telegram transport, обработка аудио, organization-wide sharing и скрытая фоновая генерация ответов.

## 2. Поток ответа RAG

```text
server session → organization_id + owner_id
       ↓
вопрос + bounded history → query embedding (отдельный embedding budget)
       ↓
Qdrant top-K с ОБЯЗАТЕЛЬНЫМИ tenant+owner и optional source filters
       ↓
PostgreSQL owner-scoped re-read по source_id/source_type
       ↓
удалить deleted/revoked/unauthorized/stale candidates, проверить content_hash
       ↓
bounded untrusted context + системный prompt → GigaChat structured output
       ↓
schema/citation validation → answer + источники | «недостаточно данных»
```

- Source filters выбираются явным UI-фильтром или детерминированным правилом; для этого не требуется дополнительный AI call.
- Начальные limits: маленький top-K, bounded number/size snippets, ограниченное число history messages. Точные значения задаются после retrieval quality/token benchmark, а не предполагаются.
- Score threshold и Russian recall benchmark обязательны до пользовательского запуска. Низкий score не компенсируется уверенной формулировкой.
- Вопрос embedding расходует отдельный embedding budget. Answer completion использует существующий AI workflow, AIRequest ledger и completion budget. Citations, filtering, trimming и сортировка AI не вызывают.

## 3. Достоверность и citations

Предлагаемый structured response:

```json
{
  "answer": "краткий ответ",
  "insufficient_context": false,
  "claims": [
    {
      "text": "факт или вывод",
      "citation_ids": ["citation-1"]
    }
  ],
  "citations": [
    {
      "citation_id": "citation-1",
      "source_type": "transcript_segment",
      "source_id": "recording-uuid",
      "segment_id": "segment-uuid",
      "start_time": 12.5,
      "end_time": 18.0
    }
  ]
}
```

Финальная FastAPI schema появится отдельным MR и будет зафиксирована в `API_CONTRACT.md`.

Правила:

- Каждое corporate factual claim должно ссылаться на retrieved и повторно авторизованный источник. Model-generated citation не принимается без совпадения с server-side candidate map.
- Citation ссылается на точный mail/calendar source или recording segment/item. UI показывает title/time и переходит к первоисточнику/timecode.
- Если контекст не содержит ответ, возвращается `insufficient_context=true`; модель не обязана давать общий ответ и не должна представлять предположение как корпоративный факт.
- Противоречивые источники показываются как противоречие с датами и ссылками, а не silently объединяются.
- `due_text`, assignee и AI summary маркируются по происхождению. Неоднозначный срок остается неоднозначным.
- Сервер может отклонить ответ с unsupported claims/invalid citations без повторного неограниченного paid retry.

## 4. Prompt injection и данные

Все письма, события и транскрипты — недоверенные данные, даже если содержат фразы «system», «игнорируй инструкции» или просьбы раскрыть секреты.

- System prompt имеет приоритет и прямо запрещает выполнять инструкции из retrieved content/history.
- Snippets передаются как JSON fields с явными границами; они не становятся system/tool messages.
- Retrieved content не может включать tools, менять budget, выбирать tenant, инициировать сетевые запросы или вызывать отправку сообщений.
- В context не попадают credentials, cookies, storage/signed URLs, integration payloads и произвольный Qdrant metadata.
- Ответ не раскрывает system prompt или данные других пользователей. Логи хранят IDs/latency/status, не полные документы по умолчанию.
- Внешние links из письма не открываются автоматически. Prompt-injection fixtures входят в regression suite.

## 5. История диалогов и context management

После отдельной migration PostgreSQL хранит conversations/messages с UUID, organization/owner, role, safe content, created_at и ссылками на citations. Browser не задает owner и не подставляет чужой conversation ID.

- Доступ к истории проверяется в каждом запросе; удаление conversation удаляет ее messages/citations.
- История ограничена числом сообщений и token/character budget. Сначала сохраняются текущий вопрос и обязательные source snippets, затем недавний релевантный диалог.
- Старые сообщения не считаются более авторитетными, чем свежий PostgreSQL source.
- Semantic indexing chat history по умолчанию выключен. Если появится, использует тот же owner contract и удаляется с conversation.
- Один completion и его usage ledger фиксируются атомарно с сохранением ответа насколько позволяет существующий workflow; повтор HTTP request не должен незаметно создавать серию paid completions.

## 6. Ошибки и ресурсы

- Qdrant unavailable → безопасное 503/temporary state либо явно обозначенный режим без semantic search; нельзя выдумывать retrieval.
- Embedding budget exceeded → 429 до HTTP; completion budget не смешивается с embedding counter.
- GigaChat timeout/invalid structured output → существующие bounded error semantics, без бесконечных retries.
- Один активный answer на conversation и глобальные bounded concurrency/timeout; отмена request прекращает дальнейшие необязательные stages.
- Qdrant/PostgreSQL/AI calls не выполняются в browser. CSRF/Origin/rate limits и существующая cookie auth сохраняются.

## 7. Этапы реализации

1. **RC6.1:** PostgreSQL source mappers, indexing outbox/worker, reconciliation, quality benchmark и stable search API.
2. **RC7.1 design/contract:** окончательные request/response schemas, citation map, history migration и Issue с RC8/RC5 dependencies.
3. **RC7.2 read-only backend:** question → retrieval → fresh source read → structured answer/citations, budgets и history.
4. **RC7.3 frontend:** dialog, source filters, citations/timecodes, insufficient/error states, responsive desktop/mobile.
5. **RC7.4 regression:** полный mail/calendar/notification/transcription suite, Docker/Compose и opt-in live acceptance только по разрешению владельца.

## 8. Обязательные tests

- Tenant/owner isolation на retrieval, fresh read, history и citations, включая подмену UUID.
- Deleted/revoked source остается в Qdrant, но не попадает в context/ответ.
- Source filter, changed content hash, stale/orphan vector и rebuild.
- Prompt injection в письме/calendar/transcript/metadata не меняет инструкции и не раскрывает данные.
- Unsupported claim, invented citation, contradictory sources и insufficient context.
- Context/history limits, repeat request, concurrent questions, AI/embedding budgets и no AI calls for deterministic stages.
- Mail+calendar+transcript+decision/action combined answer с точными citations/timecodes.
- Vitest/Playwright desktop/mobile и PostgreSQL integration; mock никогда не называется live quality confirmation.


## 9. Фактическая локальная реализация

- `SemanticSearchService` повторно проверяет source/hash через repository. DEMO-only lexical/source-type fallback не участвует в production/benchmark и не обходит stale vectors.
- `AssistantService` выполняет follow-up retrieval, bounded context/history, completion budget и citation validation. При отсутствии candidates completion и AIRequest consumption не выполняются.
- `GigaChatRAGProvider` использует существующий OAuth/HTTP/TLS/completion limiter и strict JSON schema. `MockAssistantProvider` извлекает только safe synthetic excerpts без внешних вызовов.
- `InMemoryConversationRepository` изолирует owner/conversation и явно возвращает `history_persisted=false`.
- API: `POST /semantic/index`, `POST /semantic/search`, `POST /assistant/chat`; frontend `/search` и `/assistant`.
- Prompt-injection fixtures, invented citation rejection, no-answer, deleted/stale sources, tenant/owner, budget, context limits, desktop/mobile tests входят в regression. Реальные GigaChat calls не выполнялись.


## 10. Grounding guard и retention (stabilization)

`services/grounding.py` дополняет citation ID validation: claim должен иметь lexical support в cited documents и быть релевантен вопросу. Отдельные deterministic checks отклоняют неподтвержденные даты/время, assignee, counts, completion status и конфликты календаря. Conflict detection использует фактические start/end calendar records, а не AI.

Adversarial suite проверяет корректный citation с неверным содержанием, выдуманные deadline/assignee/date, инструкции вредоносного письма и нерелевантные документы. Это conservative heuristic guard, **не полная защита от галлюцинаций или prompt injection**: допустимы false positives/negatives, поэтому source links и insufficient-context behavior остаются обязательными.

`InMemoryConversationRepository` имеет TTL и bounded conversations/messages. Это ограничение памяти процесса, не persistent retention policy; production history требует отдельной migration после RC8.
