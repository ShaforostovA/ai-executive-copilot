# RC2 → RC3 VPS upgrade plan — mariandr.ru

Это **план для будущего approved rollout**, не отчет о выполненных действиях. На подготовительном этапе SSH/SCP/VPS commands не выполнялись. Не создавать release tag и не начинать rollout без отдельного разрешения владельца.

Целевое развертывание: Ubuntu 24.04 linux/amd64, 2 vCPU/3.8 GiB RAM, `/opt/copilot-staging/app`, `/etc/copilot-staging/.env.production`, Compose project name без изменений.

Обязательные Compose files:

```bash
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
```

Последний override с `GODEBUG=http2client=0` для Caddy обязателен во всех командах. Никогда не использовать `docker compose down -v`.

## 1. Владелец передает artifacts

После локальной сборки и проверки checksums:

```powershell
scp .release-smoke\copilot-images-0.1.0-rc3.tar <USER>@mariandr.ru:/tmp/
scp .release-smoke\copilot-images-0.1.0-rc3.tar.sha256 <USER>@mariandr.ru:/tmp/
scp .release-smoke\copilot-release-0.1.0-rc3.tar.gz <USER>@mariandr.ru:/tmp/
scp .release-smoke\copilot-release-0.1.0-rc3.tar.gz.sha256 <USER>@mariandr.ru:/tmp/
scp .release-smoke\copilot-release-0.1.0-rc3.manifest.json <USER>@mariandr.ru:/tmp/
scp .release-smoke\copilot-release-0.1.0-rc3.manifest.json.sha256 <USER>@mariandr.ru:/tmp/
scp infra\scripts\offline_load.sh <USER>@mariandr.ru:/tmp/
```

Secrets в archives отсутствуют. Production env и приватные keys не переносить в release archive или чат.

## 2. Read-only preflight на VPS

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
uname -m
docker version
docker compose version
docker compose --env-file /etc/copilot-staging/.env.production config --quiet
docker compose --env-file /etc/copilot-staging/.env.production ps
docker image inspect --format '{{.RepoTags}} {{.Os}}/{{.Architecture}} {{.Id}}' \
  copilot-api:0.1.0-rc2 copilot-frontend:0.1.0-rc2 postgres:17-alpine caddy:2-alpine
free -h
df -h /opt /var/lib/docker /var/backups
stat -c '%a %n' /etc/copilot-staging/.env.production /etc/copilot-staging/compose.caddy-network.yml
test -f /etc/copilot-staging/compose.caddy-network.yml
curl --fail https://mariandr.ru/healthz
curl --fail https://mariandr.ru/readyz
```

Не печатать `.env.production` или полный rendered Compose config с secrets. Загрузить env без вывода и подтвердить версию/наличие ключей:

```bash
set -a
source /etc/copilot-staging/.env.production
set +a
test "$APP_VERSION" = 0.1.0-rc2
test -n "$CREDENTIAL_ENCRYPTION_KEY"
test -n "$POSTGRES_PASSWORD"
printf 'Environment and RC2 version present; secrets not displayed.\n'
```

Сохранить RC2 image IDs в защищенный rollout record. Fernet key и production credentials остаются в исходном env и отдельном secret manager; не создавать новые ключи. Проверить, что RAM/disk достаточно для одновременного хранения RC2/RC3 и backup. При нехватке остановиться, не удаляя volumes/RC2 преждевременно.

## 3. Backup PostgreSQL и его проверка

```bash
cd /opt/copilot-staging/app
install -m 700 -d /var/backups/copilot-staging
ENV_FILE=/etc/copilot-staging/.env.production \
  infra/scripts/backup_postgres.sh /var/backups/copilot-staging
```

Для созданного `<BACKUP_DUMP>`:

```bash
sha256sum -c <BACKUP_DUMP>.sha256
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  pg_restore --list < <BACKUP_DUMP> >/dev/null
```

Выполнить test restore в отдельную временную БД на том же PostgreSQL, не затрагивая production DB:

```bash
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  psql -U "$POSTGRES_USER" -d postgres -c 'CREATE DATABASE copilot_rc3_restore_check'
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d copilot_rc3_restore_check --clean --if-exists < <BACKUP_DUMP>
```

Сравнить только counts основных таблиц между source и restored DB, без чтения содержимого/ciphertext. Успешный `pg_restore` обязателен; mismatch — стоп. После проверки удалить только временную restore-check DB:

```bash
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  psql -U "$POSTGRES_USER" -d postgres -c 'DROP DATABASE copilot_rc3_restore_check'
```

Получить off-VPS copy **до upgrade** и проверить checksum на локальном защищенном носителе:

```powershell
scp <USER>@mariandr.ru:<BACKUP_DUMP> <SECURE_LOCAL_BACKUP_DIRECTORY>/
scp <USER>@mariandr.ru:<BACKUP_DUMP>.sha256 <SECURE_LOCAL_BACKUP_DIRECTORY>/
```

Off-VPS copy и Fernet key в secret manager являются обязательными условиями продолжения.

## 4. Сохранить Caddy и RC2 rollback данные

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
backup_dir=/var/backups/copilot-staging/rc2-runtime
install -m 700 -d "$backup_dir"
docker compose --env-file /etc/copilot-staging/.env.production exec -T caddy \
  tar -C /data -cf - . > "$backup_dir/caddy-data.tar"
docker compose --env-file /etc/copilot-staging/.env.production exec -T caddy \
  tar -C /config -cf - . > "$backup_dir/caddy-config.tar"
sha256sum "$backup_dir"/*.tar > "$backup_dir/caddy-archives.sha256"
docker image inspect copilot-api:0.1.0-rc2 copilot-frontend:0.1.0-rc2 > "$backup_dir/rc2-images.json"
cp --preserve=mode,ownership /etc/copilot-staging/.env.production \
  /etc/copilot-staging/.env.production.rc2.backup
chmod 600 /etc/copilot-staging/.env.production.rc2.backup
```

