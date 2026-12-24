"""X Reply Playbook Engine (v43 REQ-33).

Read-only parser for the gavin-reply-playbook skill bundle (TOPICS.md, RECEIPTS.md, LOG.csv,
FINDING-TARGETS.md, VOICE.md). Results are cached in memory and only re-parsed when a source
file's mtime or size changes. Nothing here writes to disk, posts, likes, or queues anything; the
playbook is advisory context for the operator's own drafting and approval clicks.

The service runs with ProtectSystem=strict / ProtectHome=read-only, so every read is wrapped and a
missing directory or file simply yields an empty, honest payload (loaded=False).
"""

from __future__ import annotations

import csv
import io
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .integrations import _scrub_text

PLAYBOOK_DIR = Path(os.environ.get("CAVALIER_PLAYBOOK_DIR", os.environ.get("CAVALIER_PLAYBOOK_DIR", "data/playbook")))
SOURCE_FILES = ("TOPICS.md", "RECEIPTS.md", "LOG.csv", "FINDING-TARGETS.md", "VOICE.md")
LINK_DROP_CAP = 3
MAX_FILE_BYTES = 512 * 1024

VOICE_RULES = [
    "No em dashes or en dashes. Plain commas, colons, or a hyphen.",
    "One reply, one link. A second project can be named in the text only.",
    "When asked to add a line, add only that line. Never swap the link.",
    "Cap link drops at 2 to 3 per debate. Hold the rest for another day.",
    "No AI-polish words (delve, leverage, utilize, robust, seamless, game-changer).",
    "Lead with their point, lived experience next, product last or not at all.",
    "Return to curated repeat-target bigger accounts with a specific question or measured detail; never spam the same thread.",
    "Only claim numbers that are in the receipts. No borrowed tok/s.",
]

GROWTH_SPY_RULES = [
    "Maintain a curated repeat-target roster of bigger niche accounts (@peer_example, @thdxr, @TheAhmadOsman, @VadimStrizheus, @sharbel) to return to when you have a specific question, measured detail, or sharp line; still never spam the same thread or drop consecutive generic/link-only replies.",
    "Ask a specific question or add a measured detail; skip generic praise (great post, let's go, congrats, rank #1) and emoji-only replies.",
    "Keep going through quiet days; early median is 0 to 1 likes.",
    "Originals must lead with a real number from your own rig (not a tip list), paired with a benchmark chart when appropriate.",
    "Do not chase every new tool; if covering a rising one, own one specific tip from your own rig.",
]

DEFAULT_REPEAT_TARGETS = [
    "@peer_example",
    "@thdxr",
    "@TheAhmadOsman",
    "@VadimStrizheus",
    "@sharbel",
]


def normalize_repeat_targets(raw: Any) -> list[str]:
    items = raw if isinstance(raw, (list, tuple, set)) else []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        s = str(item or "").strip()
        s = re.sub(r"^https?://(?:x|twitter)\.com/", "", s, flags=re.IGNORECASE).split("/")[0].lstrip("@")
        s = re.sub(r"[^A-Za-z0-9_]", "", s)[:30]
        if not s:
            continue
        low = s.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append("@" + s)
    return out or list(DEFAULT_REPEAT_TARGETS)

_HANDLE_RE = re.compile(r"@([A-Za-z0-9_]{1,30})")
_STATUS_ID_RE = re.compile(r"/status/(\d{6,25})")
_ROOT_RE = re.compile(r"\[(\d{6,25})\]\((https://x\.com/[A-Za-z0-9_]+/status/\d{6,25})\)")
_DATE_RE = re.compile(r"\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{4})\b")
_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
_CAVEAT_RE = re.compile(r"\b(?:do not|don't|did not|not a|is a forecast|forecast, not|never)\b", re.IGNORECASE)
_LOG_FIELDS = ("date_nst", "author", "target_url", "linked_post_url", "status", "posted_reply_id", "final_text", "notes")

_lock = threading.Lock()
_cache: dict[str, Any] = {"sig": None, "dir": None, "data": None}


def reset_cache() -> None:
    with _lock:
        _cache.update({"sig": None, "dir": None, "data": None})


def clean(text: Any, max_len: int = 600) -> str:
    """Public-safe text: no typographic dashes, no markdown emphasis, no IPs or token-ish strings."""
    s = str(text or "")
    s = s.replace("\u2014", ", ").replace("\u2013", "-")
    s = s.replace("**", "").replace("`", "")
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    from ..core.config import banned_terms_regex, load_persona
    s = banned_terms_regex(load_persona()).sub("[banned phrase]", s)
    return _scrub_text(s, max_len) or ""


def _read(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(MAX_FILE_BYTES)
    except OSError:
        return ""


def _signature(root: Path) -> tuple:
    sig = []
    for name in SOURCE_FILES:
        try:
            st = (root / name).stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, 0, 0))
    return tuple(sig)


