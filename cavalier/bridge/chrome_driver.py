"""Real stock Google Chrome driver on Xvfb :99 for human-paced X operations.

Design principles:
- Runs genuine /usr/bin/google-chrome (no headless_shell, no --enable-automation)
  on a local Xvfb virtual display (:99, -nolisten tcp) using a persistent profile.
- Never automates passwords or logins. Operator logs into @operator once manually.
- Parks on about:blank when idle (zero background network chatter).
- Enforces single-hop operations, human typing pacing, and hard circuit-breaking
  on any login wall, challenge, captcha, or rate-limit banner.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..core.config import load_persona, persona_handle
from ..core.shaker import next_post_delta_secs


def _lazy_sync_playwright() -> Any:
    """Import playwright.sync_api lazily so importing cavalier.bridge never requires it."""
    try:
        from playwright.sync_api import sync_playwright as _sp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "playwright is not installed; install optional extra 'browser' (pip install 'cavalier-nod[browser]')."
        ) from exc
    return _sp


def sync_playwright() -> Any:
    return _lazy_sync_playwright()()


def _parse_extra_media_dirs() -> tuple[Path, ...]:
    primary = Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media")).expanduser().resolve()
    extras: list[Path] = [primary]
    for raw in os.environ.get("CAVALIER_EXTRA_MEDIA_DIRS", "").split(":"):
        part = raw.strip()
        if part:
            p = Path(part).expanduser().resolve()
            if p not in extras:
                extras.append(p)
    fallback = os.environ.get("CAVALIER_FALLBACK_MEDIA_DIR", "").strip()
    if fallback:
        fp = Path(fallback).expanduser().resolve()
        if fp not in extras:
            extras.append(fp)
    return tuple(extras)


DISPLAY_NUM = os.environ.get("CAVALIER_X_DISPLAY", ":99")
CDP_PORT = int(os.environ.get("CAVALIER_X_CDP_PORT", "9229"))
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"
PROFILE_DIR = Path(os.environ.get("CAVALIER_X_PROFILE_DIR", "data/chrome-profile")).expanduser()
PROOFS_DIR = Path(os.environ.get("CAVALIER_X_PROOFS_DIR", "data/proofs")).expanduser()
ALLOWED_MEDIA_DIRS = _parse_extra_media_dirs()
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_VIDEO_EXTS = {".mp4"}
ALLOWED_MEDIA_EXTS = ALLOWED_IMAGE_EXTS | ALLOWED_VIDEO_EXTS

X_STATUS_URL_RE = re.compile(
    r"^https://(?:www\.)?(?:x\.com|twitter\.com)/[A-Za-z0-9_]{1,32}/status/([0-9]{5,24})(?:[/?#].*)?$"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rand_sleep(lo: float, hi: float) -> None:
    time.sleep(random.SystemRandom().uniform(lo, hi))


def validate_x_status_url(url: str) -> str:
    clean = (url or "").strip()
    if not X_STATUS_URL_RE.match(clean):
        raise ValueError("URL must be a valid https://x.com/<handle>/status/<id> link.")
    return clean.split("?")[0].split("#")[0]


def validate_media_path(media_path: str | None) -> Path | None:
    if not media_path:
        return None
    raw = Path(media_path).expanduser()
    if raw.is_symlink():
        raise ValueError("Symlink media paths are rejected.")
    p = raw.resolve()
    if not p.is_file():
        raise ValueError("Media file does not exist.")
    if p.suffix.lower() not in ALLOWED_MEDIA_EXTS:
        raise ValueError("Only PNG/JPG/WEBP image or MP4 video files are allowed.")
    if p.suffix.lower() in ALLOWED_VIDEO_EXTS and p.stat().st_size > 512 * 1024 * 1024:
        raise ValueError("MP4 video exceeds 512 MiB X upload limit.")
    allowed = _parse_extra_media_dirs()
    if not any(p.is_relative_to(base) for base in allowed):
        raise ValueError("Media path must reside inside an allowed Cavalier media directory.")
    return p


class HumanChromeDriver:
    """Manages Xvfb + persistent real Google Chrome + human-paced Playwright CDP ops."""

    def __init__(
        self,
        *,
        ensure_dirs: bool = True,
        page_session_factory: Callable[[], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        hop_delay_fn: Callable[[int | None], int] | None = None,
        media_ready_timeout_secs: float = 90.0,
    ) -> None:
        self._lock = threading.Lock()
        self._xvfb_proc: subprocess.Popen[bytes] | None = None
        self._chrome_proc: subprocess.Popen[bytes] | None = None
        self._page_session_factory = page_session_factory
        self._sleep = sleep_fn or time.sleep
        self._hop_delay_fn = hop_delay_fn or (lambda prev: next_post_delta_secs(previous_delta=prev))
        self.media_ready_timeout_secs = max(1.0, float(media_ready_timeout_secs))
        self.session_state: str = "UNCHECKED"  # UNCHECKED | READY | LOGIN_REQUIRED | CIRCUIT_OPEN
        self.session_handle: str = ""
        self.circuit_reason: str = ""
        self.last_check_utc: str = ""
        self.last_action_utc: str = ""
        self.last_action_kind: str = ""
        if ensure_dirs:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            PROOFS_DIR.mkdir(parents=True, exist_ok=True)
            Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media")).expanduser().mkdir(parents=True, exist_ok=True)

    def _cdp_alive(self) -> bool:
        try:
            with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _ensure_xvfb(self) -> None:
        lock_file = Path(f"/tmp/.X{DISPLAY_NUM.lstrip(':')}-lock")
        if lock_file.exists():
            try:
                pid = int(lock_file.read_text().strip())
                os.kill(pid, 0)
                return
            except Exception:
                pass
        xvfb_bin = shutil.which("Xvfb") or "/usr/bin/Xvfb"
        self._xvfb_proc = subprocess.Popen(
            [xvfb_bin, DISPLAY_NUM, "-screen", "0", "1440x900x24", "-nolisten", "tcp", "-ac"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(25):
            if lock_file.exists():
                time.sleep(0.25)
                return
            time.sleep(0.1)

    def ensure_browser(self) -> bool:
        """Start Xvfb and stock Google Chrome parked on about:blank (no auto-navigation)."""
        if self._page_session_factory is not None:
            return True
        self._ensure_xvfb()
        if self._cdp_alive():
            return True
        chrome_bin = shutil.which("google-chrome") or "/usr/bin/google-chrome"
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY_NUM
        args = [
            chrome_bin,
            f"--user-data-dir={PROFILE_DIR}",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={CDP_PORT}",
            "--window-size=1440,900",
            "--window-position=0,0",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--disable-dev-shm-usage",
            "about:blank",
        ]
        self._chrome_proc = subprocess.Popen(
            args,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(50):
            if self._cdp_alive():
                return True
            time.sleep(0.2)
        return False

    def stop(self) -> None:
        for proc in (self._chrome_proc, self._xvfb_proc):
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def reset_circuit(self) -> None:
        with self._lock:
            self.circuit_reason = ""
            if self.session_state == "CIRCUIT_OPEN":
                self.session_state = "UNCHECKED"

    def status_dict(self) -> dict[str, Any]:
        return {
            "display": DISPLAY_NUM,
            "cdp_alive": self._cdp_alive(),
            "profile_dir": str(PROFILE_DIR),
            "session_state": self.session_state,
            "session_handle": self.session_handle,
            "circuit_reason": self.circuit_reason,
            "last_check_utc": self.last_check_utc,
            "last_action_utc": self.last_action_utc,
            "last_action_kind": self.last_action_kind,
        }

    def _detect_challenge(self, page: Any) -> tuple[str | None, str]:
        url = (page.url or "").lower()
        if any(tok in url for tok in ("/i/flow/login", "/login", "x.com/i/flow/signup")):
            return "LOGIN_REQUIRED", "X login screen detected. Complete 1-time manual sign-in."
        if any(tok in url for tok in ("/account/access", "arkose", "challenge")):
            return "CIRCUIT_OPEN", f"X security challenge detected at {page.url}. Paused safely."
        try:
            body_text = (page.locator("body").inner_text(timeout=3000) or "")[:2000].lower()
        except Exception:
            body_text = ""
        if "rate limit exceeded" in body_text or "too many requests" in body_text:
            return "CIRCUIT_OPEN", "X rate-limit banner detected. Circuit breaker engaged."
        if "suspicious login" in body_text or "verify your identity" in body_text or "are you a robot" in body_text:
            return "CIRCUIT_OPEN", "X verification prompt detected. Circuit breaker engaged."
        if ("sign in to x" in body_text or "happening now" in body_text) and "sign in" in body_text and "create account" in body_text:
            return "LOGIN_REQUIRED", "Chrome profile is not signed into X yet."
        return None, ""

    def _detect_handle(self, page: Any) -> str:
        try:
            href = page.locator('a[data-testid="AppTabBar_Profile_Link"]').first.get_attribute("href", timeout=3500)
            if href and href.startswith("/") and len(href) > 1:
                return "@" + href.strip("/").split("/")[0]
        except Exception:
            pass
        return ""

    def _human_scroll(self, page: Any, steps: int = 2) -> None:
        rng = random.SystemRandom()
        for _ in range(steps):
            delta_y = rng.randint(280, 620)
            page.mouse.wheel(0, delta_y)
            _rand_sleep(1.4, 3.1)

    def _human_type(self, page: Any, text: str) -> None:
        """Type at human pacing with natural jitter, punctuation pauses, and Shift+Enter newlines."""
        rng = random.SystemRandom()
        lines = text.split("\n")
        words_since_pause = 0
        for line_idx, line in enumerate(lines):
            if line_idx > 0:
                _rand_sleep(0.18, 0.42)
                page.keyboard.press("Shift+Enter")
                _rand_sleep(0.16, 0.36)
            for ch in line:
                delay_ms = rng.randint(32, 84)
                page.keyboard.type(ch, delay=delay_ms)
                if ch in ".!?":
                    _rand_sleep(0.18, 0.38)
                elif ch in ",;:":
                    _rand_sleep(0.10, 0.24)
                elif ch == " ":
                    words_since_pause += 1
                    if words_since_pause >= rng.randint(6, 11):
                        _rand_sleep(0.20, 0.50)
                        words_since_pause = 0

    def _human_paste_draft(self, page: Any, text: str) -> None:
        """Insert pre-written Studio draft paragraph-by-paragraph like a human copy-pasting from notes (~40-55s/thread)."""
        lines = text.split("\n")
        for line_idx, line in enumerate(lines):
            if line_idx > 0:
                _rand_sleep(0.14, 0.34)
                page.keyboard.press("Shift+Enter")
                _rand_sleep(0.14, 0.30)
            if line:
                page.keyboard.insert_text(line)
                _rand_sleep(0.32, 0.78)

    def _get_work_page(self, browser: Any) -> tuple[Any, bool]:
        """Reuse existing context and open a clean single tab so we never leave clutter."""
        contexts = browser.contexts
        ctx = contexts[0] if contexts else browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        return page, True

    def _close_quietly(self, page: Any) -> None:
        try:
            page.goto("about:blank", wait_until="domcontentloaded", timeout=5000)
        except Exception:
            pass
        try:
            page.close()
        except Exception:
            pass

    def check_session(self) -> dict[str, Any]:
        with self._lock:
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "session_state": self.session_state}
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=25000)
                    _rand_sleep(3.2, 5.2)
                    flag, reason = self._detect_challenge(page)
                    self.last_check_utc = _utc_now()
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        self.session_handle = ""
                        return {"ok": False, "session_state": flag, "reason": reason}
                    handle = self._detect_handle(page)
                    if handle:
                        self.session_state = "READY"
                        self.session_handle = handle
                        self.circuit_reason = ""
                        return {"ok": True, "session_state": "READY", "handle": handle}
                    self.session_state = "LOGIN_REQUIRED"
                    self.circuit_reason = "Profile link not visible; sign into @operator once."
                    return {"ok": False, "session_state": "LOGIN_REQUIRED", "reason": self.circuit_reason}
                finally:
                    self._close_quietly(page)

    def _extract_articles(self, page: Any, limit: int = 12, parent_url: str = "") -> list[dict[str, Any]]:
        js = """
        (limit) => {
          const out = [];
          const seen = new Set();
          const articles = document.querySelectorAll('article[data-testid="tweet"]');
          for (const art of articles) {
            if (out.length >= limit) break;
            const timeEl = art.querySelector('time');
            const linkEl = timeEl ? timeEl.closest('a') : null;
            const href = linkEl ? linkEl.getAttribute('href') : '';
            if (!href || !href.includes('/status/')) continue;
            const m = href.match(/^\\/([^/]+)\\/status\\/([0-9]+)/);
            if (!m) continue;
            const handle = '@' + m[1];
            const tweetId = m[2];
            if (seen.has(tweetId)) continue;
            seen.add(tweetId);
            const textEl = art.querySelector('[data-testid="tweetText"]');
            const text = textEl ? textEl.innerText.trim() : '';
            if (!text) continue;
            const nameEl = art.querySelector('[data-testid="User-Name"] span');
            const authorName = nameEl ? nameEl.innerText.trim() : m[1];
            const statCount = (tid) => {
              const el = art.querySelector('[data-testid="' + tid + '"]');
              if (!el) return '';
              const lbl = el.getAttribute('aria-label') || el.innerText || '';
              const nm = lbl.match(/([0-9][0-9.,]*[KkMm]?)/);
              return nm ? nm[1] : '';
            };
            out.push({
              external_id: 'x:' + tweetId,
              tweet_id: tweetId,
              author_handle: handle,
              author_name: authorName,
              source_text: text.slice(0, 1400),
              source_url: 'https://x.com' + href.split('?')[0],
              source_created_at: timeEl ? (timeEl.getAttribute('datetime') || '') : '',
              metrics: {
                replies: statCount('reply'),
                reposts: statCount('retweet'),
                likes: statCount('like'),
              },
            });
          }
          return out;
        }
        """
        items = page.evaluate(js, limit) or []
        for item in items:
            item["platform"] = "x"
            item["parent_url"] = parent_url
        return items

    def fetch_mentions(self, limit: int = 12) -> dict[str, Any]:
        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason, "items": []}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "items": []}
            t0 = time.monotonic()
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    page.goto("https://x.com/notifications/mentions", wait_until="domcontentloaded", timeout=25000)
                    _rand_sleep(3.6, 6.2)
                    flag, reason = self._detect_challenge(page)
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        return {"ok": False, "error": flag.lower(), "reason": reason, "items": []}
                    handle = self._detect_handle(page)
                    if handle:
                        self.session_state = "READY"
                        self.session_handle = handle
                    self._human_scroll(page, steps=2)
                    items = self._extract_articles(page, limit=limit)
                    for it in items:
                        it["kind"] = "mention"
                    self.last_action_utc = _utc_now()
                    self.last_action_kind = "fetch_mentions"
                    return {
                        "ok": True,
                        "session_state": self.session_state,
                        "handle": self.session_handle,
                        "elapsed_secs": round(time.monotonic() - t0, 1),
                        "items": items,
                    }
                finally:
                    self._close_quietly(page)

    def fetch_tweet_comments(self, tweet_url: str, limit: int = 15) -> dict[str, Any]:
        clean_url = validate_x_status_url(tweet_url)
        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason, "items": []}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "items": []}
            t0 = time.monotonic()
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    page.goto(clean_url, wait_until="domcontentloaded", timeout=25000)
                    _rand_sleep(3.5, 6.0)
                    flag, reason = self._detect_challenge(page)
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        return {"ok": False, "error": flag.lower(), "reason": reason, "items": []}
                    handle = self._detect_handle(page)
                    if handle:
                        self.session_state = "READY"
                        self.session_handle = handle
                    self._human_scroll(page, steps=2)
                    all_items = self._extract_articles(page, limit=limit + 1, parent_url=clean_url)
                    # Exclude the root tweet itself if present
                    root_id = clean_url.rstrip("/").split("/")[-1]
                    comments = [it for it in all_items if it.get("tweet_id") != root_id][:limit]
                    for it in comments:
                        it["kind"] = "comment"
                    self.last_action_utc = _utc_now()
                    self.last_action_kind = "fetch_tweet_comments"
                    return {
                        "ok": True,
                        "source_url": clean_url,
                        "elapsed_secs": round(time.monotonic() - t0, 1),
                        "items": comments,
                    }
                finally:
                    self._close_quietly(page)



    def search_niche_posts(
        self,
        query: str,
        mode: str = "top",
        limit: int = 12,
        niche_tag: str = "",
    ) -> dict[str, Any]:
        clean_q = (query or "").strip()
        if not clean_q or len(clean_q) > 260:
            raise ValueError("Search query must be 1 to 260 characters.")
        tab_param = "&f=live" if str(mode).lower() == "live" else ""
        search_url = f"https://x.com/search?q={urllib.parse.quote(clean_q)}&src=typed_query{tab_param}"

        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason, "items": []}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "items": []}
            t0 = time.monotonic()
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
                    _rand_sleep(3.8, 6.4)
                    flag, reason = self._detect_challenge(page)
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        return {"ok": False, "error": flag.lower(), "reason": reason, "items": []}
                    handle = self._detect_handle(page)
                    if handle:
                        self.session_state = "READY"
                        self.session_handle = handle
                    collected = {}
                    for _step in range(4):
                        for art in self._extract_articles(page, limit=limit + 10):
                            collected[art["external_id"]] = art
                        if len(collected) >= limit + 4:
                            break
                        self._human_scroll(page, steps=1)
                    raw_items = list(collected.values())
                    own = (self.session_handle or persona_handle(load_persona())).lower()
                    filtered = []
                    for it in raw_items:
                        if it.get("author_handle", "").lower() == own:
                            continue
                        if len(it.get("source_text", "")) < 25:
                            continue
                        it["kind"] = "scout"
                        it["niche_tag"] = niche_tag or clean_q[:48]
                        filtered.append(it)
                        if len(filtered) >= limit:
                            break
                    self.last_action_utc = _utc_now()
                    self.last_action_kind = "search_niche_posts"
                    return {
                        "ok": True,
                        "query": clean_q,
                        "mode": mode,
                        "niche_tag": niche_tag or clean_q[:48],
                        "elapsed_secs": round(time.monotonic() - t0, 1),
                        "items": filtered,
                    }
                finally:
                    self._close_quietly(page)



    def fetch_own_profile_posts(self, handle: str = "", limit: int = 20) -> dict[str, Any]:
        default_h = persona_handle(load_persona()).lstrip("@")
        clean_h = re.sub(r"[^A-Za-z0-9_]", "", (handle or default_h).lstrip("@")) or default_h
        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason, "items": []}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "items": []}
            t0 = time.monotonic()
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    page.goto(f"https://x.com/{clean_h}", wait_until="domcontentloaded", timeout=25000)
                    _rand_sleep(3.5, 5.5)
                    flag, reason = self._detect_challenge(page)
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        return {"ok": False, "error": flag.lower(), "reason": reason, "items": []}
                    collected = {}
                    for _ in range(4):
                        for art in self._extract_articles(page, limit=limit + 6):
                            if art.get("author_handle", "").lower() == f"@{clean_h.lower()}":
                                collected[art["source_url"]] = art
                        if len(collected) >= limit:
                            break
                        self._human_scroll(page, steps=1)
                    self.last_action_utc = _utc_now()
                    self.last_action_kind = "fetch_own_profile_posts"
                    return {
                        "ok": True,
                        "handle": f"@{clean_h}",
                        "elapsed_secs": round(time.monotonic() - t0, 1),
                        "items": list(collected.values())[:limit],
                    }
                finally:
                    self._close_quietly(page)

    def publish_single_post(
        self,
        text: str,
        reply_to_url: str | None = None,
        media_path: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Ship ONE single post or reply at true human typing pacing (never multi-hop)."""
        body = (text or "").strip()
        if not body:
            raise ValueError("Post text is empty.")
        clean_reply = validate_x_status_url(reply_to_url) if reply_to_url else None
        clean_media = validate_media_path(media_path)

        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable"}
            t0 = time.monotonic()
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(CDP_URL)
                page, _ = self._get_work_page(browser)
                try:
                    target = clean_reply or "https://x.com/compose/post"
                    page.goto(target, wait_until="domcontentloaded", timeout=25000)
                    # Natural reading pause before starting to type
                    _rand_sleep(3.5, 6.8)
                    flag, reason = self._detect_challenge(page)
                    if flag:
                        self.session_state = flag
                        self.circuit_reason = reason
                        return {"ok": False, "error": flag.lower(), "reason": reason}
                    handle = self._detect_handle(page)
                    if handle:
                        self.session_state = "READY"
                        self.session_handle = handle

                    scope = page
                    if not clean_reply:
                        dlg = page.locator('[aria-modal="true"][role="dialog"]').first
                        dlg.wait_for(state="visible", timeout=15000)
                        scope = dlg

                    composer = scope.locator('[data-testid="tweetTextarea_0"]').first
                    composer.wait_for(state="visible", timeout=15000)
                    composer.click()
                    _rand_sleep(0.5, 1.2)

                    # Short replies typed naturally; longer pre-written Studio drafts pasted like a real creator
                    if clean_reply is None and len(body) > 180:
                        self._human_paste_draft(page, body)
                    else:
                        self._human_type(page, body)

                    # Optional single 16:9 image or MP4 video attachment
                    if clean_media is not None:
                        file_input = scope.locator('input[data-testid="fileInput"]').first
                        file_input.set_input_files(str(clean_media))
                        _rand_sleep(2.2, 3.8)
                        if clean_media.suffix.lower() in ALLOWED_VIDEO_EXTS:
                            scope.locator('[data-testid="attachments"] video, [data-testid="attachments"] [data-testid="videoPlayer"]').first.wait_for(state="visible", timeout=45000)
                            post_btn = page.locator('[data-testid="tweetButtonInline"], [data-testid="tweetButton"]').first
                            for _vw in range(180):
                                try:
                                    disabled = post_btn.get_attribute("disabled")
                                    aria_dis = post_btn.get_attribute("aria-disabled")
                                    if disabled is None and aria_dis != "true":
                                        break
                                except Exception:
                                    pass
                                time.sleep(0.5)
                        else:
                            # Wait until attachment preview appears inside the active scope
                            scope.locator('[data-testid="attachments"] img').first.wait_for(state="visible", timeout=20000)

                    # Final human review glance before clicking Post
                    _rand_sleep(2.4, 4.8)

                    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    proof_path = PROOFS_DIR / f"proof-{ts_slug}.png"

                    if dry_run:
                        page.screenshot(path=str(proof_path))
                        self.last_action_utc = _utc_now()
                        self.last_action_kind = "publish_dry_run"
                        return {
                            "ok": True,
                            "dry_run": True,
                            "proof_screenshot": str(proof_path),
                            "elapsed_secs": round(time.monotonic() - t0, 1),
                        }

                    btn = page.locator('[data-testid="tweetButtonInline"], [data-testid="tweetButton"]').first
                    btn.wait_for(state="visible", timeout=10000)
                    btn.click()
                    _rand_sleep(4.2, 6.5)

                    # Try to read confirmation toast link to the live tweet
                    live_url = ""
                    try:
                        toast_link = page.locator('[data-testid="toast"] a[href*="/status/"]').first
                        if toast_link.is_visible(timeout=4000):
                            href = toast_link.get_attribute("href") or ""
                            if href.startswith("/"):
                                live_url = "https://x.com" + href.split("?")[0]
                    except Exception:
                        pass

                    page.screenshot(path=str(proof_path))
                    self.last_action_utc = _utc_now()
                    self.last_action_kind = "publish_live"
                    return {
                        "ok": True,
                        "dry_run": False,
                        "live_url": live_url,
                        "proof_screenshot": str(proof_path),
                        "handle": self.session_handle,
                        "elapsed_secs": round(time.monotonic() - t0, 1),
                    }
                finally:
                    self._close_quietly(page)


    def _open_reply_chain_page(self) -> tuple[Any, Callable[[], None]]:
        if self._page_session_factory is not None:
            page = self._page_session_factory()
            return page, (lambda: self._close_quietly(page))
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(CDP_URL)
        page, _ = self._get_work_page(browser)

        def _cleanup() -> None:
            self._close_quietly(page)
            try:
                pw.stop()
            except Exception:
                pass

        return page, _cleanup

    def _wait_for_media_and_post_enabled(
        self,
        page: Any,
        container: Any,
        *,
        expect_media: bool,
    ) -> tuple[bool, str]:
        deadline = time.monotonic() + self.media_ready_timeout_secs
        saw_media = not expect_media
        while time.monotonic() <= deadline:
            if expect_media:
                try:
                    cnt = container.locator('[data-testid="attachments"] img, [data-testid="attachments"] video').count()
                    if cnt >= 1:
                        saw_media = True
                except Exception:
                    pass
                try:
                    body = (page.locator("body").inner_text(timeout=1000) or "").lower()
                    if any(err in body for err in ("media could not be uploaded", "file is not supported", "video cannot be processed")):
                        return False, "media_rejected"
                except Exception:
                    pass
            try:
                post_btn = container.locator('[data-testid="tweetButton"]').first
                enabled = not post_btn.is_disabled(timeout=1000)
                if not enabled:
                    aria_dis = (post_btn.get_attribute("aria-disabled", timeout=1000) or "").lower()
                    enabled = aria_dis != "true"
            except Exception:
                enabled = False
            if saw_media and enabled:
                return True, "ok"
            self._sleep(0.5)
        return (False, "media_upload_timeout") if not saw_media else (False, "post_button_disabled_timeout")

    def _atomic_insert_text(self, page: Any, text: str) -> None:
        lines = (text or "").split("\n")
        for idx, line in enumerate(lines):
            if idx > 0:
                page.keyboard.press("Shift+Enter")
            if line:
                page.keyboard.insert_text(line)

    def _capture_verified_status_url(self, page: Any) -> str:
        try:
            toast_link = page.locator('[data-testid="toast"] a[href*="/status/"]').first
            if toast_link.is_visible(timeout=8000):
                href = toast_link.get_attribute("href") or ""
                candidate = ("https://x.com" + href.split("?")[0]) if href.startswith("/") else href.split("?")[0]
                return validate_x_status_url(candidate)
        except Exception:
            pass
        return ""

    def _publish_single_chain_hop(
        self,
        page: Any,
        *,
        text: str,
        media_path: Path | None,
        reply_to_url: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if reply_to_url:
            target = validate_x_status_url(reply_to_url)
            page.goto(target, wait_until="domcontentloaded", timeout=25000)
        else:
            page.goto("https://x.com/compose/post", wait_until="domcontentloaded", timeout=25000)
        self._sleep(0.05 if self._page_session_factory else random.SystemRandom().uniform(2.0, 3.6))

        flag, reason = self._detect_challenge(page)
        if flag:
            self.session_state = flag
            self.circuit_reason = reason
            return {"ok": False, "error": flag.lower(), "reason": reason, "circuit_tripped": True}

        if reply_to_url:
            reply_btn = page.locator('[data-testid="reply"]').first
            try:
                reply_btn.wait_for(state="visible", timeout=10000)
                reply_btn.click()
                self._sleep(0.02 if self._page_session_factory else 0.9)
            except Exception:
                return {"ok": False, "error": "reply_button_missing", "reason": "Reply control not found on parent post."}

        container = page.locator('[role="dialog"]').first
        try:
            container.wait_for(state="visible", timeout=8000)
        except Exception:
            container = page

        textarea = container.locator('[data-testid^="tweetTextarea_"]').first
        try:
            textarea.wait_for(state="visible", timeout=10000)
            textarea.click()
        except Exception:
            return {"ok": False, "error": "composer_missing", "reason": "Post textarea not found."}

        self._atomic_insert_text(page, text)

        if media_path is not None:
            file_inputs = container.locator('input[type="file"]')
            try:
                fi_count = file_inputs.count()
            except Exception:
                fi_count = 0
            if fi_count < 1:
                return {"ok": False, "error": "file_input_missing", "reason": "Media upload input not found."}
            file_inputs.nth(fi_count - 1).set_input_files(str(media_path))

        ready, ready_err = self._wait_for_media_and_post_enabled(
            page,
            container,
            expect_media=(media_path is not None),
        )
        if not ready:
            return {"ok": False, "error": ready_err, "reason": f"Composer not ready to publish: {ready_err}."}

        if dry_run:
            return {"ok": True, "dry_run": True, "live_url": "", "reply_to_url": reply_to_url}

        post_btn = container.locator('[data-testid="tweetButton"]').first
        post_btn.click()
        self._sleep(0.05 if self._page_session_factory else random.SystemRandom().uniform(4.5, 7.0))

        flag2, reason2 = self._detect_challenge(page)
        if flag2:
            self.session_state = flag2
            self.circuit_reason = reason2
            return {"ok": False, "error": flag2.lower(), "reason": reason2, "circuit_tripped": True}

        try:
            body = (page.locator("body").inner_text(timeout=1500) or "")[:2000].lower()
        except Exception:
            body = ""
        if "whoops" in body and "already said that" in body:
            return {"ok": False, "error": "duplicate_post_rejected", "reason": "Platform rejected duplicate post text."}
        if "character limit" in body or "too long" in body:
            return {"ok": False, "error": "length_rejected", "reason": "Platform rejected post length."}
        if "media could not be uploaded" in body or "cannot be processed" in body:
            return {"ok": False, "error": "media_rejected", "reason": "Platform rejected media attachment."}

        live_url = self._capture_verified_status_url(page)
        if not live_url:
            return {
                "ok": False,
                "error": "live_url_unverified",
                "reason": "Post submitted but live status URL could not be verified; stopped to avoid double-post.",
            }
        return {"ok": True, "dry_run": False, "live_url": live_url, "reply_to_url": reply_to_url}

    def publish_reply_chain(
        self,
        posts: list[dict[str, Any]],
        dry_run: bool = False,
        apply_hop_delays: bool = True,
    ) -> dict[str, Any]:
        """Sequential verified 1-by-1 reply-chain publisher (replaces multi-box Post all)."""
        if not isinstance(posts, list) or not posts or len(posts) > 12:
            return {
                "ok": False,
                "shipped_urls": [],
                "failed_at_index": 0,
                "error": "invalid_thread_length",
                "reason": "Thread must contain 1 to 12 posts.",
            }
        clean_posts: list[tuple[str, Path | None]] = []
        for idx, p_item in enumerate(posts):
            if not isinstance(p_item, dict):
                return {"ok": False, "shipped_urls": [], "failed_at_index": idx, "error": "invalid_post_entry", "reason": f"Post {idx + 1} must be an object."}
            body = str(p_item.get("text") or "").strip()
            if not body:
                return {"ok": False, "shipped_urls": [], "failed_at_index": idx, "error": "empty_post_text", "reason": f"Post {idx + 1} text is empty."}
            try:
                clean_media = validate_media_path(p_item.get("media_path") or None)
            except ValueError as exc:
                return {"ok": False, "shipped_urls": [], "failed_at_index": idx, "error": "invalid_media", "reason": str(exc)}
            clean_posts.append((body, clean_media))

        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "shipped_urls": [], "failed_at_index": 0, "error": "circuit_open", "reason": self.circuit_reason}
            if not self.ensure_browser():
                return {"ok": False, "shipped_urls": [], "failed_at_index": 0, "error": "chrome_unavailable", "reason": "Chrome CDP unavailable."}
            t0 = time.monotonic()
            shipped_urls: list[str] = []
            hop_receipts: list[dict[str, Any]] = []
            prev_url = ""
            prev_delay: int | None = None
            page, cleanup = self._open_reply_chain_page()
            try:
                for idx, (body, clean_media) in enumerate(clean_posts):
                    if idx > 0 and apply_hop_delays and not dry_run:
                        delay_s = int(self._hop_delay_fn(prev_delay))
                        prev_delay = delay_s
                        self._sleep(delay_s)
                    hop = self._publish_single_chain_hop(
                        page,
                        text=body,
                        media_path=clean_media,
                        reply_to_url=prev_url,
                        dry_run=dry_run,
                    )
                    if not hop.get("ok"):
                        self.last_action_utc = _utc_now()
                        self.last_action_kind = "publish_reply_chain_stopped"
                        return {
                            "ok": False,
                            "dry_run": dry_run,
                            "mode": "sequential_reply_chain",
                            "shipped_urls": shipped_urls,
                            "hop_receipts": hop_receipts,
                            "failed_at_index": idx,
                            "error": str(hop.get("error") or "publish_failed"),
                            "reason": str(hop.get("reason") or "Stopped safely."),
                            "circuit_tripped": bool(hop.get("circuit_tripped", False)),
                            "elapsed_secs": round(time.monotonic() - t0, 1),
                        }
                    live_url = str(hop.get("live_url") or "")
                    if not dry_run:
                        shipped_urls.append(live_url)
                        prev_url = live_url
                    hop_receipts.append({
                        "index": idx,
                        "reply_to_url": hop.get("reply_to_url") or "",
                        "live_url": live_url,
                        "has_media": clean_media is not None,
                    })
                self.last_action_utc = _utc_now()
                self.last_action_kind = "publish_reply_chain_dry_run" if dry_run else "publish_reply_chain_live"
                return {
                    "ok": True,
                    "dry_run": dry_run,
                    "mode": "sequential_reply_chain",
                    "post_count": len(clean_posts),
                    "shipped_urls": shipped_urls,
                    "live_url": shipped_urls[0] if shipped_urls else "",
                    "hop_receipts": hop_receipts,
                    "failed_at_index": None,
                    "error": "",
                    "reason": "",
                    "handle": self.session_handle,
                    "elapsed_secs": round(time.monotonic() - t0, 1),
                }
            finally:
                cleanup()

    def publish_thread(
        self,
        posts: list[dict[str, Any]],
        dry_run: bool = False,
        apply_hop_delays: bool = True,
    ) -> dict[str, Any]:
        """Delegate thread publishing to the sequential verified 1-by-1 reply-chain publisher."""
        return self.publish_reply_chain(posts, dry_run=dry_run, apply_hop_delays=apply_hop_delays)
