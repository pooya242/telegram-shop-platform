#!/usr/bin/env python3
import os
import sys
import re
import time
import signal
import shutil
import logging
import subprocess
import requests

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] [TunnelWatchdog] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("TunnelWatchdog")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TUNNEL_FILE = os.path.join(BASE_DIR, "tunnel_url.txt")
ENV_FILE = os.path.join(BASE_DIR, ".env")

try:
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)
except Exception:
    pass

PORT = int(os.getenv("PORT", os.getenv("WEBAPP_PORT", "5000")))

CHECK_INTERVAL_SECONDS = 30
MAX_CONSECUTIVE_FAILURES = 8
CONNECT_TIMEOUT_SECONDS = 60

URL_PATTERN = re.compile(r"https://[a-zA-Z0-9.-]+\.trycloudflare\.com")


def find_cloudflared_binary() -> str:
    candidates = [
        shutil.which("cloudflared"),
        "/usr/local/bin/cloudflared",
        "/usr/bin/cloudflared",
        os.path.join(BASE_DIR, "cloudflared"),
        os.path.join(BASE_DIR, "cloudflared.exe"),
    ]
    for c in candidates:
        if c and os.path.isfile(c) and (os.access(c, os.X_OK) or sys.platform == "win32"):
            return c
    return "cloudflared"


def update_env_url(new_url: str) -> None:
    if not os.path.exists(ENV_FILE):
        return

    try:
        with open(ENV_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()

        found = False
        new_lines = []
        for line in lines:
            if line.strip().startswith("WEBAPP_URL="):
                new_lines.append(f"WEBAPP_URL={new_url}\n")
                found = True
            else:
                new_lines.append(line)

        if not found:
            new_lines.append(f"\nWEBAPP_URL={new_url}\n")

        with open(ENV_FILE, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
    except Exception as e:
        logger.warning("Error updating .env: %s", e)


def save_tunnel_url(url: str) -> None:
    try:
        with open(TUNNEL_FILE, "w", encoding="utf-8") as f:
            f.write(url.strip() + "\n")
        update_env_url(url)
        logger.info("Tunnel URL updated in config files: %s", url)
    except Exception as e:
        logger.error("Error saving tunnel URL: %s", e)


class TunnelManager:
    def __init__(self):
        self.process = None
        self.current_url = None
        self.running = True
        self.cloudflared_bin = find_cloudflared_binary()

    def kill_existing(self):
        if self.process:
            try:
                self.process.terminate()
                self.process.wait(timeout=3)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            self.process = None

    def start_tunnel(self) -> str:
        self.kill_existing()
        cmd = [
            self.cloudflared_bin,
            "tunnel",
            "--url",
            f"http://127.0.0.1:{PORT}",
            "--protocol",
            "http2",
            "--edge-ip-version",
            "4",
            "--no-autoupdate",
        ]
        logger.info("Executing: %s", " ".join(cmd))

        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError:
            logger.error("cloudflared binary not found!")
            time.sleep(20)
            return None

        deadline = time.time() + CONNECT_TIMEOUT_SECONDS
        extracted_url = None

        while time.time() < deadline:
            if self.process.poll() is not None:
                logger.warning("cloudflared process terminated before URL extraction.")
                break

            line = self.process.stdout.readline()
            if not line:
                time.sleep(0.2)
                continue

            match = URL_PATTERN.search(line)
            if match:
                extracted_url = match.group(0)
                break

        if not extracted_url:
            logger.error("Tunnel URL was not extracted within timeout.")
            self.kill_existing()
            return None

        self.current_url = extracted_url
        save_tunnel_url(extracted_url)
        return extracted_url

    def test_health(self) -> bool:
        if not self.current_url:
            return False

        if self.process is None or self.process.poll() is not None:
            return False

        try:
            health_url = f"{self.current_url}/health"
            resp = requests.get(health_url, timeout=10)
            if resp.status_code == 200:
                return True
        except Exception:
            pass

        try:
            resp_local = requests.get(f"http://127.0.0.1:{PORT}/health", timeout=5)
            if resp_local.status_code == 200 and self.process.poll() is None:
                return True
        except Exception:
            pass

        return False

    def run(self):
        consecutive_failures = 0

        while self.running:
            if not self.current_url or self.process is None or self.process.poll() is not None:
                logger.info("Creating new Cloudflare tunnel...")
                url = self.start_tunnel()
                if url:
                    logger.info("Cloudflare tunnel active: %s", url)
                    consecutive_failures = 0
                    time.sleep(10)
                else:
                    logger.warning("Provisioning failed. Waiting 45s to avoid Cloudflare rate limit...")
                    time.sleep(45)
                    continue

            time.sleep(CHECK_INTERVAL_SECONDS)
            if not self.running:
                break

            if self.test_health():
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                logger.warning(
                    "Health check warning (%d/%d)",
                    consecutive_failures,
                    MAX_CONSECUTIVE_FAILURES,
                )

                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    logger.warning("Tunnel health failed consecutively. Re-provisioning...")
                    self.current_url = None
                    consecutive_failures = 0

    def stop(self):
        self.running = False
        self.kill_existing()


def main():
    manager = TunnelManager()

    def handle_signal(sig, frame):
        logger.info("Received termination signal; stopping tunnel...")
        manager.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    manager.run()


if __name__ == "__main__":
    main()
