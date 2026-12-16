# Self-hosted GitLab Project Runner — Ubuntu 24.04

Цель: отдельная одноразово доверенная VM только для этого GitLab project, без доступа к production VPS, личным файлам, SSH keys или production secrets. Не устанавливать Runner на рабочий ноутбук или production VPS.

## 1. Требования и границы

- Отдельная Ubuntu 24.04 linux/amd64 VM, минимум 2 vCPU/4 GiB RAM и 30 GiB disk.
- Только outbound HTTPS к `gitlab.com`, Docker registry и Node.js downloads.
- Docker executor запускает jobs как isolated containers. `privileged=false`, `oom_kill_disable=false`, CPU/RAM/PIDs limits и `concurrent=2`.
- Docker socket нужен **только Runner container** для создания sibling job containers. Он не монтируется в jobs и не добавляется в `runners.docker.volumes`.
- Docker daemon не публикует TCP 2375/2376. VM не содержит production env, SSH private keys, backups или личные каталоги.
- Project Runner регистрируется только для `ai-executive-copilot-team/ai-executive-copilot`, `locked=true`.
- Не включать group/shared registration и не запускать pipelines внешних forks в parent project. Не изменять `protected` branch/membership settings для обхода проверок.
- Registration token вводится владельцем только в интерактивный терминал VM, не в чат/Git/issues/command history.

## 2. Совместимость текущих jobs

| Job | Executor image/services | Особые требования |
|---|---|---|
| backend lint/unit | `python:3.13-slim` | Python pip cache; no Docker CLI |
| backend PostgreSQL/Qdrant | `python:3.13-slim` + `postgres:17-alpine` + `qdrant/qdrant:v1.20.2` services | Docker executor service network/aliases `postgres` и `qdrant`; запускаются **все** `backend/tests/integration`, включая RC4/RC5/RC6/RC8 |
| frontend lint/type/unit/build | `node:22-alpine` | npm cache; no Docker CLI |
| frontend E2E | `python:3.13-slim` + PostgreSQL service | Node 22.16 download, Playwright Chromium system dependencies, shm 256 MiB |
| secret detection | `registry.gitlab.com/security-products/secrets:7` | Сохранен без отключения; artifact upload |

Backend jobs устанавливают FFmpeg/FFprobe для фактического выполнения RC8 media tests. Текущий `python:3.13-slim` проверен как Debian 13 trixie; CI pin — `ffmpeg=7:7.1.6-0+deb13u1`. При смене base image/package candidate pin пересматривается осознанно после smoke, а skipped media tests не называются PASS.

Docker socket, privileged mode и Docker-in-Docker service не нужны самим jobs. Не добавлять `docker:dind`, host `/var/run/docker.sock`, host home, `/etc`, production paths или SSH keys в job volumes.

## 3. Подготовка VM

Выполняет владелец на новой VM:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /tmp/docker.asc
sudo install -m 0644 /tmp/docker.asc /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin
sudo systemctl enable --now docker
docker version
```

Не добавлять пользователя в `docker` group без понимания root-equivalent доступа. Не отключать firewall/SSH. Не включать Docker TCP API.

## 4. Запуск Runner container

```bash
sudo install -m 700 -d /opt/copilot-gitlab-runner/config
sudo docker run -d \
  --name copilot-gitlab-runner \
  --restart unless-stopped \
  -v /opt/copilot-gitlab-runner/config:/etc/gitlab-runner \
  -v /var/run/docker.sock:/var/run/docker.sock \
  gitlab/gitlab-runner:alpine
```

Socket mount здесь нужен **Runner**, а не CI jobs. Не переносить его в `config.toml` job volumes.

Скопировать `infra/gitlab-runner/config.toml.example` на VM как reference, не публикуя registration token:

```bash
sudo cp config.toml.example /opt/copilot-gitlab-runner/config/config.toml.example
sudo chmod 600 /opt/copilot-gitlab-runner/config/config.toml.example
```

## 5. Project registration

В GitLab владелец открывает **Project → Settings → CI/CD → Runners** и создает Project Runner только для этого проекта. Token не отправлять агенту.

На VM запустить интерактивную регистрацию:

```bash
sudo docker exec -it copilot-gitlab-runner gitlab-runner register
```

Ввести URL `https://gitlab.com`, token из GitLab UI, имя `copilot-ubuntu24-project-only`, executor `docker`, default image `python:3.13-slim`. Tags можно оставить пустыми; `run_untagged=true` уже предусмотрен в reference config.

После registration файл `/opt/copilot-gitlab-runner/config/config.toml` содержит token. Сохранить его только на VM:

```bash
sudo chmod 600 /opt/copilot-gitlab-runner/config/config.toml
```

Сверить `config.toml` с `config.toml.example` и перенести security/resource limits в существующий runner block **без замены token**: `privileged=false`, `concurrent=2`, `locked=true`, CPU/RAM/PIDs/shm, volumes только `/cache`, allowlists images/services. Не добавлять host paths.

```bash
sudo docker restart copilot-gitlab-runner
sudo docker exec copilot-gitlab-runner gitlab-runner verify
sudo docker exec copilot-gitlab-runner gitlab-runner list
```

Если allowlist secret analyzer изменится в upstream template, обновить его осознанно после проверки официального image, не отключая secret detection.

## 6. Диагностика

```bash
sudo docker ps
sudo docker logs --tail=100 copilot-gitlab-runner
sudo docker exec copilot-gitlab-runner gitlab-runner verify
free -h
df -h /
sudo ss -lnt
```

Проверить:

- Runner online только в нужном project;
- `privileged=false` в effective config;
- no host Docker socket/host paths в job volumes;
- Docker TCP 2375/2376 не слушает;
- CI jobs получают только synthetic PostgreSQL/frontend credentials;
- forks не запускаются на project runner;
- queued jobs постепенно завершаются, RAM/disk остаются в безопасных пределах.

Для остановки приема jobs использовать GitLab Runner pause или `sudo docker stop copilot-gitlab-runner`. Не удалять config с registration token и не публиковать logs без очистки.

## 7. CI optimization без потери проверок

`.gitlab-ci.yml` использует:

- `interruptible: true` и `workflow:auto_cancel:on_new_commit=interruptible` для отмены устаревших pipelines;
- существующий запрет дублирующего branch pipeline при открытом MR;
- pip/npm/Playwright cache по committed lockfiles, без кэширования secrets или `node_modules`;
- `rules:changes` для MR/feature branches по backend/frontend областям;
- **полный suite без path filtering** для `main` и release tags;
- PostgreSQL integration, desktop/mobile E2E и secret detection остаются обязательными для соответствующих изменений.

`ci.skip` не использовать. MR нельзя объединять, если обязательный pipeline не success. После registration выполнить полный pipeline на MR и проверить все jobs, включая PostgreSQL service и Playwright.