def _section(md: str, heading: str) -> str:
    """Body of a '## heading' section (case-insensitive prefix match), up to the next '## '."""
    m = re.search(r"^##\s+" + re.escape(heading) + r"[^\n]*\n(.*?)(?=^##\s|\Z)", md, re.IGNORECASE | re.MULTILINE | re.DOTALL)
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# RECEIPTS.md
# ---------------------------------------------------------------------------
def parse_receipts(md: str) -> tuple[list[dict[str, Any]], list[str], str]:
    """Return (receipts, global_do_not_claim, bundle_date_text)."""
    if not md.strip():
        return [], [], ""
    parts = re.split(r"^##\s+", md, flags=re.MULTILINE)
    intro = parts[0]
    bundle_date = ""
    dm = _DATE_RE.search(intro)
    if dm:
        bundle_date = f"{dm.group(1)} {dm.group(2)} {dm.group(3)}"
    global_dnc = [clean(s, 240) for s in re.split(r"(?<=[.)])\s+", intro.replace("\n", " ")) if _CAVEAT_RE.search(s) and len(s) > 12]

    receipts: list[dict[str, Any]] = []
    for chunk in parts[1:]:
        lines = chunk.split("\n")
        title = clean(lines[0], 120)
        body = "\n".join(lines[1:])
        root = _ROOT_RE.search(body)
        if not title or not root:
            continue
        post_id, url = root.group(1), root.group(2)
        pm = re.search(r"^Posted:\s*(.+?)\s*$", body, re.MULTILINE)
        posted_at = clean(pm.group(1), 80) if pm else ""

        summary = ""
        bullets: list[str] = []
        caveats: list[str] = []
        do_not_claim: list[str] = []
        current_group = ""
        table_rows: list[list[str]] = []
        for raw in body.split("\n"):
            ln = raw.strip()
            if not ln or ln == "---" or ln.startswith(("Root:", "Posted:")):
                continue
            if ln.startswith("**") and ln.endswith(("**", ":**")):
                current_group = ln.strip("*").rstrip(":").strip()
                continue
            if ln.startswith("|"):
                cells = [c.strip() for c in ln.strip("|").split("|")]
                if cells and not all(set(c) <= set("-: ") for c in cells):
                    table_rows.append([clean(c, 60) for c in cells])
                continue
            if ln.startswith("- "):
                item = clean(ln[2:], 240)
                grp = current_group.lower()
                if "caveat" in grp:
                    caveats.append(item)
                elif "setup" in grp or "architecture" in grp:
                    continue
                else:
                    bullets.append(item)
                continue
            if not summary and not ln.startswith(("**", "|", "#")):
                summary = clean(ln, 320)
                continue
            for sent in re.split(r"(?<=[.])\s+", ln):
                if _CAVEAT_RE.search(sent):
                    do_not_claim.append(clean(sent, 240))

        if table_rows and len(table_rows) >= 2:
            header, rows = table_rows[0], table_rows[1:]
            lead = rows[0]
            if len(header) >= 2 and len(lead) >= 2:
                bullets.insert(0, f"{lead[0]}: {header[1]} {lead[1]}" + (f", {header[2]} {lead[2]}" if len(header) > 2 and len(lead) > 2 else ""))
        receipts.append({
            "id": post_id,
            "title": title,
            "post_id": post_id,
            "url": url,
            "posted_at": posted_at,
            "summary": summary,
            "bullets": bullets[:10],
            "caveats": caveats[:6],
            "do_not_claim": do_not_claim[:6],
        })
    return receipts, global_dnc[:4], bundle_date


# ---------------------------------------------------------------------------
# TOPICS.md
# ---------------------------------------------------------------------------
def parse_topic_skips(md: str) -> list[str]:
    sec = _section(md, "Quick author memory")
    if not sec:
        return []
    # The first paragraph is the skip list; the later paragraphs are thread-continuation notes.
    para = sec.strip().split("\n\n")[0]
    return [h.lower() for h in _HANDLE_RE.findall(para)]


def parse_topic_lanes(md: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"yes": [], "no": []}
    for key, head in (("yes", "Yes"), ("no", "No")):
        for ln in _section(md, head).split("\n"):
            m = re.match(r"^-\s+\*\*(.+?)\*\*", ln.strip())
            if m:
                out[key].append(clean(m.group(1).rstrip("."), 80))
    return out


# ---------------------------------------------------------------------------
# LOG.csv
# ---------------------------------------------------------------------------
def parse_log(text: str) -> list[dict[str, str]]:
    if not text.strip():
        return []
    rows: list[dict[str, str]] = []
    try:
        reader = csv.DictReader(io.StringIO(text))
        for r in reader:
            if not isinstance(r, dict):
                continue
            row = {k: str(r.get(k) or "").strip() for k in _LOG_FIELDS}
            row["author"] = row["author"].lstrip("@")
            row["status"] = row["status"].lower()
            if not row["author"]:
                continue
            for k in ("target_url", "linked_post_url"):
                if row[k] and not row[k].startswith("https://x.com/"):
                    row[k] = ""
            row["posted_reply_id"] = re.sub(r"\D", "", row["posted_reply_id"])[:25]
            row["final_text"] = clean(row["final_text"].replace("\r", ""), 1200)
            row["notes"] = clean(row["notes"], 400)
            row["date_nst"] = clean(row["date_nst"], 40)
            row["author"] = re.sub(r"[^A-Za-z0-9_]", "", row["author"])[:30]
            rows.append(row)
    except csv.Error:
        return rows
    return rows


