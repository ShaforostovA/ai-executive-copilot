# RC3 offline release preparation

Статус: **кандидат `0.1.0-rc3`, release tag и deployment не выполнены**. Финальные архивы создаются из clean merged `main`; точный commit записывается в `release-manifest.json` и внешний `copilot-release-0.1.0-rc3.manifest.json`.

## 1. Изменения RC2 → RC3

- Yandex Mail connect, independent read-only IMAP verify, reconnect/replace/revoke и encrypted credentials lifecycle.
- Надежная ручная sync: contiguous UID cursor, idempotency, partial retry, tenant/owner isolation, per-owner advisory locks и AI budget.
- React integration UI, Dashboard priority groups, source/importance filters, search, AI summary/reason/action и internal source view.
- Bounded automatic Yandex sync с interval/backoff/concurrency и multi-instance locking; production Compose оставляет ее выключенной.
- Безопасные typed IMAP/provider errors, Unicode GigaChat smoke output и regression tests.
- Независимый opt-in persistent live acceptance completion limit с cross-process lock и fail-closed counter. Он отключен и запрещен в production.
- GigaChat-specific Linux CA bundle с certifi и публичными CA НУЦ Минцифры; TLS validation остается включенной.
- Offline build/manifest/checksums и обновленные acceptance/deployment runbooks.

Полный code diff: `git diff --stat v0.1.0-rc2..<RC3_COMMIT>`.

## 2. Переменные окружения

Новые обязательные production secrets отсутствуют. Существующий `/etc/copilot-staging/.env.production` сохраняется; для RC3 меняется только `APP_VERSION=0.1.0-rc3`.

| Переменная | Безопасное значение по умолчанию | Production action |
|---|---|---|
| `COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT` | `None`/не задано | Не задавать; production Settings отклоняет этот режим |
| `COPILOT_LIVE_ACCEPTANCE_COMPLETION_COUNTER_PATH` | `~/.copilot-live-acceptance/completion-counter.json` | Не задавать; counter не используется без limit |
| `COPILOT_GIGACHAT_CA_BUNDLE` | Host: `None`/system certifi. Backend image: `/etc/ssl/certs/copilot-gigachat-ca.pem` | Оставить image default; не монтировать Windows CA bundle |
| `COPILOT_YANDEX_AUTO_SYNC_ENABLED` | `false` в `infra/compose.prod.yml` | Не добавлять override со значением `true` |
| `APP_VERSION` | Release profile использует `0.1.0-rc3` | Обновить с `0.1.0-rc2` только при approved rollout |

`GIGACHAT_ENABLED=false`, production Fernet key, PostgreSQL credentials и существующие integration secrets не меняются.

## 3. Linux TLS trust для GigaChat

Официальный источник: [Sber Developer — сертификаты НУЦ Минцифры](https://developers.sber.ru/docs/ru/gigachat/certificates). Public root/sub CA загружены с `gu-st.ru` через обычный HTTPS без `-k` и проверены по subject, validity, signature chain и SHA-256 fingerprints. Подробности: `backend/certs/README.md`.

Backend Dockerfile создает `/etc/ssl/certs/copilot-gigachat-ca.pem` из актуального certifi bundle и двух публичных CA. `GigaChatProvider` передает этот файл в `httpx.AsyncClient(verify=...)`; verification не отключается, OS-wide trust store не изменяется.

Проверка внутри Linux image без внешних запросов:

```bash
docker run --rm --entrypoint python copilot-api:0.1.0-rc3 -c \
  "import ssl; from copilot_api.core.config import Settings; p=Settings().gigachat_ca_bundle; c=ssl.create_default_context(cafile=str(p)); names=str(c.get_ca_certs()); assert 'Russian Trusted Root CA' in names and 'Russian Trusted Sub CA' in names; print('TLS_TRUST_PASS', p)"
```

Это подтверждает trust store и конфигурацию, но не заменяет реальный Linux OAuth handshake. Он не выполнялся из-за запрета новых GigaChat calls. Russian Trusted Sub CA действует до 2027-03-06; нужно проверить обновление официального CA до этой даты, не отключая validation.

## 4. Совместимость images, БД и RAM

- `backend/alembic` не отличается от `v0.1.0-rc2`: новых migrations RC3 нет, rollback на RC2 не требует downgrade.
- `postgres:17-alpine` и `caddy:2-alpine` сохраняют существующие tags. Они не пересобираются; при отсутствии локально только скачиваются для offline archive.
- Backend и frontend собираются как `linux/amd64` с уникальным tag `0.1.0-rc3`.
- `infra/compose.vps-4gb.yml` сохраняет 768/768/384/192/192 MiB для postgres/api/migrate/frontend/caddy — всего 2.25 GiB.
- `infra/compose.prod.yml` явно задает `COPILOT_YANDEX_AUTO_SYNC_ENABLED: "false"`.
- Production project name, named volumes и `/etc/copilot-staging/compose.caddy-network.yml` не меняются.

## 5. Воспроизводимая сборка

После merge release preparation ветки:

```bash
git switch main
git pull --ff-only origin main
test -z "$(git status --porcelain)"
PYTHON=backend/.venv/Scripts/python.exe bash infra/scripts/build_offline_release.sh 0.1.0-rc3
```

На Linux можно опустить `PYTHON=...` при наличии `python3`. Script проверяет clean worktree, architecture, сохраняет 4 images, формирует manifest, release archive и checksums. Docker Hub нужен только если базовый/third-party image отсутствует локально; VPS обращений к Docker Hub не выполняет.

Файлы в `.release-smoke`:

- `copilot-images-0.1.0-rc3.tar` и `.tar.sha256`;
- `copilot-release-0.1.0-rc3.tar.gz` и `.tar.gz.sha256`;
- `copilot-release-0.1.0-rc3.manifest.json` и `.json.sha256`.

Release archive содержит `git archive HEAD` и `release-manifest.json`. `.env*`, `.git`, virtualenv, node_modules, test output и live counter исключаются и проверяются script. Manifest содержит exact commit, image IDs, platform, image archive SHA-256, migration compatibility и `production_auto_sync_enabled=false`.

Проверки:

```bash
cd .release-smoke
sha256sum -c copilot-images-0.1.0-rc3.tar.sha256
sha256sum -c copilot-release-0.1.0-rc3.tar.gz.sha256
sha256sum -c copilot-release-0.1.0-rc3.manifest.json.sha256
tar -xOf copilot-release-0.1.0-rc3.tar.gz ./release-manifest.json
docker image inspect --format '{{.RepoTags}} {{.Os}}/{{.Architecture}} {{.Id}}' \
  copilot-api:0.1.0-rc3 copilot-frontend:0.1.0-rc3 postgres:17-alpine caddy:2-alpine
```

Размеры и фактические SHA-256 фиксируются в итоговом отчете владельца, а не hardcode в runbook.

Дополнительный production-style smoke использует `infra/scripts/release_smoke.sh` и только synthetic credentials. На Windows передать проектный interpreter явно: `PYTHON=backend/.venv/Scripts/python.exe`; на Linux используется `python3`. Script проверяет migrations, backup/restore+Fernet, local HTTPS, CSRF/CORS, cookie flags, login rate limit и memory limits без GigaChat/IMAP calls.

## 6. Границы готовности

- Live functional MVP подтвержден 09.12.2026, исторический process FAIL сохранен.
- Новый persistent limit и Linux CA bundle проверены только локально/mock/Docker, без новых live API calls.
- Production VPS, real Linux OAuth и production automatic sync не проверялись.
- Release tag, SCP, VPS commands и включение scheduler требуют отдельного разрешения владельца.
