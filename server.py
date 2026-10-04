#!/usr/bin/env python3
import hmac
import hashlib
import json
import os
import shlex
import subprocess
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

CONFIG_PATH = os.environ.get("DEPLOYER_CONFIG", "/app/config.json")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(message: str) -> None:
    print(f"[{now()}] {message}", flush=True)


def normalize_repo(value: str) -> str:
    v = value.strip().lower()
    if v.endswith(".git"):
        v = v[:-4]
    return v.rstrip("/")


def run_command(args: list[str], cwd: str) -> None:
    log(f"run cwd={cwd}: {' '.join(shlex.quote(x) for x in args)}")
    env = dict(os.environ)
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env=env)
    if result.stdout:
        log(result.stdout.rstrip())
    if result.stderr:
        log(result.stderr.rstrip())
    if result.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(args)} (exit={result.returncode})")


class Rule:
    def __init__(self, raw: dict[str, Any]):
        self.repo = normalize_repo(raw["repo"])
        self.branch = raw["branch"]
        self.path = str(Path(raw["path"]).resolve())
        self.build = raw["build"]
        self.name = raw.get("name", f"{self.repo}@{self.branch}")
        self.lock = threading.Lock()


class TelegramNotifier:
    def __init__(self, enabled: bool, token_env: str, chat_id_env: str, tz_name: str):
        self.enabled = enabled
        self.token_env = token_env
        self.chat_id_env = chat_id_env
        self.tz_name = tz_name

    def _format_timestamp(self) -> str:
        try:
            local_dt = datetime.now(ZoneInfo(self.tz_name))
        except Exception:  # noqa: BLE001
            local_dt = datetime.now()
        return f"{local_dt.strftime('%d.%m.%Y')} {local_dt.hour}:{local_dt.strftime('%M')}"

    def _send(self, text: str) -> None:
        if not self.enabled:
            return

        token = os.environ.get(self.token_env, "")
        chat_id = os.environ.get(self.chat_id_env, "")
        if not token or not chat_id:
            log("telegram skipped: missing token/chat_id")
            return

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            _ = resp.read()

    def notify_success(self, repo_full: str, branch: str, commit: str, actor: str) -> None:
        text = (
            f"[{self._format_timestamp()}] GitHub: ✅ Deployment successful\n\n"
            f"Repo: {repo_full}\n"
            f"🌳 Branch: {branch}\n"
            f"📝 Commit: {commit[:7]}\n"
            f"👤 Triggered by: {actor}"
        )
        try:
            self._send(text)
        except Exception as exc:  # noqa: BLE001
            log(f"telegram send failed: {exc}")

    def notify_failure(self, repo_full: str, branch: str, commit: str, actor: str) -> None:
        text = (
            f"[{self._format_timestamp()}] GitHub: ❌ Build failed\n\n"
            f"Repo: {repo_full}\n"
            f"🌳 Branch: {branch}\n"
            f"📝 Commit: {commit[:7]}\n"
            f"👤 Triggered by: {actor}"
        )
        try:
            self._send(text)
        except Exception as exc:  # noqa: BLE001
            log(f"telegram send failed: {exc}")


