"""Lazy-Playwright X Chrome driver with sequential verified reply-chain publishing."""

from __future__ import annotations

import os
import random
import re
import shutil
import stat
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..core.shaker import next_post_delta_secs

ALLOWED_MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov"})
MAX_MEDIA_BYTES = 512 * 1024 * 1024
ALLOWED_X_HOSTS = frozenset({"x.com", "www.x.com", "twitter.com", "www.twitter.com"})
X_STATUS_PATH_RE = re.compile(r"^/([A-Za-z0-9_]{1,15})/status/([0-9]{1,25})(?:/.*)?$")
X_HANDLE_RE = re.compile(r"^@?[A-Za-z0-9_]{1,15}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rand_sleep(lo: float, hi: float) -> None:
    rng = random.SystemRandom()
    time.sleep(rng.uniform(lo, hi))


def _lazy_sync_playwright() -> Any:
    """Import playwright.sync_api lazily so importing cavalier.bridge never requires it."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "playwright is not installed; install optional extra 'browser' (pip install 'cavalier-nod[browser]')."
        ) from exc
    return sync_playwright


def validate_x_status_url(url: str) -> tuple[bool, str]:
    """Validate strict https://x.com/<handle>/status/<id> URLs."""
    raw = (url or "").strip()
    if not raw:
        return False, "empty_url"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme != "https":
        return False, "https_required"
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_X_HOSTS:
        return False, "invalid_x_host"
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        return False, "unexpected_url_component"
    match = X_STATUS_PATH_RE.match(parsed.path or "")
    if not match:
        return False, "invalid_status_path"
    canonical = f"https://x.com/{match.group(1)}/status/{match.group(2)}"
    return True, canonical


def validate_media_path(media_path: str | Path | None, media_dir: Path | None) -> tuple[bool, Path | str]:
    """Verify media attachment is a contained regular file (no escaping symlinks)."""
    if not media_path:
        return False, "empty_media_path"
    if media_dir is None:
        return False, "media_dir_unconfigured"
    try:
        root = media_dir.resolve()
        candidate = Path(media_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        # Reject direct symlinks at the leaf before resolving.
        st_leaf = os.lstat(candidate)
        if stat.S_ISLNK(st_leaf.st_mode):
            return False, "symlink_rejected"
        if not stat.S_ISREG(st_leaf.st_mode):
            return False, "not_regular_file"
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            return False, "path_outside_media_dir"
        if resolved.suffix.lower() not in ALLOWED_MEDIA_EXTS:
            return False, "unsupported_media_extension"
        if st_leaf.st_size <= 0 or st_leaf.st_size > MAX_MEDIA_BYTES:
            return False, "invalid_media_size"
        return True, resolved
    except OSError:
        return False, "media_unreadable"


def _atomic_insert_text(page: Any, text: str) -> None:
    """Insert exact approved copy atomically via insert_text (no char-by-char corruption)."""
    lines = (text or "").split("\n")
    for idx, line in enumerate(lines):
        if idx > 0:
            page.keyboard.press("Shift+Enter")
        if line:
            page.keyboard.insert_text(line)


class ChromeXDriver:
    """Thread-safe CDP Chrome controller for read-only X fetches and sequential reply-chains."""

    def __init__(
        self,
        *,
        profile_dir: Path,
        media_dir: Path,
        proofs_dir: Path,
        display: str = ":99",
        cdp_port: int = 9222,
        chrome_bin: str = "google-chrome",
        xvfb_bin: str = "Xvfb",
        media_ready_timeout_secs: float = 90.0,
        sleep_fn: Callable[[float], None] | None = None,
        hop_delay_fn: Callable[[int | None], int] | None = None,
        page_session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self.media_dir = Path(media_dir)
        self.proofs_dir = Path(proofs_dir)
        self.display = display
        self.cdp_port = int(cdp_port)
        self.cdp_url = f"http://127.0.0.1:{self.cdp_port}"
        self.chrome_bin = chrome_bin
        self.xvfb_bin = xvfb_bin
        self.media_ready_timeout_secs = max(1.0, float(media_ready_timeout_secs))
        self._sleep = sleep_fn or time.sleep
        self._hop_delay_fn = hop_delay_fn or (lambda prev: next_post_delta_secs(previous_delta=prev))
        self._page_session_factory = page_session_factory

        self._lock = threading.Lock()
        self._xvfb_proc: subprocess.Popen[Any] | None = None
        self._chrome_proc: subprocess.Popen[Any] | None = None

        self.session_state = "UNCHECKED"
        self.session_handle = ""
        self.circuit_reason = ""
        self.last_check_utc = ""
        self.last_action_utc = ""
        self.last_action_kind = ""

    def _cdp_alive(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.cdp_url}/json/version", timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _ensure_xvfb(self) -> None:
        lock_file = Path(f"/tmp/.X{self.display.lstrip(':')}-lock")
        if lock_file.exists():
            try:
                pid = int(lock_file.read_text(encoding="utf-8").strip())
                os.kill(pid, 0)
                return
            except Exception:
                pass
        bin_path = shutil.which(self.xvfb_bin) or self.xvfb_bin
        self._xvfb_proc = subprocess.Popen(
            [bin_path, self.display, "-screen", "0", "1440x900x24", "-nolisten", "tcp", "-ac"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(25):
            if lock_file.exists():
                self._sleep(0.25)
                return
            self._sleep(0.1)

    def ensure_browser(self) -> bool:
        if self._page_session_factory is not None:
            return True
        self._ensure_xvfb()
        if self._cdp_alive():
            return True
        chrome = shutil.which(self.chrome_bin) or self.chrome_bin
        env = os.environ.copy()
        env["DISPLAY"] = self.display
        args = [
            chrome,
            f"--user-data-dir={self.profile_dir}",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={self.cdp_port}",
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
            self._sleep(0.2)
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
            "display": self.display,
            "cdp_alive": self._cdp_alive(),
            "profile_dir": str(self.profile_dir),
            "session_state": self.session_state,
            "session_handle": self.session_handle,
            "circuit_reason": self.circuit_reason,
            "last_check_utc": self.last_check_utc,
            "last_action_utc": self.last_action_utc,
            "last_action_kind": self.last_action_kind,
        }

    def _detect_challenge(self, page: Any) -> tuple[str | None, str]:
        url = (getattr(page, "url", "") or "").lower()
        if any(tok in url for tok in ("/i/flow/login", "/login", "x.com/i/flow/signup")):
            return "LOGIN_REQUIRED", "Login screen detected. Complete one-time manual sign-in."
        if any(tok in url for tok in ("/account/access", "arkose", "challenge")):
            return "CIRCUIT_OPEN", f"Security challenge detected at {page.url}. Paused safely."
        try:
            body_text = (page.locator("body").inner_text(timeout=3000) or "")[:2000].lower()
        except Exception:
            body_text = ""
        if "rate limit exceeded" in body_text or "too many requests" in body_text:
            return "CIRCUIT_OPEN", "Rate-limit banner detected. Circuit breaker engaged."
        if "suspicious login" in body_text or "verify your identity" in body_text or "are you a robot" in body_text:
            return "CIRCUIT_OPEN", "Verification prompt detected. Circuit breaker engaged."
        if ("sign in to x" in body_text or "happening now" in body_text) and "sign in" in body_text and "create account" in body_text:
            return "LOGIN_REQUIRED", "Browser profile is not signed into X."
        return None, ""

    def _detect_handle(self, page: Any) -> str:
        try:
            href = page.locator('a[data-testid="AppTabBar_Profile_Link"]').first.get_attribute("href", timeout=3500)
            if href and href.startswith("/") and len(href) > 1:
                return "@" + href.strip("/").split("/")[0]
        except Exception:
            pass
        return ""

    def _close_quietly(self, page: Any) -> None:
        try:
            page.goto("about:blank", wait_until="domcontentloaded", timeout=5000)
        except Exception:
            pass
        try:
            page.close()
        except Exception:
            pass

    def _open_page(self) -> tuple[Any, Callable[[], None]]:
        """Return (page, cleanup_cb) using injected factory or lazy Playwright CDP."""
        if self._page_session_factory is not None:
            page = self._page_session_factory()
            return page, (lambda: self._close_quietly(page))

        sync_playwright = _lazy_sync_playwright()
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(self.cdp_url)
        contexts = browser.contexts
        ctx = contexts[0] if contexts else browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()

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
        """Poll until attached media preview finishes uploading and Post button is enabled."""
        deadline = time.monotonic() + self.media_ready_timeout_secs
        saw_media = not expect_media
        while time.monotonic() <= deadline:
            if expect_media:
                try:
                    media_count = container.locator('[data-testid="attachments"] img, [data-testid="attachments"] video').count()
                    if media_count >= 1:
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

        if not saw_media:
            return False, "media_upload_timeout"
        return False, "post_button_disabled_timeout"

    def _capture_live_status_url(self, page: Any) -> str:
        """Read and verify the newly published status URL from toast notification."""
        try:
            toast_link = page.locator('[data-testid="toast"] a[href*="/status/"]').first
            if toast_link.is_visible(timeout=8000):
                href = toast_link.get_attribute("href") or ""
                if href.startswith("/"):
                    candidate = "https://x.com" + href.split("?")[0]
                else:
                    candidate = href.split("?")[0]
                ok, canonical = validate_x_status_url(candidate)
                if ok:
                    return canonical
        except Exception:
            pass
        return ""

    def _check_post_error_banner(self, page: Any) -> tuple[str | None, str]:
        try:
            body = (page.locator("body").inner_text(timeout=1500) or "")[:2000].lower()
        except Exception:
            return None, ""
        if "whoops" in body and "already said that" in body:
            return "duplicate_post_rejected", "Platform rejected duplicate post text."
        if "character limit" in body or "too long" in body:
            return "length_rejected", "Platform rejected post length."
        if "media could not be uploaded" in body or "cannot be processed" in body:
            return "media_rejected", "Platform rejected media attachment."
        return None, ""

    def _publish_single_hop(
        self,
        page: Any,
        *,
        text: str,
        media_path: Path | None,
        reply_to_url: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Publish exactly one post or reply to a verified URL, never rewording text."""
        if reply_to_url:
            ok_u, target_url = validate_x_status_url(reply_to_url)
            if not ok_u:
                return {"ok": False, "error": "invalid_parent_url", "reason": target_url}
            page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            self._sleep(0.05 if self._page_session_factory else random.SystemRandom().uniform(2.0, 3.6))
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

        # Exact approved copy inserted atomically (never char-by-char typing, never reworded).
        _atomic_insert_text(page, text)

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

        err_code, err_reason = self._check_post_error_banner(page)
        if err_code:
            return {"ok": False, "error": err_code, "reason": err_reason}

        live_url = self._capture_live_status_url(page)
        if not live_url:
            return {
                "ok": False,
                "error": "live_url_unverified",
                "reason": "Post submitted but live status URL could not be verified; stopped to avoid double-post.",
            }
        return {"ok": True, "dry_run": False, "live_url": live_url, "reply_to_url": reply_to_url}

    def publish_thread(
        self,
        posts: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        apply_hop_delays: bool = True,
    ) -> dict[str, Any]:
        """Sequential verified reply-chain publisher (1-by-1, never multi-box Post all).

        Hop 1 publishes as root post and captures its verified live URL.
        Hop k (2..N) navigates to hop k-1's verified URL, inserts exact approved text
        atomically, waits for media upload readiness and Post button enabled, posts reply k,
        verifies live URL k, and sleeps a non-uniform human delta before hop k+1.
        Stops immediately on any failure without rewording or double-posting.
        """
        if not isinstance(posts, list) or not posts:
            return {
                "ok": False,
                "shipped_urls": [],
                "failed_at_index": 0,
                "error": "empty_thread",
                "reason": "At least one post is required.",
            }

        clean_posts: list[tuple[str, Path | None]] = []
        for idx, item in enumerate(posts):
            if not isinstance(item, dict):
                return {
                    "ok": False,
                    "shipped_urls": [],
                    "failed_at_index": idx,
                    "error": "invalid_post_entry",
                    "reason": f"Post entry {idx} must be an object.",
                }
            text = str(item.get("text") or "")
            if not text.strip():
                return {
                    "ok": False,
                    "shipped_urls": [],
                    "failed_at_index": idx,
                    "error": "empty_post_text",
                    "reason": f"Post entry {idx} has empty text.",
                }
            media_raw = str(item.get("media_path") or "").strip()
            media_obj: Path | None = None
            if media_raw:
                ok_m, res_m = validate_media_path(media_raw, self.media_dir)
                if not ok_m:
                    return {
                        "ok": False,
                        "shipped_urls": [],
                        "failed_at_index": idx,
                        "error": str(res_m),
                        "reason": f"Invalid media on post {idx}: {res_m}.",
                    }
                media_obj = res_m if isinstance(res_m, Path) else Path(res_m)
            clean_posts.append((text, media_obj))

        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {
                    "ok": False,
                    "shipped_urls": [],
                    "failed_at_index": 0,
                    "error": "circuit_open",
                    "reason": self.circuit_reason or "Circuit breaker is open.",
                }
            if not self.ensure_browser():
                return {
                    "ok": False,
                    "shipped_urls": [],
                    "failed_at_index": 0,
                    "error": "chrome_unavailable",
                    "reason": "Chrome CDP endpoint unavailable.",
                }

            shipped_urls: list[str] = []
            hop_receipts: list[dict[str, Any]] = []
            prev_url = ""
            prev_delay: int | None = None
            page, cleanup = self._open_page()
            try:
                for idx, (text, media_obj) in enumerate(clean_posts):
                    if idx > 0 and apply_hop_delays and not dry_run:
                        delay_s = int(self._hop_delay_fn(prev_delay))
                        prev_delay = delay_s
                        self._sleep(delay_s)

                    hop = self._publish_single_hop(
                        page,
                        text=text,
                        media_path=media_obj,
                        reply_to_url=prev_url,
                        dry_run=dry_run,
                    )
                    if not hop.get("ok"):
                        self.last_action_utc = _utc_now()
                        self.last_action_kind = "publish_thread_stopped"
                        return {
                            "ok": False,
                            "dry_run": dry_run,
                            "shipped_urls": shipped_urls,
                            "hop_receipts": hop_receipts,
                            "failed_at_index": idx,
                            "error": str(hop.get("error") or "publish_failed"),
                            "reason": str(hop.get("reason") or "Stopped safely."),
                            "circuit_tripped": bool(hop.get("circuit_tripped", False)),
                        }

                    live_url = str(hop.get("live_url") or "")
                    if not dry_run:
                        shipped_urls.append(live_url)
                        prev_url = live_url
                    hop_receipts.append({
                        "index": idx,
                        "reply_to_url": hop.get("reply_to_url") or "",
                        "live_url": live_url,
                        "has_media": media_obj is not None,
                    })

                self.last_action_utc = _utc_now()
                self.last_action_kind = "publish_thread_dry_run" if dry_run else "publish_thread_live"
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
                }
            finally:
                cleanup()

    def publish_reply(
        self,
        parent_url: str,
        text: str,
        *,
        media_path: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Publish a single verified reply to a validated X status URL."""
        ok_u, target_url = validate_x_status_url(parent_url)
        if not ok_u:
            return {"ok": False, "error": "invalid_parent_url", "reason": target_url}
        if not (text or "").strip():
            return {"ok": False, "error": "empty_reply_text", "reason": "Reply text cannot be empty."}
        media_obj: Path | None = None
        if media_path:
            ok_m, res_m = validate_media_path(media_path, self.media_dir)
            if not ok_m:
                return {"ok": False, "error": str(res_m), "reason": f"Invalid media: {res_m}."}
            media_obj = res_m if isinstance(res_m, Path) else Path(res_m)

        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "reason": "Chrome CDP unavailable."}
            page, cleanup = self._open_page()
            try:
                res = self._publish_single_hop(
                    page,
                    text=text,
                    media_path=media_obj,
                    reply_to_url=target_url,
                    dry_run=dry_run,
                )
                self.last_action_utc = _utc_now()
                self.last_action_kind = "publish_reply_dry_run" if dry_run else "publish_reply_live"
                return res
            finally:
                cleanup()

    def check_session(self) -> dict[str, Any]:
        with self._lock:
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "session_state": self.session_state}
            page, cleanup = self._open_page()
            try:
                page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=25000)
                self._sleep(0.05 if self._page_session_factory else 3.2)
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
                self.circuit_reason = "Profile link not visible; sign into X once."
                return {"ok": False, "session_state": "LOGIN_REQUIRED", "reason": self.circuit_reason}
            finally:
                cleanup()

    def fetch_mentions(self, limit: int = 12) -> dict[str, Any]:
        return self._fetch_list("https://x.com/notifications/mentions", limit=limit, kind="mentions")

    def fetch_tweet_comments(self, tweet_url: str, limit: int = 12) -> dict[str, Any]:
        ok, canonical = validate_x_status_url(tweet_url)
        if not ok:
            return {"ok": False, "error": "invalid_tweet_url", "reason": canonical, "items": []}
        return self._fetch_list(canonical, limit=limit, kind="tweet_comments", parent_url=canonical)

    def search_niche(self, query: str, mode: str = "live", limit: int = 10, niche_tag: str = "") -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "empty_query", "items": []}
        f_mode = "live" if mode == "live" else "top"
        url = f"https://x.com/search?q={urllib.parse.quote(q)}&src=typed_query&f={f_mode}"
        res = self._fetch_list(url, limit=limit, kind="search")
        for it in res.get("items") or []:
            it["niche_tag"] = niche_tag
        return res

    def _fetch_list(self, url: str, *, limit: int = 12, kind: str = "fetch", parent_url: str = "") -> dict[str, Any]:
        with self._lock:
            if self.session_state == "CIRCUIT_OPEN":
                return {"ok": False, "error": "circuit_open", "reason": self.circuit_reason, "items": []}
            if not self.ensure_browser():
                return {"ok": False, "error": "chrome_unavailable", "items": []}
            page, cleanup = self._open_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                self._sleep(0.05 if self._page_session_factory else 3.2)
                flag, reason = self._detect_challenge(page)
                if flag:
                    self.session_state = flag
                    self.circuit_reason = reason
                    return {"ok": False, "error": flag.lower(), "reason": reason, "items": []}
                handle = self._detect_handle(page)
                if handle:
                    self.session_state = "READY"
                    self.session_handle = handle
                js = """
                (lim) => {
                  const out = [];
                  const seen = new Set();
                  for (const art of document.querySelectorAll('article[data-testid="tweet"]')) {
                    if (out.length >= lim) break;
                    const t = art.querySelector('time');
                    const a = t ? t.closest('a') : null;
                    const href = a ? a.getAttribute('href') : '';
                    const m = href && href.match(/^\\/([^/]+)\\/status\\/([0-9]+)/);
                    if (!m || seen.has(m[2])) continue;
                    seen.add(m[2]);
                    const te = art.querySelector('[data-testid="tweetText"]');
                    const text = te ? te.innerText.trim() : '';
                    if (!text) continue;
                    out.push({
                      external_id: 'x:' + m[2],
                      author_handle: '@' + m[1],
                      source_text: text.slice(0, 1400),
                      source_url: 'https://x.com' + href.split('?')[0],
                      source_created_at: t ? (t.getAttribute('datetime') || '') : '',
                      platform: 'x',
                    });
                  }
                  return out;
                }
                """
                items = page.evaluate(js, max(1, min(30, int(limit)))) or []
                for it in items:
                    it["parent_url"] = parent_url
                self.last_action_utc = _utc_now()
                self.last_action_kind = kind
                return {"ok": True, "items": items, "handle": self.session_handle}
            finally:
                cleanup()
