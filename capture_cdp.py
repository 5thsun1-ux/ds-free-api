"""Capture a DeepSeek session from the user's already-logged-in Chrome.

Strategy (no automation flags, no new login):

1. Copy the Default Chrome profile to ``session/chrome-copy`` (cache dirs
   excluded). The copy carries the existing login state.
2. Launch the real ``chrome.exe`` on the copy with a remote-debugging port.
3. Attach over CDP, read ``localStorage.userToken`` and cookies from the
   ``chat.deepseek.com`` page, and save ``session/session.json``.

If the copy does not carry a valid token, relaunch your own Chrome with
``--remote-debugging-port=9223`` and run this script with ``--attach``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
SOURCE_PROFILE = Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data"
COPY_PROFILE = ROOT / "session" / "chrome-copy"
SESSION_FILE = ROOT / "session" / "session.json"
PORT = 9223

_READ_TOKEN_JS = """
() => {
  try {
    const raw = window.localStorage.getItem('userToken');
    if (!raw) return null;
    const o = JSON.parse(raw);
    return (o && o.value) ? o.value : null;
  } catch (e) { return null; }
}
"""


def copy_profile() -> None:
    if (COPY_PROFILE / "Default").exists():
        return
    COPY_PROFILE.mkdir(parents=True, exist_ok=True)
    print(f"[cdp] copying Chrome profile: {SOURCE_PROFILE} -> {COPY_PROFILE}")
    result = subprocess.run(
        ["robocopy", str(SOURCE_PROFILE), str(COPY_PROFILE), "/E", "/R:1", "/W:1",
         "/XD", "Cache", "Code Cache", "GPUCache", "ShaderCache", "GrShaderCache",
         "Crashpad", "BrowserMetrics", "Media Cache", "Service Worker\\CacheStorage",
         "/XF", "LOCK", "SingletonCookie", "SingletonLock", "SingletonSocket"],
        capture_output=True, text=True,
    )
    # robocopy exit codes 0-7 = success (copied files, etc.)
    if result.returncode > 7:
        raise RuntimeError(f"robocopy failed ({result.returncode}): {result.stderr[:300]}")
    print(f"[cdp] profile copy done (robocopy exit {result.returncode})")


def launch_chrome_copy() -> subprocess.Popen:
    COPY_PROFILE.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([
        str(CHROME),
        f"--remote-debugging-port={PORT}",
        f"--user-data-dir={COPY_PROFILE}",
        "--no-first-run", "--no-default-browser-check",
        "https://chat.deepseek.com/",
    ])
    print(f"[cdp] Chrome (profile copy) started pid={proc.pid}")
    return proc


def wait_for_cdp(timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/json/version", timeout=2).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def capture_from_cdp() -> dict:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        page = None
        for ctx in browser.contexts:
            for pg in ctx.pages:
                if "chat.deepseek.com" in pg.url:
                    page = pg
                    break
        if page is None:
            browser.close()
            raise RuntimeError("No chat.deepseek.com page found in the attached Chrome.")
        token = page.evaluate(_READ_TOKEN_JS)
        if not token:
            browser.close()
            raise RuntimeError("No userToken in localStorage — the copied profile is not logged in.")
        cookies = {c["name"]: c["value"] for c in page.context.cookies("https://chat.deepseek.com")}
        ua = page.evaluate("() => navigator.userAgent")
        browser.close()
        return {
            "token": token,
            "cookies": cookies,
            "user_agent": ua,
            "captured_at": time.time(),
        }


def main() -> int:
    if "--attach" not in sys.argv:
        copy_profile()
        proc = launch_chrome_copy()
        try:
            if not wait_for_cdp():
                raise RuntimeError("Chrome remote-debugging port did not come up.")
            session = capture_from_cdp()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    else:
        if not wait_for_cdp(10):
            print("No Chrome with --remote-debugging-port=9223 found. Start it first, e.g.:")
            print(r'  chrome --remote-debugging-port=9223 https://chat.deepseek.com/')
            return 1
        session = capture_from_cdp()
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSION_FILE.write_text(json.dumps(session, indent=2), encoding="utf-8")
    print(f"[cdp] session saved: {SESSION_FILE} ({len(session['cookies'])} cookies)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
