# Russian retrieval benchmark — RC6

Дата: 14.12.2026. Статус: **pipeline correctness only, не оценка реального семантического качества**. Используется deterministic `MockEmbeddingProvider`; реальные GigaChat Embeddings и локальные model downloads не выполнялись.

## Команда

```bash
backend/.venv/Scripts/python.exe backend/scripts/semantic_retrieval_benchmark.py --k 5 --min-score 0.15
```

Набор: `backend/tests/fixtures/russian_retrieval.json` — 11 synthetic документов и 11 запросов на русском: переписка, совещания, согласования, дедлайны, поручения, производство, календарь, другие формулировки задачи, 3 запроса без ответа и документы другого owner/tenant.

Метрики:

- Recall@5 — доля answered queries, где ожидаемый источник найден в первых пяти результатах;
- MRR — средний reciprocal rank первого ожидаемого источника;
- Precision@5 — число ожидаемых результатов / (5 × answered queries);
- no-answer false positive rate — доля запросов без ответа, для которых pipeline вернул хотя бы один результат;
- latency — embedding + in-memory vector search + fresh source validation, без сети;
- isolation violations — любой результат с другим organization/owner.

## Фактический результат, threshold 0.15

| Метрика | Значение |
|---|---:|
| Recall@5 | 0.625 |
| MRR | 0.500 |
| Precision@5 | 0.125 |
| No-answer false positive rate | 1.000 |
| No-answer abstention rate | 0.000 |
| Mean search latency | 0.301 ms |
| p95 search latency | 0.325 ms |
| Rebuild latency | 0.863 ms |
| Isolation violations | **0** |

Latency относится только к in-memory synthetic pipeline и не прогнозирует Qdrant/GigaChat latency.

## Threshold comparison

| Threshold | Recall@5 | MRR | Precision@5 | No-answer FP |
|---:|---:|---:|---:|---:|
| 0.15 | 0.625 | 0.500 | 0.125 | 1.000 |
| 0.30 | 0.500 | 0.438 | 0.100 | 0.333 |
| 0.50 | 0.250 | 0.250 | 0.050 | 0.000 |
| 0.70 | 0.000 | 0.000 | 0.000 | 0.000 |

Mock embeddings хеширует tokens и не моделирует смысл. Плохой recall/paraphrase quality и ложные срабатывания ожидаемы; эти числа нельзя использовать как production threshold или доказательство качества GigaChat/local model. RAG обязан дополнительно обрабатывать insufficient context и проверять citations.

## Production quality gate

До live semantic acceptance требуется отдельный benchmark выбранной реальной модели на том же и расширенном наборе: Recall/MRR/precision по категориям, no-answer abstention, latency/resource usage и выбор threshold без ухудшения tenant isolation. Локальная модель допускается только после license review, оценки download size/RAM/CPU и offline packaging. Реальные платные API в текущей работе не вызывались.


## Локальные реальные модели

Сравнение двух реальных multilingual models на отдельных calibration/evaluation fixtures, licenses, weights, RAM и latency находится в `docs/LOCAL_EMBEDDING_BENCHMARK.md`. Это отдельная проверка и не изменяет вышеописанный mock baseline.
