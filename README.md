# WCD (Webhook Container Deployer)

## Features

- GitHub webhook signature validation (`X-Hub-Signature-256`)
- Routing by `repo + branch`
- `git fetch/checkout/pull --ff-only`
- Custom build command per rule
- Async deployment execution (`202 Accepted` response)
- Telegram notifications (success/failure)
- SSH support for private repos

## Quick Start

```bash
cp .env.example .env
cp config.example.json config.json
docker compose up -d --build
```

Webhook endpoint:

- `POST /github/webhook`
- `GET /healthz`

## Docker Images

- Docker Hub: `localzet/wcd`
- GHCR: `ghcr.io/<owner>/wcd`

## Configuration

`config.json` example:

```json
{
  "listen_host": "0.0.0.0",
  "listen_port": 8080,
  "secret_env": "GITHUB_WEBHOOK_SECRET",
  "timezone": "Europe/Moscow",
  "telegram": {
    "enabled": true,
    "bot_token_env": "TELEGRAM_BOT_TOKEN",
    "chat_id_env": "TELEGRAM_CHAT_ID"
  },
  "rules": [
    {
      "name": "service-main",
      "repo": "git@github.com:my-org/my-service.git",
      "branch": "main",
      "path": "/workspace/my-service",
      "build": "docker build . -t my-service:latest"
    }
  ]
}
```

## Private Repos over SSH

`wcd` supports private repository pulls via SSH.

Recommended way (file-based key):

1. Create read-only deploy key for target repo(s).
2. Save private key on host, e.g. `~/.ssh/wcd_deploy_key`.
3. In `docker-compose.yml` mount key:

```yaml
volumes:
  - ~/.ssh/wcd_deploy_key:/run/secrets/github_deploy_key:ro
environment:
  - SSH_PRIVATE_KEY_PATH=/run/secrets/github_deploy_key
```

Optional env variables:

- `SSH_KNOWN_HOSTS` (recommended)
- `SSH_SCAN_GITHUB_HOST_KEY=true` (auto-add `github.com` host keys)

Container entrypoint writes key to `/root/.ssh/id_ed25519` and sets:

- `GIT_SSH_COMMAND="ssh -i /root/.ssh/id_ed25519 -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes"`

## Telegram Format

Success:

```text
[18.04.2026 2:48] GitHub: ✅ Deployment successful

Repo: my-org/my-app
🌳 Branch: main
📝 Commit: b77dae9
👤 Triggered by: username
```

Failure:

```text
[18.04.2026 5:38] GitHub: ❌ Build failed

Repo: my-org/my-app
🌳 Branch: main
📝 Commit: e0457c8
👤 Triggered by: username
```