"""HM-49 Android smoke test of the real APK on an emulator or device (debug build).

It installs the APK with adb, starts it, and drives the app's own WebView through its DevTools
socket (enabled in debug builds only) with plain Chrome DevTools Protocol calls. It runs against
the environment compiled into the APK (QA):

* install, startup, public listing and report detail;
* sign-in starts Authorization Code + PKCE in the system browser with the huellamap-android client
  and its custom-scheme redirect, and the redirect intent is routed back into the app;
* the location permission is requested at runtime through Android;
* HTTPS requests with an invalid certificate are rejected (wrong host, expired, self-signed).

A real sign-in needs a QA account and is not automated here.

Usage:
    python tests/native/android_smoke.py --serial emulator-5584 \
        --apk apps/android/android/app/build/outputs/apk/debug/app-debug.apk
"""
import argparse
import itertools
import json
import os
import re
import socket
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websocket

PACKAGE = "com.huellamap.app"
SDK = Path(os.environ.get("ANDROID_HOME") or Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk")
ADB = SDK / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")


def adb(serial, *args, check=True):
    result = subprocess.run([str(ADB), "-s", serial, *args], capture_output=True, text=True, timeout=180)
    if check and result.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait(predicate, timeout=60, message="condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            value = predicate()
        except Exception as error:  # the page may be navigating
            last, value = error, None
        if value:
            return value
        time.sleep(1)
    raise AssertionError(f"timed out waiting for {message}{f' ({last})' if last else ''}")


class Page:
    """Minimal CDP client for the app WebView page."""

    def __init__(self, port):
        self.port = port
        self.ids = itertools.count(1)
        self.ws = None
        self.connect()

    def connect(self):
        def target():
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=5) as response:
                pages = json.load(response)
            return next((p for p in pages if p.get("url", "").startswith("https://localhost/")), None)
        found = wait(target, message="app page target")
        if self.ws:
            self.ws.close()
        self.ws = websocket.create_connection(found["webSocketDebuggerUrl"], timeout=90, suppress_origin=True)

    def evaluate(self, expression, await_promise=False):
        message_id = next(self.ids)
        self.ws.send(json.dumps({"id": message_id, "method": "Runtime.evaluate", "params": {
            "expression": expression, "awaitPromise": await_promise, "returnByValue": True}}))
        while True:
            reply = json.loads(self.ws.recv())
            if reply.get("id") == message_id:
                break
        if "exceptionDetails" in reply.get("result", {}):
            raise RuntimeError(reply["result"]["exceptionDetails"].get("text"))
        return reply["result"]["result"].get("value")

    def safe(self, expression):
        try:
            return self.evaluate(expression)
        except (websocket.WebSocketException, OSError):
            self.connect()
            return None

    def wait_for(self, expression, timeout=60, message=None):
        return wait(lambda: self.safe(expression), timeout, message or expression)

    def text(self, value, timeout=60):
        return self.wait_for(f"document.body && document.body.innerText.includes({json.dumps(value)})", timeout, value)


def ui_dump(serial):
    adb(serial, "shell", "uiautomator", "dump", "/sdcard/hm49-ui.xml", check=False)
    return adb(serial, "shell", "cat", "/sdcard/hm49-ui.xml", check=False)


def focused_window(serial):
    match = re.search(r"mCurrentFocus=Window\{\S+ \S+ (\S+)\}", adb(serial, "shell", "dumpsys", "window", check=False))
    return match.group(1) if match else ""


def run(apk, serial):
    release = adb(serial, "shell", "getprop", "ro.build.version.release")
    sdk = int(adb(serial, "shell", "getprop", "ro.build.version.sdk"))
    assert sdk >= 29, f"Android 10 or later is required, found API {sdk}"
    print(f"Device: Android {release} (API {sdk})")

    adb(serial, "uninstall", PACKAGE, check=False)
    adb(serial, "install", "-r", str(apk))
    print("PASS install")

    adb(serial, "shell", "am", "start", "-W", "-n", f"{PACKAGE}/.MainActivity")
    pid = wait(lambda: adb(serial, "shell", "pidof", PACKAGE, check=False), message="app process").split()[0]
    socket_name = f"webview_devtools_remote_{pid}"
    wait(lambda: socket_name in adb(serial, "shell", "cat", "/proc/net/unix", check=False), message="DevTools socket")
    port = free_port()
    adb(serial, "forward", f"tcp:{port}", f"localabstract:{socket_name}")
    try:
        page = Page(port)
        page.text("HuellaMap")
        assert page.evaluate("location.origin") == "https://localhost"
        print("PASS startup (bundled UI served from https://localhost)")

        page.evaluate("location.assign('/reports')")
        page.wait_for("document.querySelectorAll('article.report-card').length > 0", message="report cards")
        cards = page.evaluate("document.querySelectorAll('article.report-card').length")
        fallback = page.evaluate("!!document.querySelector('.search-unavailable')")
        print(f"PASS public listing from QA ({cards} reports{'; Search not routed in QA, Reports fallback shown' if fallback else ''})")

        page.evaluate("document.querySelector('article.report-card .report-card-main').click()")
        page.wait_for("/\\/reports\\/[0-9a-f-]{36}$/.test(location.pathname) && !!document.querySelector('.detail-card h1')", message="report detail")
        print(f"PASS report detail ({page.evaluate('document.querySelector(\".detail-card h1\").innerText')!r})")

        # Sign-in stores the PKCE request (localStorage on native) and opens Custom Tabs.
        page.evaluate("location.assign('/login')")
        stored = page.wait_for("""Object.keys(localStorage)
            .filter((key) => key.startsWith('oidc.') && !key.startsWith('oidc.user'))
            .map((key) => localStorage.getItem(key))[0] || null""", message="stored PKCE state")
        state = json.loads(stored)
        browser = wait(lambda: (lambda name: name if "chrome" in name.lower() or "customtab" in name.lower() else None)(focused_window(serial)),
                       timeout=30, message="system browser in front")
        assert state["client_id"] == "huellamap-android", state["client_id"]
        assert state["redirect_uri"] == "com.huellamap.app://auth/callback", state["redirect_uri"]
        assert state.get("code_verifier"), "PKCE verifier missing"
        print(f"PASS sign-in opened the system browser ({browser}) with huellamap-android, the custom-scheme redirect and a PKCE verifier")

        # Replay the redirect intent with an invalid code: it must reach /oidc/callback in the app,
        # and Keycloak must reject the code at the token endpoint.
        callback = f"com.huellamap.app://auth/callback?code=invalid-hm49-smoke&state={urllib.parse.quote(state['id'])}"
        adb(serial, "shell", "am", "start", "-W", "-a", "android.intent.action.VIEW", "-d", f"'{callback}'")
        wait(lambda: PACKAGE in focused_window(serial), timeout=30, message="app back in front")
        page.connect()
        page.text("No se pudo completar el inicio de sesión")
        print("PASS redirect intent returns to the app and Keycloak rejects the invalid code")

        # Location permission through Android's runtime prompt.
        page.evaluate("location.assign('/')")
        page.text("HuellaMap")
        page.evaluate("navigator.geolocation.getCurrentPosition(() => {}, () => {}); true")
        dump = wait(lambda: (lambda xml: xml if "permissioncontroller" in xml else None)(ui_dump(serial)), timeout=30, message="permission dialog")
        assert re.search(r"(?i)ubicaci|location", dump), "location permission dialog not shown"
        adb(serial, "shell", "input", "keyevent", "KEYCODE_BACK", check=False)
        print("PASS location permission requested at runtime")

        # Certificate validation through the native HTTP stack (CapacitorHttp).
        results = page.evaluate("""(async () => {
            const probe = async (url) => {
                try { const response = await fetch(url, { cache: 'no-store' }); return `status ${response.status}` }
                catch (error) { return `rejected: ${String(error && error.message || error).slice(0, 140)}` }
            }
            return {
                valid: await probe('https://qa.huellamap.dynv6.net/api/reports?page=0&size=1'),
                wrongHost: await probe('https://wrong.host.badssl.com/'),
                expired: await probe('https://expired.badssl.com/'),
                selfSigned: await probe('https://self-signed.badssl.com/'),
            }
        })()""", await_promise=True)
        print(f"Certificate probes: {json.dumps(results, ensure_ascii=False)}")
        assert results["valid"].startswith("status 200"), results
        for name in ("wrongHost", "expired", "selfSigned"):
            assert results[name].startswith("rejected"), (name, results[name])
        print("PASS invalid certificates are rejected")
        page.ws.close()
    finally:
        adb(serial, "forward", "--remove", f"tcp:{port}", check=False)
    print("PASS: HM-49 Android smoke test")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--serial", required=True)
    args = parser.parse_args()
    run(args.apk.resolve(), args.serial)
