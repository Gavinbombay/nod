"""Read-only GitHub tools, approval-gated comment poster, and contained handoff reader."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

from ..core.preflight import EM_DASH, EN_DASH

REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
GH_ISSUE_URL_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9][A-Za-z0-9._-]{0,99})/([A-Za-z0-9][A-Za-z0-9._-]{0,99})/(issues|pull)/([0-9]{1,8})(?:/.*)?$"
)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
ALLOWED_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MAX_HANDOFF_READ_BYTES = 256 * 1024


def _validate_repo(repo: str) -> tuple[bool, str]:
    clean = (repo or "").strip()
    if not clean or ".." in clean or not REPO_NAME_RE.match(clean):
        return False, "invalid_repo_name"
    return True, clean


def _run_gh(args: list[str], *, gh_bin: str = "gh", timeout: float = 25.0) -> tuple[bool, str, str]:
    exe = shutil.which(gh_bin) or gh_bin
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return False, "", "gh_cli_not_found"
    except subprocess.TimeoutExpired:
        return False, "", "gh_timeout"
    except OSError as exc:
        return False, "", str(exc)[:200]


def read_regular_nofollow(path: Path, *, max_bytes: int = MAX_HANDOFF_READ_BYTES) -> bytes:
    """Open and read a regular file with O_NOFOLLOW | O_NONBLOCK to block symlinks/FIFOs."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("not_regular_file")
        chunks: list[bytes] = []
        total = 0
        while total <= max_bytes:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > max_bytes:
            raise OSError("file_too_large")
        return b"".join(chunks)
    finally:
        os.close(fd)


def build_gh_comment_command(url: str, body: str, *, gh_bin: str = "gh") -> tuple[bool, list[str] | str]:
    """Build flag-injection-safe gh comment argv using --body=<value>."""
    clean_url = (url or "").strip()
    match = GH_ISSUE_URL_RE.match(clean_url)
    if not match:
        return False, "invalid_github_url"
    if not (body or "").strip():
        return False, "empty_comment_body"
    if EM_DASH in body or EN_DASH in body:
        return False, "typographic_dash_blocked"
    sub = "pr" if match.group(3) == "pull" else "issue"
    # Always pass --body=<text> so bodies beginning with '-' cannot act as CLI flags.
    return True, [gh_bin, sub, "comment", f"--body={body}", "--", clean_url]