def _date_key(d: str) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2})", d or "")
    return m.group(1) if m else ""


def build_playbook(root: Path | None = None) -> dict[str, Any]:
    root = Path(root) if root is not None else PLAYBOOK_DIR
    texts = {name: _read(root / name) for name in SOURCE_FILES}
    loaded = bool(texts["RECEIPTS.md"] or texts["TOPICS.md"] or texts["LOG.csv"])

    receipts, global_dnc, bundle_date = parse_receipts(texts["RECEIPTS.md"])
    receipt_by_id = {r["post_id"]: r for r in receipts}
    log_entries = parse_log(texts["LOG.csv"])
    topic_skips = parse_topic_skips(texts["TOPICS.md"])

    counts = {"posted": 0, "held": 0, "passed": 0}
    drops: dict[str, int] = {}
    history: dict[str, dict[str, str]] = {}
    rank = {"posted": 3, "held": 2, "passed": 1}
    for row in log_entries:
        st = row["status"]
        if st in counts:
            counts[st] += 1
        if st == "posted" and row["linked_post_url"]:
            drops[row["linked_post_url"]] = drops.get(row["linked_post_url"], 0) + 1
        h = row["author"].lower()
        prev = history.get(h)
        if prev is None or rank.get(st, 0) >= rank.get(prev["status"], 0):
            history[h] = {
                "status": st or "logged",
                "date": row["date_nst"],
                "target_url": row["target_url"],
                "notes": row["notes"][:240],
            }

    for h in topic_skips:
        if h not in history:
            history[h] = {"status": "skip_list", "date": bundle_date, "target_url": "", "notes": "On the skip list in TOPICS.md (already cold-replied or passed)."}

    skip_authors = sorted({*topic_skips, *(r["author"].lower() for r in log_entries if r["status"] == "posted")})

    link_drop_counts: dict[str, dict[str, Any]] = {}
    for url, n in sorted(drops.items(), key=lambda kv: -kv[1]):
        sid = _STATUS_ID_RE.search(url)
        rec = receipt_by_id.get(sid.group(1)) if sid else None
        link_drop_counts[url] = {
            "count": n,
            "cap": LINK_DROP_CAP,
            "at_cap": n >= LINK_DROP_CAP,
            "title": rec["title"] if rec else "",
        }

    if not bundle_date:
        dates = sorted({_date_key(r["date_nst"]) for r in log_entries if _date_key(r["date_nst"])})
        bundle_date = dates[-1] if dates else ""
    mtimes = []
    for name in SOURCE_FILES:
        try:
            mtimes.append((root / name).stat().st_mtime)
        except OSError:
            pass
    updated = datetime.fromtimestamp(max(mtimes), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if mtimes else ""

    return {
        "loaded": loaded,
        "bundle_date": bundle_date,
        "updated_at": updated,
        "sources": {name: bool(texts[name]) for name in SOURCE_FILES},
        "receipts": receipts,
        "do_not_claim": global_dnc,
        "skip_authors": skip_authors,
        "author_history": dict(sorted(history.items())),
        "log_entries": log_entries,
        "counts": counts,
        "link_drop_counts": link_drop_counts,
        "link_drop_cap": LINK_DROP_CAP,
        "lanes": parse_topic_lanes(texts["TOPICS.md"]),
        "voice_rules": list(VOICE_RULES),
        "growth_spy_rules": list(GROWTH_SPY_RULES),
        "repeat_targets": list(DEFAULT_REPEAT_TARGETS),
        "repeat_target_handles": [h.lstrip("@").lower() for h in DEFAULT_REPEAT_TARGETS],
    }


def get_playbook(root: Path | None = None, refresh: bool = False) -> dict[str, Any]:
    """Cached playbook. Re-parses only when a source file's mtime/size changed (or refresh)."""
    root = Path(root) if root is not None else PLAYBOOK_DIR
    sig = _signature(root)
    with _lock:
        if not refresh and _cache["data"] is not None and _cache["sig"] == sig and _cache["dir"] == str(root):
            return _cache["data"]
    try:
        data = build_playbook(root)
    except Exception:  # never crash the request on a malformed bundle
        data = {
            "loaded": False, "bundle_date": "", "updated_at": "", "sources": {}, "receipts": [], "do_not_claim": [],
            "skip_authors": [], "author_history": {}, "log_entries": [], "counts": {"posted": 0, "held": 0, "passed": 0},
            "link_drop_counts": {}, "link_drop_cap": LINK_DROP_CAP, "lanes": {"yes": [], "no": []}, "voice_rules": list(VOICE_RULES),
            "growth_spy_rules": list(GROWTH_SPY_RULES), "repeat_targets": list(DEFAULT_REPEAT_TARGETS),
            "repeat_target_handles": [h.lstrip("@").lower() for h in DEFAULT_REPEAT_TARGETS],
        }
    with _lock:
        _cache.update({"sig": sig, "dir": str(root), "data": data})
    return data