class DeployService:
    def __init__(self, config_path: str):
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        self.host = config.get("listen_host", "0.0.0.0")
        self.port = int(config.get("listen_port", 8080))
        self.secret_env = config.get("secret_env", "GITHUB_WEBHOOK_SECRET")
        self.rules = [Rule(r) for r in config["rules"]]
        self.notifier = TelegramNotifier(
            enabled=bool(config.get("telegram", {}).get("enabled", False)),
            token_env=config.get("telegram", {}).get("bot_token_env", "TELEGRAM_BOT_TOKEN"),
            chat_id_env=config.get("telegram", {}).get("chat_id_env", "TELEGRAM_CHAT_ID"),
            tz_name=config.get("timezone", "UTC"),
        )

    def secret(self) -> str:
        value = os.environ.get(self.secret_env, "")
        if not value:
            raise RuntimeError(f"missing webhook secret in env: {self.secret_env}")
        return value

    def verify_signature(self, payload: bytes, signature: str) -> bool:
        if not signature.startswith("sha256="):
            return False
        digest = hmac.new(self.secret().encode("utf-8"), payload, hashlib.sha256).hexdigest()
        expected = f"sha256={digest}"
        return hmac.compare_digest(expected, signature)

    def find_rule(self, repo_candidates: list[str], branch: str) -> Rule | None:
        for rule in self.rules:
            if rule.branch != branch:
                continue
            for candidate in repo_candidates:
                if rule.repo == normalize_repo(candidate):
                    return rule
        return None

    def deploy(self, rule: Rule, branch: str) -> None:
        if not Path(rule.path, ".git").exists():
            raise RuntimeError(f"path is not git repo: {rule.path}")

        run_command(["git", "-C", rule.path, "fetch", "origin", branch], cwd=rule.path)
        run_command(["git", "-C", rule.path, "checkout", branch], cwd=rule.path)
        run_command(["git", "-C", rule.path, "pull", "--ff-only", "origin", branch], cwd=rule.path)
        run_command(["bash", "-lc", rule.build], cwd=rule.path)

    def deploy_async(self, rule: Rule, branch: str, repo_full: str, commit: str, actor: str) -> None:
        def _run() -> None:
            if not rule.lock.acquire(blocking=False):
                log(f"skip deployment for {rule.name}: another deployment is running")
                return
            try:
                log(f"start deployment {rule.name}")
                self.deploy(rule, branch)
                log(f"deployment success {rule.name}")
                self.notifier.notify_success(repo_full=repo_full, branch=branch, commit=commit, actor=actor)
            except Exception as exc:  # noqa: BLE001
                log(f"deployment failed {rule.name}: {exc}")
                self.notifier.notify_failure(repo_full=repo_full, branch=branch, commit=commit, actor=actor)
            finally:
                rule.lock.release()

        threading.Thread(target=_run, daemon=True).start()


SERVICE = DeployService(CONFIG_PATH)


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self._send_json(200, {"ok": True})
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/github/webhook":
            self._send_json(404, {"ok": False, "error": "not found"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        payload = self.rfile.read(length)
        signature = self.headers.get("X-Hub-Signature-256", "")
        event = self.headers.get("X-GitHub-Event", "")

        try:
            verified = SERVICE.verify_signature(payload, signature)
        except RuntimeError as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})
            return

        if not verified:
            self._send_json(401, {"ok": False, "error": "invalid signature"})
            return

        if event == "ping":
            self._send_json(200, {"ok": True, "event": "ping"})
            return

        if event != "push":
            self._send_json(200, {"ok": True, "ignored_event": event})
            return

        try:
            data = json.loads(payload.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"ok": False, "error": "invalid json"})
            return

        branch = str(data.get("ref", "")).replace("refs/heads/", "", 1)
        repo = data.get("repository", {})
        repo_full = repo.get("full_name", "unknown/unknown")
        commit = data.get("after", "") or "unknown"
        actor = data.get("pusher", {}).get("name", "unknown")

        repo_candidates = [
            repo.get("clone_url", ""),
            repo.get("ssh_url", ""),
            repo.get("html_url", ""),
            repo.get("full_name", ""),
        ]

        rule = SERVICE.find_rule(repo_candidates, branch)
        if not rule:
            self._send_json(
                200,
                {
                    "ok": True,
                    "ignored": True,
                    "reason": "no rule",
                    "branch": branch,
                    "repo": repo_full,
                },
            )
            return

        SERVICE.deploy_async(rule, branch, repo_full=repo_full, commit=commit, actor=actor)
        self._send_json(
            202,
            {
                "ok": True,
                "accepted": True,
                "rule": rule.name,
                "branch": branch,
                "repo": repo_full,
                "commit": commit,
                "actor": actor,
            },
        )

    def log_message(self, fmt: str, *args: Any) -> None:
        log(f"http {self.address_string()} {fmt % args}")


if __name__ == "__main__":
    log(f"starting deployer on {SERVICE.host}:{SERVICE.port}")
    server = ThreadingHTTPServer((SERVICE.host, SERVICE.port), Handler)
    server.serve_forever()