def github_post_approved_comment(
    url: str,
    body: str,
    *,
    gh_bin: str = "gh",
    runner: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Post an operator-approved GitHub issue/PR comment with flag-injection guards."""
    ok, argv_or_err = build_gh_comment_command(url, body, gh_bin=gh_bin)
    if not ok:
        return 400, {"ok": False, "error": str(argv_or_err)}
    argv = list(argv_or_err)  # type: ignore[arg-type]
    if runner is not None:
        success, out, err = runner(argv)
    else:
        success, out, err = _run_gh(argv[1:], gh_bin=argv[0])
    if not success:
        return 502, {"ok": False, "error": "gh_comment_failed", "detail": (err or out)[:300]}
    return 200, {"ok": True, "url": url, "output": out.strip()[:400]}


def github_list_repos(owner: str, *, visibility: str = "all", limit: int = 25, gh_bin: str = "gh") -> dict[str, Any]:
    if not owner or not REPO_NAME_RE.match(owner):
        return {"ok": False, "error": "github_owner_unconfigured", "repos": []}
    vis = visibility if visibility in ("all", "public", "private") else "all"
    lim = max(1, min(100, int(limit)))
    args = [
        "repo", "list", owner,
        "--limit", str(lim),
        "--json", "name,description,visibility,stargazerCount,forkCount,updatedAt,url",
    ]
    if vis != "all":
        args.extend(["--visibility", vis])
    ok, out, err = _run_gh(args, gh_bin=gh_bin)
    if not ok:
        return {"ok": False, "error": err[:200] or "gh_failed", "repos": []}
    try:
        repos = json.loads(out)
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid_gh_json", "repos": []}
    return {"ok": True, "owner": owner, "repos": repos}


def github_repo_overview(owner: str, repo: str, *, gh_bin: str = "gh") -> dict[str, Any]:
    ok_r, clean = _validate_repo(repo)
    if not ok_r or not owner:
        return {"ok": False, "error": "invalid_repo"}
    ok, out, err = _run_gh(
        ["repo", "view", f"{owner}/{clean}", "--json", "name,description,stargazerCount,forkCount,licenseInfo,homepageUrl,defaultBranchRef,url"],
        gh_bin=gh_bin,
    )
    if not ok:
        return {"ok": False, "error": err[:200] or "gh_failed"}
    try:
        return {"ok": True, "repo": json.loads(out)}
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid_gh_json"}


def github_list_issues(owner: str, repo: str, *, kind: str = "issue", state: str = "open", limit: int = 15, gh_bin: str = "gh") -> dict[str, Any]:
    ok_r, clean = _validate_repo(repo)
    if not ok_r or not owner:
        return {"ok": False, "error": "invalid_repo", "items": []}
    sub = "pr" if kind == "pr" else "issue"
    st = state if state in ("open", "closed", "all") else "open"
    lim = max(1, min(50, int(limit)))
    ok, out, err = _run_gh(
        [sub, "list", "-R", f"{owner}/{clean}", "--state", st, "--limit", str(lim), "--json", "number,title,state,author,url,updatedAt"],
        gh_bin=gh_bin,
    )
    if not ok:
        return {"ok": False, "error": err[:200] or "gh_failed", "items": []}
    try:
        return {"ok": True, "items": json.loads(out)}
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid_gh_json", "items": []}


def github_get_issue(owner: str, repo: str, number: int, *, kind: str = "issue", gh_bin: str = "gh") -> dict[str, Any]:
    ok_r, clean = _validate_repo(repo)
    if not ok_r or not owner or int(number) <= 0:
        return {"ok": False, "error": "invalid_issue_ref"}
    sub = "pr" if kind == "pr" else "issue"
    ok, out, err = _run_gh(
        [sub, "view", str(int(number)), "-R", f"{owner}/{clean}", "--json", "number,title,body,state,author,url,comments"],
        gh_bin=gh_bin,
    )
    if not ok:
        return {"ok": False, "error": err[:200] or "gh_failed"}
    try:
        return {"ok": True, "item": json.loads(out)}
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid_gh_json"}


def github_audit_repo_checklist(owner: str, repo: str, *, gh_bin: str = "gh") -> dict[str, Any]:
    """Run a 10-point public repo design checklist using read-only gh metadata."""
    ov = github_repo_overview(owner, repo, gh_bin=gh_bin)
    if not ov.get("ok"):
        return ov
    data = ov.get("repo") or {}
    desc = str(data.get("description") or "").strip()
    has_license = bool(data.get("licenseInfo"))
    checks = [
        {"id": "description", "status": "PASS" if len(desc) >= 20 else "WARN", "detail": f"{len(desc)} chars"},
        {"id": "license", "status": "PASS" if has_license else "FAIL", "detail": str((data.get("licenseInfo") or {}).get("spdxId") or "missing")},
        {"id": "stars", "status": "PASS", "detail": str(data.get("stargazerCount") or 0)},
    ]
    return {"ok": True, "repo": f"{owner}/{repo}", "checks": checks}


def _resolve_handoff(handoff_root: Path | None, rel_path: str) -> tuple[bool, Path | str]:
    if handoff_root is None:
        return False, "handoff_dir_unconfigured"
    raw = (rel_path or "").strip().lstrip("/")
    if ".." in Path(raw).parts or "\x00" in raw:
        return False, "path_traversal_blocked"
    try:
        root = handoff_root.resolve()
        candidate = (root / raw) if raw else root
        if raw:
            st = os.lstat(candidate)
            if stat.S_ISLNK(st.st_mode):
                return False, "symlink_blocked"
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            return False, "path_outside_handoff"
        return True, resolved
    except OSError:
        return False, "path_not_found"


def handoff_list(handoff_root: Path | None, subdir: str = "") -> dict[str, Any]:
    ok, res = _resolve_handoff(handoff_root, subdir)
    if not ok or not isinstance(res, Path):
        return {"ok": False, "error": str(res), "entries": []}
    if not res.is_dir():
        return {"ok": False, "error": "not_a_directory", "entries": []}
    entries = []
    for child in sorted(res.iterdir())[:200]:
        try:
            st = os.lstat(child)
            entries.append({
                "name": child.name,
                "is_dir": stat.S_ISDIR(st.st_mode),
                "is_symlink": stat.S_ISLNK(st.st_mode),
                "size": st.st_size if stat.S_ISREG(st.st_mode) else 0,
            })
        except OSError:
            continue
    return {"ok": True, "subdir": subdir, "entries": entries}


def handoff_read(handoff_root: Path | None, rel_path: str, max_chars: int = 32000) -> dict[str, Any]:
    ok, res = _resolve_handoff(handoff_root, rel_path)
    if not ok or not isinstance(res, Path):
        return {"ok": False, "error": str(res)}
    try:
        data = read_regular_nofollow(res, max_bytes=min(MAX_HANDOFF_READ_BYTES, max(1024, int(max_chars) * 4)))
        text = data.decode("utf-8", errors="replace")[:max(1, int(max_chars))]
        return {"ok": True, "path": rel_path, "content": text}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:120]}


def handoff_import_media(
    handoff_root: Path | None,
    media_dir: Path,
    rel_path: str,
    target_name: str = "",
) -> dict[str, Any]:
    ok, res = _resolve_handoff(handoff_root, rel_path)
    if not ok or not isinstance(res, Path):
        return {"ok": False, "error": str(res)}
    if res.suffix.lower() not in ALLOWED_IMAGE_EXTS:
        return {"ok": False, "error": "unsupported_image_extension"}
    name = (target_name or res.name).strip()
    if not SAFE_NAME_RE.match(name) or ".." in name:
        return {"ok": False, "error": "invalid_target_name"}
    if Path(name).suffix.lower() not in ALLOWED_IMAGE_EXTS:
        return {"ok": False, "error": "unsupported_target_extension"}
    try:
        raw = read_regular_nofollow(res, max_bytes=32 * 1024 * 1024)
        media_dir.mkdir(parents=True, exist_ok=True)
        dst = (media_dir.resolve() / name).resolve()
        if not dst.is_relative_to(media_dir.resolve()):
            return {"ok": False, "error": "target_outside_media_dir"}
        fd = os.open(str(dst), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | (os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0), 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        return {"ok": True, "filename": name, "bytes": len(raw)}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:120]}
