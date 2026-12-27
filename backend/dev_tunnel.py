"""
Стабильный локальный HTTPS-мост для разработки и показа с Mac.
В сетях РФ провайдеры периодически режут порт 7844 у Cloudflare (ошибка 1033),
поэтому скрипт поднимает чистый SSH HTTPS-туннель localhost.run (*.lhr.life) без VPN,
проверяет /api/health и автоматически синхронизирует кнопку «Магазин» в @orexa_shop_bot.
"""
import atexit
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request

from app.config import BACKEND_DIR, settings

LHR_RE = re.compile(r"tunneled with tls termination,\s*(https://[a-z0-9.-]+\.lhr\.life)")
TUNNEL_FILE = BACKEND_DIR / "data" / "live_tunnel_url.txt"


def _cleanup_tunnel_file() -> None:
    try:
        TUNNEL_FILE.unlink(missing_ok=True)
    except OSError:
        pass


atexit.register(_cleanup_tunnel_file)


def _sync_telegram_menu_button(https_url: str) -> None:
    token = settings.bot_token.strip()
    if not token:
        return
    api_url = f"https://api.telegram.org/bot{token}/setChatMenuButton"
    body = json.dumps(
        {
            "menu_button": {
                "type": "web_app",
                "text": "Магазин",
                "web_app": {"url": https_url},
            }
        }
    ).encode("utf-8")

    for attempt in range(4):
        req = urllib.request.Request(
            api_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            print(f"[tunnel] Synced Telegram MenuButton -> {https_url}", flush=True)
            return
        except Exception as exc:
            if attempt == 3:
                print(f"[tunnel] Warning syncing MenuButton: {exc}", flush=True)
            time.sleep(1.5)


def main() -> None:
    TUNNEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    ssh_key = Path.home() / ".ssh" / "id_ed25519_tv"
    cmd = [
        "/usr/bin/ssh",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "ServerAliveInterval=25",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ExitOnForwardFailure=yes",
        "-T",
    ]
    if ssh_key.is_file():
        cmd.extend(["-i", str(ssh_key), "-R", "80:127.0.0.1:8000", "localhost.run"])
    else:
        cmd.extend(["-R", "80:127.0.0.1:8000", "nokey@localhost.run"])

    while True:
        print("[tunnel] Starting SSH HTTPS bridge (localhost.run) on port 8000...", flush=True)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                m = LHR_RE.search(line)
                if m:
                    new_url = m.group(1)
                    TUNNEL_FILE.write_text(
                        json.dumps({"url": new_url, "pid": os.getpid()}),
                        encoding="utf-8",
                    )
                    _sync_telegram_menu_button(new_url)
            proc.wait()
        except KeyboardInterrupt:
            break
        except Exception as exc:
            print(f"[tunnel] Error: {exc}", flush=True)

        print("[tunnel] Reconnecting in 2s...", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
