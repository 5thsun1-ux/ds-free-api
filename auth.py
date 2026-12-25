"""Browser login + session capture for chat.deepseek.com.

Opens a visible Chrome window (persistent profile under ``session/profile``).
The user signs in by hand and solves the human-check once; this module then
captures ``localStorage.userToken`` plus session cookies into
``session/session.json`` (plain JSON, git-ignored — treat it like a password).

    .venv\\Scripts\\python.exe auth.py        # interactive login
    .venv\\Scripts\\python.exe auth.py --refresh   # headless re-capture
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "session" / "profile"
SESSION_FILE = ROOT / "session" / "session.json"
CHAT_URL = "https://chat.deepseek.com/"
SIGNIN_URL = "https://chat.deepseek.com/sign_in"
MAX_AGE = 6 * 3600  # seconds before a cached session is refreshed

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


def _launch(p, headless: bool):
    """Use the installed system Chrome (less automation fingerprint than the
    bundled Chromium); fall back to Playwright's bundled Chromium.

    ``--no-sandbox`` is dropped: Playwright adds it by default on Windows and
    Chrome shows a security banner for it, which also flags automation.
    """
    args = ["--disable-blink-features=AutomationControlled",
            "--no-first-run", "--no-default-browser-check"]
    common = dict(headless=headless, args=args, viewport={"width": 1280, "height": 900},
                  locale="ko-KR", ignore_default_args=["--no-sandbox"])
    try:
        return p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="chrome", **common)
    except Exception:
        return p.chromium.launch_persistent_context(str(PROFILE_DIR), **common)


def _eval_safe(page, js: str):
    try:
        return page.evaluate(js)
    except Exception as exc:
        if "Execution context was destroyed" in str(exc) or "navigation" in str(exc).lower():
            return None
        raise


def _goto(page, url: str) -> None:
    try:
        page.goto(url, wait_until="commit", timeout=60000)
    except Exception as exc:
        print(f"[auth] navigation interrupted ({type(exc).__name__}); continuing.")
    page.wait_for_timeout(2000)


def _capture(context, page) -> dict | None:
    token = _eval_safe(page, _READ_TOKEN_JS)
    if not token:
        return None
    return {
        "token": token,
        "cookies": {c["name"]: c["value"] for c in context.cookies()},
        "user_agent": _eval_safe(page, "() => navigator.userAgent") or "",
        "captured_at": time.time(),
    }


def save_session(session: dict) -> None:
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSION_FILE.write_text(json.dumps(session, indent=2), encoding="utf-8")
    print(f"[auth] session saved: {SESSION_FILE}")


def load_session() -> dict | None:
    if not SESSION_FILE.exists():
        return None
    try:
        return json.loads(SESSION_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _wait_for_token(page, timeout: float = 300.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _eval_safe(page, _READ_TOKEN_JS):
            return True
        page.wait_for_timeout(1000)
    return False


def login(headless: bool = False) -> dict:
    """Visible (or headless) login. Waits up to 5 minutes for the user."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = _launch(p, headless)
        page = context.pages[0] if context.pages else context.new_page()
        _goto(page, CHAT_URL)
        if not _eval_safe(page, _READ_TOKEN_JS):
            _goto(page, SIGNIN_URL)
            print("[auth] Please sign in in the browser window and solve the "
                  "human-check if shown. Waiting up to 5 minutes...")
            if not _wait_for_token(page):
                context.close()
                raise RuntimeError("Login timed out — no token captured.")
        session = _capture(context, page)
        context.close()
    if session is None:
        raise RuntimeError("Signed in, but could not read the token.")
    save_session(session)
    return session


def refresh() -> dict | None:
    """Headless re-capture from the persistent profile. None if logged out."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = _launch(p, headless=True)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            _goto(page, CHAT_URL)
            session = _capture(context, page)
        finally:
            context.close()
    if session is not None:
        save_session(session)
    return session


def get_session() -> dict:
    """Cached session if fresh, else headless refresh, else interactive login."""
    cached = load_session()
    if cached and time.time() - cached.get("captured_at", 0) < MAX_AGE:
        return cached
    session = refresh()
    if session is not None:
        return session
    print("[auth] No valid session — opening a browser window to log in...")
    return login()


if __name__ == "__main__":
    if "--refresh" in sys.argv:
        s = refresh()
        print("refresh OK" if s else "no session (logged out)")
    else:
        s = login()
        print(f"[auth] captured token {s['token'][:10]}... ({len(s['cookies'])} cookies)")