Named volumes `pg_data`, `pg_backups`, `caddy_data`, `caddy_config` не удалять и не переименовывать. Compose project name не менять.

## 5. Offline import RC3

```bash
cd /tmp
sha256sum -c copilot-images-0.1.0-rc3.tar.sha256
sha256sum -c copilot-release-0.1.0-rc3.tar.gz.sha256
sha256sum -c copilot-release-0.1.0-rc3.manifest.json.sha256
bash /tmp/offline_load.sh 0.1.0-rc3
```

Проверить manifest commit и 4 linux/amd64 images:

```bash
tar -xOf /tmp/copilot-release-0.1.0-rc3.tar.gz ./release-manifest.json
docker image inspect --format '{{.RepoTags}} {{.Os}}/{{.Architecture}} {{.Id}}' \
  copilot-api:0.1.0-rc3 copilot-frontend:0.1.0-rc3 postgres:17-alpine caddy:2-alpine
```

Commit должен совпадать с approved release candidate. `offline_load.sh` не изменяет `/etc/copilot-staging`, Compose project или volumes.

## 6. Минимальный downtime update

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
set -a
source /etc/copilot-staging/.env.production
set +a
sed -i 's/^APP_VERSION=.*/APP_VERSION=0.1.0-rc3/' /etc/copilot-staging/.env.production
set -a
source /etc/copilot-staging/.env.production
set +a
test "$APP_VERSION" = 0.1.0-rc3
docker compose --env-file /etc/copilot-staging/.env.production config --quiet
docker compose --env-file /etc/copilot-staging/.env.production up -d --pull never --no-build postgres
docker compose --env-file /etc/copilot-staging/.env.production up -d --pull never --no-build migrate
docker compose --env-file /etc/copilot-staging/.env.production ps -a migrate
docker compose --env-file /etc/copilot-staging/.env.production logs --tail=50 migrate
```

Migrate должен завершиться exit code 0. RC2→RC3 не имеет новых migrations; не выполнять downgrade. Только после успешного migrate:

```bash
docker compose --env-file /etc/copilot-staging/.env.production up -d --pull never --no-build api frontend caddy
```

Не пересоздавать PostgreSQL без необходимости. Не использовать `down`, `down -v`, `rm` volumes или Docker Hub. Caddy network override остается в `COMPOSE_FILE`; certificates хранятся в существующем `caddy_data`.

## 7. Post-upgrade acceptance без новых paid/live calls

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
docker compose --env-file /etc/copilot-staging/.env.production ps
curl --fail https://mariandr.ru/healthz
curl --fail https://mariandr.ru/readyz
curl --fail --silent --show-error --head https://mariandr.ru/
docker compose --env-file /etc/copilot-staging/.env.production logs --tail=100 api
docker compose --env-file /etc/copilot-staging/.env.production logs --tail=100 caddy
free -h
df -h /opt /var/lib/docker /var/backups
docker stats --no-stream
```

Проверить в браузере HTTPS/certificate hostname, login/logout, Dashboard, страницу интеграций, connect form, independent verify button и scheduler status «выключен». Не нажимать real verify/sync и не включать GigaChat/scheduler без отдельного live разрешения.

Memory inspect должен показать postgres/api/migrate/frontend/caddy = 768/768/384/192/192 MiB. Logs приватно проверить на отсутствие credentials, tokens, Fernet key и cookies. PostgreSQL/API не должны публиковать ports наружу.

## 8. Rollback на RC2

Alembic schema RC2 и RC3 совместима, поэтому application rollback не требует DB downgrade:

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml:/etc/copilot-staging/compose.caddy-network.yml
cp --preserve=mode,ownership /etc/copilot-staging/.env.production.rc2.backup \
  /etc/copilot-staging/.env.production
set -a
source /etc/copilot-staging/.env.production
set +a
test "$APP_VERSION" = 0.1.0-rc2
docker compose --env-file /etc/copilot-staging/.env.production config --quiet
docker compose --env-file /etc/copilot-staging/.env.production up -d --pull never --no-build api frontend caddy
curl --fail https://mariandr.ru/healthz
curl --fail https://mariandr.ru/readyz
```

RC2 images не удалять до стабилизации RC3. Данные, созданные после upgrade, сохраняются при image rollback. Destructive PostgreSQL restore допускается только как отдельное disaster-recovery решение с остановкой записи и пониманием потери более новых данных; автоматический restore/downgrade запрещен.

## 9. Завершение

После стабилизации зафиксировать date/time, deployed commit/image IDs, healthchecks и RAM/disk. Сохранить backup/off-VPS copy и RC2 rollback materials. Временные `/tmp` archives можно удалить после подтверждения checksums и наличия копии в `/opt/copilot-staging/images`; не удалять RC2 images, backups или volumes автоматически. Release tag и production scheduler остаются отдельными решениями владельца.
