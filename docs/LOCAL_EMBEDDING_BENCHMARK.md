# Локальный multilingual embedding benchmark — RC6

Дата: 14.12.2026. Статус: **реальные локальные модели на synthetic data**, не GigaChat и не production acceptance. Production backend dependencies/image не изменялись; используется отдельный `/tmp/copilot-semantic-benchmark-venv` и `backend/requirements-semantic-benchmark.txt`.

## Метод

- CPU, `threads=1`, normalized embeddings, dimension 384.
- `russian_retrieval_calibration.json` используется **только для выбора threshold** (максимум recall/MRR при нулевом no-answer FP, если достижимо).
- `russian_retrieval.json` используется ровно один раз для итоговой evaluation, а не для подбора threshold.
- Метрики: Recall@5, MRR, Precision@5, no-answer false positives, query/index latency, process peak RSS, owner/tenant isolation.
- Все тексты synthetic; реальные письма и платные API не используются.

Команда:

```bash
/tmp/copilot-semantic-benchmark-venv/Scripts/python.exe \
  backend/scripts/local_embedding_benchmark.py \
  --model intfloat/multilingual-e5-small --allow-download --threads 1
```

Для второй модели подставить `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Без `--allow-download` применяется `local_files_only`; отсутствующая модель дает `NOT_TESTED`.

## Лицензии и ресурсы

| Модель | Лицензия | Dimension | Веса | Примечание |
|---|---|---:|---:|---|
| [intfloat/multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) | MIT | 384 | 470 641 600 bytes (~449 MiB) | `query:`/`passage:` prefixes обязательны; 512 tokens max |
| [paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2) | Apache-2.0 | 384 | 470 641 600 bytes (~449 MiB) | 128 tokens max |
| [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3) | MIT | 1024 | ~13.7 GB storage | Не выбрана для первого VPS/CPU profile; **NOT TESTED** |

## Результаты

### intfloat/multilingual-e5-small — выполнено

Threshold `0.8` выбран только на calibration.

| Метрика | Calibration | Evaluation |
|---|---:|---:|
| Recall@5 | 1.000 | 1.000 |
| MRR | 1.000 | 1.000 |
| Precision@5 | 0.200 | 0.200 |
| No-answer false positives | 0.000 | 0.000 |
| Mean query latency | 22.26 ms | 22.06 ms |
| p95 query latency | 24.02 ms | 24.99 ms |
| Index/rebuild latency | 109.04 ms | 138.77 ms |
| Isolation violations | **0** | **0** |

Peak RSS: **1 246 961 664 bytes (~1.16 GiB)**.

### paraphrase-multilingual-MiniLM-L12-v2 — выполнено

Threshold `0.35` выбран только на calibration.

| Метрика | Calibration | Evaluation |
|---|---:|---:|
| Recall@5 | 1.000 | 1.000 |
| MRR | 1.000 | 1.000 |
| Precision@5 | 0.200 | 0.200 |
| No-answer false positives | 0.000 | 0.333 |
| Mean query latency | 21.39 ms | 22.61 ms |
| p95 query latency | 22.53 ms | 25.79 ms |
| Index/rebuild latency | 106.71 ms | 137.73 ms |
| Isolation violations | **0** | **0** |

Peak RSS: **1 203 249 152 bytes (~1.12 GiB)**. На evaluation один из трех no-answer queries получил нерелевантный документ, поэтому высокий Recall не отменяет необходимость abstention/grounding checks.

## Сравнение и ограничения

Маленький synthetic набор не доказывает качество на реальной деловой переписке, устойчивость threshold к другим темам или отсутствие галлюцинаций RAG. Precision@5 ограничен наличием одного relevant документа на answered query. Latency относится к конкретному ПК и не переносится на VPS. До production нужен расширенный held-out benchmark, capacity test и отдельная оценка grounded answers.
