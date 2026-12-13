"""HM-49 Windows smoke test of the real NSIS installer (per-user, silent).

It installs the package, starts the installed HuellaMap.exe with a DevTools port and drives it
against the environment compiled into the package (QA):

* silent per-user install and startup of the installed executable;
* public listing and report detail through the main-process HTTPS forwarding;
* sign-in builds an Authorization Code + PKCE request for the huellamap-desktop client with the
  registered loopback redirect (captured instead of opening a browser);
* the loopback redirect returns to the app and Keycloak rejects an invalid code;
* with --real-login (HM-38): a real QA account signs in through Keycloak, the app shows the
  authenticated session and the user's own reports, and signs out;
* uninstall.

Usage:
    python tests/native/windows_smoke.py --installer apps/desktop/dist/HuellaMap-Setup-0.1.0-x64.exe
    QA_E2E_USER_A_USERNAME=... QA_E2E_USER_A_PASSWORD=... \
        python tests/native/windows_smoke.py --installer ... --real-login
"""
import argparse
import os
import queue
import re
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from qa_login import keycloak_redirect, qa_account

INSTALL_DIR = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "huellamap-desktop"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait(predicate, timeout=60, message="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {message}")


def run(installer, real_login=False):
    account = qa_account() if real_login else None
    subprocess.run([str(installer), "/S"], check=True, timeout=300)
    executable = wait(lambda: next(iter(INSTALL_DIR.glob("HuellaMap.exe")), None), timeout=120, message="installed executable")
    print(f"PASS silent per-user install ({executable})")

    port = free_port()
    env = dict(os.environ, HUELLAMAP_CAPTURE_EXTERNAL_URLS="1")
    process = subprocess.Popen([str(executable), f"--remote-debugging-port={port}"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in process.stdout], daemon=True).start()
    try:
        wait(lambda: _devtools_ready(port), message="DevTools endpoint")
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            page = wait(lambda: next((p for c in browser.contexts for p in c.pages if p.url.startswith("app://huellamap/")), None),
                        message="app window")
            expect(page.get_by_role("link", name="Ir al inicio")).to_be_visible(timeout=30000)
            print("PASS startup (bundled UI served from app://huellamap)")

            page.goto("app://huellamap/reports")
            expect(page.locator("article.report-card").first).to_be_visible(timeout=60000)
            fallback = page.locator(".search-unavailable").count() > 0
            print(f"PASS public listing from QA ({page.locator('article.report-card').count()} reports"
                  f"{'; Search not routed in QA, Reports fallback shown' if fallback else ''})")

            page.locator("article.report-card .report-card-main").first.click()
            expect(page.locator(".detail-card h1")).to_be_visible(timeout=30000)
            print(f"PASS report detail ({page.locator('.detail-card h1').inner_text()!r})")

            page.goto("app://huellamap/login")
            line = wait(lambda: _next_external(lines), timeout=60, message="authorization URL")
            url = urllib.parse.urlparse(line)
            params = urllib.parse.parse_qs(url.query)
            assert url.geturl().startswith("https://qa.huellamap.dynv6.net/auth/realms/huellamap/protocol/openid-connect/auth?"), line
            assert params["client_id"] == ["huellamap-desktop"], params
            assert params["redirect_uri"] == ["http://127.0.0.1:49152/oauth/callback"], params
            assert params["response_type"] == ["code"] and params["code_challenge_method"] == ["S256"], params
            assert params["scope"] == ["openid profile email reports-service-audience"], params
            print("PASS sign-in request: Authorization Code + PKCE S256, huellamap-desktop, loopback redirect")
            expect(page.get_by_text("Completa el inicio de sesión en el navegador")).to_be_visible(timeout=10000)

            callback = f"http://127.0.0.1:49152/oauth/callback?code=invalid-hm49-smoke&state={urllib.parse.quote(params['state'][0])}"
            with urllib.request.urlopen(callback, timeout=10) as response:
                assert "Inicio de sesión recibido" in response.read().decode("utf-8")
            page = wait(lambda: next((p for c in browser.contexts for p in c.pages if p.url.startswith("app://huellamap/")), None))
            expect(page.get_by_text("No se pudo completar el inicio de sesión")).to_be_visible(timeout=60000)
            print("PASS loopback redirect returns to the app and Keycloak rejects the invalid code")

            if account:
                page.goto("app://huellamap/login")
                line = wait(lambda: _next_external(lines), timeout=60, message="authorization URL")
                redirect = keycloak_redirect(line, "http://127.0.0.1:49152/oauth/callback", *account)
                with urllib.request.urlopen(redirect, timeout=10) as response:  # what the browser would do
                    assert "Inicio de sesión recibido" in response.read().decode("utf-8")
                page = wait(lambda: next((p for c in browser.contexts for p in c.pages if p.url.startswith("app://huellamap/")), None))
                expect(page.get_by_role("button", name="Salir")).to_be_visible(timeout=60000)
                page.goto("app://huellamap/dashboard")
                expect(page.get_by_role("heading", name="Mis reportes")).to_be_visible(timeout=30000)
                expect(page.get_by_text("No se pudo")).to_have_count(0)
                print("PASS real QA sign-in: authenticated session and the user's own reports (Reports API with the token)")
                page.get_by_role("button", name="Salir").click()
                expect(page.get_by_role("link", name="Iniciar sesión")).to_be_visible(timeout=30000)
                print("PASS sign-out clears the local session")
            else:
                print("NOT RUN real QA sign-in (pass --real-login with a QA account)")
            browser.close()
    finally:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
        uninstaller = INSTALL_DIR / "Uninstall HuellaMap.exe"
        if uninstaller.exists():
            subprocess.run([str(uninstaller), "/S"], check=False, timeout=300)
            wait(lambda: not (INSTALL_DIR / "HuellaMap.exe").exists(), timeout=120, message="uninstall")
            print("PASS silent uninstall")
    print("PASS: HM-49 Windows smoke test")


def _devtools_ready(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2):
            return True
    except OSError:
        return False


def _next_external(lines):
    try:
        while True:
            line = lines.get_nowait()
            match = re.match(r"HUELLAMAP_EXTERNAL_URL (\S+)", line)
            if match:
                return match.group(1)
    except queue.Empty:
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", required=True, type=Path)
    parser.add_argument("--real-login", action="store_true", help="sign in with a real QA account (HM-38)")
    arguments = parser.parse_args()
    run(arguments.installer.resolve(), arguments.real_login)
