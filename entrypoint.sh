#!/usr/bin/env sh
set -eu

mkdir -p /root/.ssh
chmod 700 /root/.ssh

if [ -n "${SSH_PRIVATE_KEY_PATH:-}" ] && [ -f "${SSH_PRIVATE_KEY_PATH}" ]; then
  cp "${SSH_PRIVATE_KEY_PATH}" /root/.ssh/id_ed25519
  chmod 600 /root/.ssh/id_ed25519
elif [ -n "${SSH_PRIVATE_KEY:-}" ]; then
  printf '%s\n' "$SSH_PRIVATE_KEY" > /root/.ssh/id_ed25519
  chmod 600 /root/.ssh/id_ed25519
fi

if [ -n "${SSH_KNOWN_HOSTS:-}" ]; then
  printf '%s\n' "$SSH_KNOWN_HOSTS" > /root/.ssh/known_hosts
  chmod 644 /root/.ssh/known_hosts
fi

if [ "${SSH_SCAN_GITHUB_HOST_KEY:-true}" = "true" ]; then
  if command -v ssh-keyscan >/dev/null 2>&1; then
    ssh-keyscan -t rsa,ecdsa,ed25519 github.com 2>/dev/null >> /root/.ssh/known_hosts || true
    chmod 644 /root/.ssh/known_hosts
  fi
fi

if [ -f /root/.ssh/id_ed25519 ]; then
  export GIT_SSH_COMMAND="ssh -i /root/.ssh/id_ed25519 -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes"
fi

exec python /app/server.py
