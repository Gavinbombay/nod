"""Live GitHub management, repo design auditing, and Operator chart generation tools."""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ..core.config import load_persona, persona_github_owner, persona_handle
from ..core.investigator import wrap_untrusted_content

GH_BIN = os.environ.get("CAVALIER_GH_BIN", "gh")
MAX_PR_DIFF_BYTES = 24 * 1024
_PR_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_PR_PEM_UNTERMINATED_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*$",
    re.MULTILINE,
)
_PR_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|"
    r"sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,}|"
    r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b)"
)
_PR_LAN_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
    r"169\.254\.\d{1,3}\.\d{1,3})\b"
)
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}$")
BRAND_KIT_DIR = Path(os.environ.get("CAVALIER_BRAND_KIT_DIR", "data/brand-kit"))
BUILD_CHARTS_SCRIPT = BRAND_KIT_DIR / "build_charts.py"
VENV_PYTHON = os.environ.get("CAVALIER_VENV_PYTHON", "python3")
MEDIA_DIR = Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media"))

REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _gh_owner() -> str:
    env_val = os.environ.get("CAVALIER_GITHUB_OWNER", "").strip()
    if env_val:
        if ".." not in env_val and OWNER_RE.match(env_val):
            return env_val
        return ""
    return persona_github_owner(load_persona())


def _gh_issue_url_re(owner: str) -> re.Pattern[str]:
    return re.compile(
        rf"^https://github\.com/{re.escape(owner)}/([A-Za-z0-9][A-Za-z0-9._-]{{0,99}})/(issues|pull)/([0-9]{{1,8}})(?:/.*)?$"
    )

BANNED_PUBLIC_PHRASES = [
    "built " + "with ai",
    "made " + "with ai",
    "ai-generated",
    "ai generated",
    "uai-" + "diffuser",
]


def _validate_repo(repo: str, owner: str = "") -> tuple[bool, str]:
    raw = str(repo or "").strip()
    if owner and raw.startswith(f"{owner}/"):
        raw = raw.split("/", 1)[1]
    if not REPO_NAME_RE.match(raw):
        return False, "Invalid repository name (expected letters, digits, ., _, -)."
    return True, raw


def _run_gh(args: list[str], timeout: float = 25.0) -> tuple[bool, str, str]:
    if not Path(GH_BIN).is_file():
        return False, "", f"gh CLI not found at {GH_BIN}"
    env = os.environ.copy()
    env.setdefault("HOME", str(Path.home()))
    env["GH_PROMPT_DISABLED"] = "1"
    try:
        proc = subprocess.run(
            [GH_BIN] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return proc.returncode == 0, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return False, "", f"gh timed out after {int(timeout)}s"
    except Exception as exc:
        return False, "", str(exc)


def github_list_repos(visibility: str = "all", limit: int = 25) -> dict[str, Any]:
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured", "owner": "", "count": 0, "repos": []}
    vis = str(visibility or "all").strip().lower()
    if vis not in ("all", "public", "private"):
        vis = "all"
    lim = max(1, min(50, int(limit or 25)))
    args = [
        "repo", "list", owner,
        "--limit", str(lim),
        "--json", "name,visibility,description,stargazerCount,forkCount,updatedAt,url,isArchived,primaryLanguage",
    ]
    if vis in ("public", "private"):
        args.extend(["--visibility", vis])
    ok, out, err = _run_gh(args, timeout=20.0)
    if not ok:
        return {"ok": False, "error": err.strip() or "gh_repo_list_failed"}
    try:
        rows = json.loads(out or "[]")
    except Exception as exc:
        return {"ok": False, "error": f"parse_error: {exc}"}
    repos = []
    for r in rows:
        lang = (r.get("primaryLanguage") or {}).get("name") if isinstance(r.get("primaryLanguage"), dict) else ""
        repos.append({
            "name": r.get("name"),
            "visibility": r.get("visibility"),
            "description": r.get("description") or "",
            "stars": r.get("stargazerCount", 0),
            "forks": r.get("forkCount", 0),
            "language": lang,
            "archived": bool(r.get("isArchived", False)),
            "updated_at": r.get("updatedAt"),
            "url": r.get("url"),
        })
    return {"ok": True, "owner": owner, "count": len(repos), "repos": repos}


def github_repo_overview(repo: str) -> dict[str, Any]:
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured"}
    valid, clean_repo = _validate_repo(repo, owner)
    if not valid:
        return {"ok": False, "error": clean_repo}
    full = f"{owner}/{clean_repo}"
    ok_meta, out_meta, err_meta = _run_gh(
        [
            "repo", "view", full,
            "--json", "name,description,visibility,url,homepageUrl,stargazerCount,forkCount,defaultBranchRef,repositoryTopics,latestRelease,pushedAt,isArchived",
        ],
        timeout=20.0,
    )
    if not ok_meta:
        return {"ok": False, "error": err_meta.strip() or "repo_view_failed"}
    meta = json.loads(out_meta or "{}")

    ok_iss, out_iss, _ = _run_gh(
        ["issue", "list", "--repo", full, "--state", "open", "--limit", "8", "--json", "number,title,author,createdAt,labels,url"],
        timeout=15.0,
    )
    issues = json.loads(out_iss or "[]") if ok_iss else []

    ok_pr, out_pr, _ = _run_gh(
        ["pr", "list", "--repo", full, "--state", "open", "--limit", "8", "--json", "number,title,author,createdAt,isDraft,url"],
        timeout=15.0,
    )
    prs = json.loads(out_pr or "[]") if ok_pr else []

    ok_cm, out_cm, _ = _run_gh(
        ["api", f"repos/{full}/commits?per_page=5"],
        timeout=15.0,
    )
    commits = []
    if ok_cm:
        try:
            for c in json.loads(out_cm or "[]"):
                cm = c.get("commit") or {}
                commits.append({
                    "sha": str(c.get("sha") or "")[:7],
                    "message": str(cm.get("message") or "").splitlines()[0][:120],
                    "author": (cm.get("author") or {}).get("name") or "",
                    "date": (cm.get("author") or {}).get("date") or "",
                })
        except Exception:
            pass

    topics = [t.get("name") for t in (meta.get("repositoryTopics") or []) if isinstance(t, dict) and t.get("name")]
    return {
        "ok": True,
        "repo": full,
        "visibility": meta.get("visibility"),
        "description": meta.get("description") or "",
        "homepage": meta.get("homepageUrl") or "",
        "url": meta.get("url") or f"https://github.com/{full}",
        "default_branch": (meta.get("defaultBranchRef") or {}).get("name") or "main",
        "stars": meta.get("stargazerCount", 0),
        "forks": meta.get("forkCount", 0),
        "topics": topics,
        "latest_release": (meta.get("latestRelease") or {}).get("tagName") if isinstance(meta.get("latestRelease"), dict) else None,
        "pushed_at": meta.get("pushedAt"),
        "open_issues_count": len(issues),
        "open_issues": issues,
        "open_prs_count": len(prs),
        "open_prs": prs,
        "recent_commits": commits,
    }


def github_list_issues(repo: str, kind: str = "issue", state: str = "open", limit: int = 15) -> dict[str, Any]:
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured"}
    valid, clean_repo = _validate_repo(repo, owner)
    if not valid:
        return {"ok": False, "error": clean_repo}
    full = f"{owner}/{clean_repo}"
    k = "pr" if str(kind or "issue").strip().lower() in ("pr", "pull", "pulls") else "issue"
    st = str(state or "open").strip().lower()
    if st not in ("open", "closed", "all"):
        st = "open"
    lim = max(1, min(25, int(limit or 15)))
    fields = "number,title,state,author,createdAt,updatedAt,labels,url"
    if k == "pr":
        fields += ",isDraft"
    ok, out, err = _run_gh(
        [k, "list", "--repo", full, "--state", st, "--limit", str(lim), "--json", fields],
        timeout=20.0,
    )
    if not ok:
        return {"ok": False, "error": err.strip() or f"gh_{k}_list_failed"}
    items = json.loads(out or "[]")
    return {"ok": True, "repo": full, "kind": k, "state": st, "count": len(items), "items": items}


def github_get_issue(repo: str, number: int, kind: str = "issue") -> dict[str, Any]:
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured"}
    valid, clean_repo = _validate_repo(repo, owner)
    if not valid:
        return {"ok": False, "error": clean_repo}
    num = int(number or 0)
    if num <= 0 or num > 99999999:
        return {"ok": False, "error": "Invalid issue/PR number."}
    full = f"{owner}/{clean_repo}"
    k = "pr" if str(kind or "issue").strip().lower() in ("pr", "pull", "pulls") else "issue"
    ok, out, err = _run_gh(
        [k, "view", str(num), "--repo", full, "--json", "number,title,state,author,body,comments,labels,createdAt,updatedAt,url"],
        timeout=20.0,
    )
    if not ok:
        return {"ok": False, "error": err.strip() or f"gh_{k}_view_failed"}
    data = json.loads(out or "{}")
    if isinstance(data.get("body"), str) and len(data["body"]) > 4000:
        data["body"] = data["body"][:4000] + "\n...[truncated]"
    comments = data.get("comments") or []
    if isinstance(comments, list) and len(comments) > 15:
        data["comments"] = comments[-15:]
    return {"ok": True, "repo": full, "kind": k, "item": data}


def github_audit_repo_checklist(repo: str) -> dict[str, Any]:
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured"}
    valid, clean_repo = _validate_repo(repo, owner)
    if not valid:
        return {"ok": False, "error": clean_repo}
    full = f"{owner}/{clean_repo}"

    ok_meta, out_meta, err_meta = _run_gh(
        ["repo", "view", full, "--json", "name,description,visibility,url,defaultBranchRef,repositoryTopics"],
        timeout=20.0,
    )
    if not ok_meta:
        return {"ok": False, "error": err_meta.strip() or "repo_view_failed"}
    meta = json.loads(out_meta or "{}")

    ok_root, out_root, _ = _run_gh(["api", f"repos/{full}/contents"], timeout=15.0)
    root_items = json.loads(out_root or "[]") if ok_root else []
    root_names = {str(x.get("name") or "") for x in root_items if isinstance(x, dict)}
    root_lower = {n.lower(): n for n in root_names}

    ok_docs, out_docs, _ = _run_gh(["api", f"repos/{full}/contents/docs"], timeout=15.0)
    docs_items = json.loads(out_docs or "[]") if ok_docs else []
    docs_names = {str(x.get("name") or "") for x in docs_items if isinstance(x, dict)}

    readme_text = ""
    ok_rm, out_rm, _ = _run_gh(["api", f"repos/{full}/readme"], timeout=15.0)
    if ok_rm:
        try:
            rm_obj = json.loads(out_rm or "{}")
            b64 = str(rm_obj.get("content") or "").replace("\n", "")
            if b64:
                readme_text = base64.b64decode(b64).decode("utf-8", errors="replace")
        except Exception:
            pass

    checks: list[dict[str, Any]] = []
    fixes: list[str] = []

    def add_check(name: str, status: str, detail: str, fix: str = "") -> None:
        checks.append({"check": name, "status": status, "detail": detail})
        if fix and status in ("FAIL", "WARN"):
            fixes.append(fix)

    desc = str(meta.get("description") or "").strip()
    topics = [t.get("name") for t in (meta.get("repositoryTopics") or []) if isinstance(t, dict) and t.get("name")]
    add_check(
        "About metadata",
        "PASS" if (desc and len(topics) >= 3) else ("WARN" if desc else "FAIL"),
        f"description={'set' if desc else 'missing'}, topics={len(topics)}",
        "Set GitHub About description and 4 to 8 focused topics via gh repo edit.",
    )

    for req_file, severity in [
        ("README.md", "FAIL"),
        ("LICENSE", "FAIL"),
        ("NOTICE", "WARN"),
        ("DESIGN.md", "WARN"),
        ("AUDIT.md", "WARN"),
        ("HOW-IT-WORKS.md", "WARN"),
    ]:
        present = req_file.lower() in root_lower
        add_check(
            f"Root {req_file}",
            "PASS" if present else severity,
            "present" if present else "missing",
            f"Add {req_file} following github-repo-design skill.",
        )

    has_sec = any(n.lower() == "security.md" for n in docs_names) or ("security.md" in root_lower)
    add_check(
        "SECURITY.md",
        "PASS" if has_sec else "WARN",
        "docs/SECURITY.md or root SECURITY.md present" if has_sec else "missing",
        "Add docs/SECURITY.md with responsible disclosure and security boundaries.",
    )

    has_badges = "badges" in {n.lower() for n in docs_names}
    has_assets = "assets" in {n.lower() for n in docs_names}
    add_check(
        "Local docs/badges & docs/assets",
        "PASS" if (has_badges and has_assets) else "WARN",
        f"docs/badges={has_badges}, docs/assets={has_assets}",
        "Store 3 local SVG badges in docs/badges/ and 16:9 hero art in docs/assets/.",
    )

    clutter = [n for n in sorted(root_names) if n.lower().endswith((".log", ".bak", ".tmp", ".png", ".jpg", ".mp4"))]
    clutter_str = ", ".join(clutter[:6])
    add_check(
        "Root clutter hygiene",
        "PASS" if not clutter else "WARN",
        "clean root" if not clutter else f"stray files in root: {clutter_str}",
        "Move loose images/artifacts into docs/assets/ and remove stray logs/backups.",
    )

    if readme_text:
        has_em_en = ("\u2014" in readme_text) or ("\u2013" in readme_text)
        add_check(
            "Zero em/en dashes in README",
            "FAIL" if has_em_en else "PASS",
            "found em/en dash" if has_em_en else "clean",
            "Remove all em dashes and en dashes from README.md.",
        )
        rm_low = readme_text.lower()
        banned_hits = [p for p in BANNED_PUBLIC_PHRASES if p in rm_low]
        banned_str = ", ".join(banned_hits)
        add_check(
            "Brand & naming guard in README",
            "FAIL" if banned_hits else "PASS",
            f"found banned phrase(s): {banned_str}" if banned_hits else "clean",
            "Remove banned phrases (AI-assisted / Made with AI / Diffuser) from README.md.",
        )
        has_shields = "img.shields.io" in rm_low
        add_check(
            "No external shields.io badges",
            "WARN" if has_shields else "PASS",
            "uses external img.shields.io" if has_shields else "no external shields.io links",
            "Replace img.shields.io with 3 crisp local SVG badges in docs/badges/.",
        )
        has_centered_mark = ('align="center"' in rm_low) and ("<img" in rm_low)
        add_check(
            "Centered mark & visual hero",
            "PASS" if has_centered_mark else "WARN",
            "centered header image found" if has_centered_mark else "no centered header mark detected",
            "Add centered 88px mark and 16:9 zero-text hero banner per github-repo-design.",
        )
        has_example_email = "example.com" in rm_low
        add_check(
            "No placeholder example.com emails",
            "FAIL" if has_example_email else "PASS",
            "example.com found" if has_example_email else "clean",
            "Replace example.com references cleanly.",
        )
    else:
        add_check("README content audit", "FAIL", "README.md could not be read", "Create README.md.")

    fails = sum(1 for c in checks if c["status"] == "FAIL")
    warns = sum(1 for c in checks if c["status"] == "WARN")
    passes = sum(1 for c in checks if c["status"] == "PASS")
    return {
        "ok": True,
        "repo": full,
        "visibility": meta.get("visibility"),
        "url": meta.get("url"),
        "summary": {"pass": passes, "warn": warns, "fail": fails},
        "checks": checks,
        "recommended_fixes": fixes,
    }


def _scan_banned_in_obj(obj: Any, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, str):
        if "\u2014" in obj or "\u2013" in obj:
            hits.append(f"{path}: contains em/en dash (not allowed)")
        low = obj.lower()
        for phrase in BANNED_PUBLIC_PHRASES:
            if phrase in low:
                hits.append(f"{path}: contains banned phrase '{phrase}'")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_scan_banned_in_obj(v, f"{path}[{i}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_scan_banned_in_obj(v, f"{path}.{k}" if path else str(k)))
    return hits


def _strip_png_metadata(src_path: Path, dst_path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(src_path) as im:
        clean = im.convert("RGB")
        w, h = clean.size
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        clean.save(dst_path, format="PNG", optimize=True)
        return w, h


def github_generate_chart(spec: dict[str, Any] | str, prefix: str = "") -> dict[str, Any]:
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except Exception as exc:
            return {"ok": False, "error": f"invalid_spec_json: {exc}"}
    if not isinstance(spec, dict):
        return {"ok": False, "error": "spec must be a JSON object with 'meta' and 'frames'."}

    frames = spec.get("frames")
    if not isinstance(frames, list) or not frames:
        return {"ok": False, "error": "spec.frames must be a non-empty list of frame definitions."}
    if len(frames) > 4:
        return {"ok": False, "error": "Generate at most 4 chart frames per call."}

    meta = dict(spec.get("meta") or {})
    if not str(meta.get("footer") or "").strip():
        meta["footer"] = persona_handle(load_persona())
    if not str(meta.get("frame_label") or "").strip():
        meta["frame_label"] = "Benchmark"
    norm_frames = []
    for raw_fr in frames:
        fr = dict(raw_fr) if isinstance(raw_fr, dict) else {}
        t_val = fr.get("title")
        if isinstance(t_val, str):
            fr["title"] = [{"t": t_val}]
        elif isinstance(t_val, list):
            parts = []
            for p in t_val:
                if isinstance(p, str):
                    parts.append({"t": p})
                elif isinstance(p, dict):
                    np = dict(p)
                    if "t" not in np and "text" in np:
                        np["t"] = np.pop("text")
                    parts.append(np)
            fr["title"] = parts
        norm_frames.append(fr)
    spec = {"meta": meta, "frames": norm_frames}

    brand_hits = _scan_banned_in_obj(spec)
    if brand_hits:
        return {
            "ok": False,
            "error": "brand_guard_failed",
            "violations": brand_hits[:10],
            "hint": "Fix em/en dashes and remove any Built-with-AI or Diffuser strings before generating charts.",
        }

    if not BUILD_CHARTS_SCRIPT.is_file():
        return {"ok": False, "error": f"build_charts.py missing at {BUILD_CHARTS_SCRIPT}"}

    slug_prefix = SAFE_SLUG_RE.sub("-", str(prefix or "chart").strip().lower()).strip("-") or "chart"
    ts = int(time.time())

    with tempfile.TemporaryDirectory(prefix="gb-chart-") as td:
        tdir = Path(td)
        spec_path = tdir / "spec.json"
        out_dir = tdir / "out"
        spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")

        try:
            proc = subprocess.run(
                [VENV_PYTHON, str(BUILD_CHARTS_SCRIPT), str(spec_path), str(out_dir)],
                capture_output=True,
                text=True,
                timeout=90.0,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "chart_render_timeout"}
        except Exception as exc:
            return {"ok": False, "error": f"chart_render_failed: {exc}"}

        if proc.returncode != 0:
            return {
                "ok": False,
                "error": "build_charts_failed",
                "stderr": (proc.stderr or proc.stdout or "")[-1200:],
            }

        measurements: dict[str, Any] = {}
        meas_file = out_dir / "measurements.json"
        if meas_file.is_file():
            try:
                measurements = json.loads(meas_file.read_text(encoding="utf-8"))
            except Exception:
                measurements = {}

        ratio_checks: dict[str, Any] = {}
        max_err_overall = 0.0
        for fid, bars in (measurements.get("frames") or {}).items():
            if not bars:
                continue
            groups: dict[str, list[dict[str, Any]]] = {}
            for b in bars:
                name = str(b.get("id") or "").split("|")[-1]
                key = (
                    name.split("::")[0]
                    if "::" in name
                    else (name.rsplit(" ", 1)[0] if name.endswith((" before", " after")) else "all")
                )
                groups.setdefault(key, []).append(b)
            frame_max_err = 0.0
            for _, g in groups.items():
                if not g or not g[0].get("value") or not g[0].get("px_w"):
                    continue
                base = g[0]
                for b in g:
                    if not b.get("value") or not b.get("px_w"):
                        continue
                    vr = float(b["value"]) / float(base["value"])
                    pr = float(b["px_w"]) / float(base["px_w"])
                    err_pct = abs((pr - vr) / vr * 100.0) if vr else 0.0
                    frame_max_err = max(frame_max_err, err_pct)
            max_err_overall = max(max_err_overall, frame_max_err)
            ratio_checks[fid] = {
                "bars": len(bars),
                "max_err_pct": round(frame_max_err, 3),
                "passed": frame_max_err <= 0.5,
            }

        saved_files: list[dict[str, Any]] = []
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        out_dir_resolved = out_dir.resolve()
        for fr in frames:
            fid = str(fr.get("id") or "frame").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", fid):
                continue
            src_png = (out_dir_resolved / f"{fid}.png")
            if src_png.is_symlink():
                continue
            src_resolved = src_png.resolve()
            if not src_resolved.is_relative_to(out_dir_resolved) or not src_resolved.is_file():
                continue
            safe_fid = SAFE_SLUG_RE.sub("-", fid.lower()).strip("-") or "frame"
            fname = f"{slug_prefix}-{safe_fid}-{ts}.png"
            dst_png = MEDIA_DIR / fname
            w, h = _strip_png_metadata(src_resolved, dst_png)
            saved_files.append({
                "filename": fname,
                "path": str(dst_png),
                "width": w,
                "height": h,
                "frame_id": fid,
                "ratio_check": ratio_checks.get(fid),
            })

        if not saved_files:
            return {"ok": False, "error": "no_png_generated", "stdout": (proc.stdout or "")[-800:]}

        return {
            "ok": True,
            "count": len(saved_files),
            "media_files": [f["filename"] for f in saved_files],
            "files": saved_files,
            "max_bar_err_pct": round(max_err_overall, 3),
            "proportionality_passed": max_err_overall <= 0.5,
            "hint": "Attach 1 single 16:9 image per X post using social_update_post(item_id=..., media_files=[filename]).",
        }


def github_post_approved_comment(url: str, body: str) -> tuple[int, dict[str, Any]]:
    """INTERNAL ONLY: called exclusively by Cavalier MFD after explicit owner click on Approve in 1 Comms."""
    owner = _gh_owner()
    if not owner:
        return 400, {
            "ok": False,
            "error": "github_owner_not_configured",
            "reason": "Configure github_owner in persona or CAVALIER_GITHUB_OWNER before posting comments.",
        }
    raw_url = str(url or "").strip()
    m = _gh_issue_url_re(owner).match(raw_url)
    if not m:
        return 400, {
            "ok": False,
            "error": "invalid_github_target",
            "reason": f"Target must be https://github.com/{owner}/<repo>/issues/<n> or /pull/<n>.",
        }
    repo_name, kind_seg, num_str = m.group(1), m.group(2), m.group(3)
    text = str(body or "").strip()
    if not text:
        return 400, {"ok": False, "error": "empty_comment_body"}
    if "\u2014" in text or "\u2013" in text:
        return 400, {"ok": False, "error": "em_or_en_dash_blocked"}

    cmd_kind = "pr" if kind_seg == "pull" else "issue"
    full = f"{owner}/{repo_name}"
    ok, out, err = _run_gh(
        [cmd_kind, "comment", num_str, "--repo", full, "--body=" + text],
        timeout=25.0,
    )
    if not ok:
        return 502, {
            "ok": False,
            "error": "gh_comment_failed",
            "reason": (err or out or "gh comment failed").strip()[:400],
        }
    comment_url = (out or "").strip().splitlines()[-1].strip() if (out or "").strip() else raw_url
    return 200, {
        "ok": True,
        "repo": full,
        "kind": cmd_kind,
        "number": int(num_str),
        "comment_url": comment_url,
    }


HANDOFF_ROOT = Path(os.environ.get("CAVALIER_HANDOFF_DIR", "data/handoff")).resolve()
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _resolve_handoff(rel_path: str) -> tuple[bool, Path | str]:
    raw = str(rel_path or "").strip()
    if raw.startswith("<handoff-dir>/"):
        raw = raw[len("<handoff-dir>/"):]
    elif raw == os.environ.get("CAVALIER_HANDOFF_DIR", "data/handoff"):
        raw = ""
    raw = raw.lstrip("/")
    if "\x00" in raw or "\\" in raw:
        return False, "Invalid handoff path."
    target = (HANDOFF_ROOT / raw).resolve()
    if target != HANDOFF_ROOT and HANDOFF_ROOT not in target.parents:
        return False, "Path must stay inside <handoff-dir>."
    return True, target


def handoff_list(subdir: str = "") -> dict[str, Any]:
    ok, target = _resolve_handoff(subdir)
    if not ok:
        return {"ok": False, "error": str(target)}
    p = target  # type: ignore[assignment]
    if not p.exists():
        return {"ok": False, "error": f"Path not found: {p}"}
    if not p.is_dir():
        return {"ok": False, "error": f"Not a directory: {p}"}
    entries = []
    for item in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if item.name.startswith("."):
            continue
        st = item.stat()
        entries.append({
            "name": item.name,
            "rel_path": str(item.relative_to(HANDOFF_ROOT)),
            "type": "dir" if item.is_dir() else "file",
            "size": st.st_size,
            "mtime": int(st.st_mtime),
        })
    return {"ok": True, "root": str(HANDOFF_ROOT), "dir": str(p), "count": len(entries), "entries": entries[:150]}


def handoff_read(rel_path: str, max_chars: int = 32000) -> dict[str, Any]:
    ok, target = _resolve_handoff(rel_path)
    if not ok:
        return {"ok": False, "error": str(target)}
    p = target  # type: ignore[assignment]
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    lim = max(500, min(64000, int(max_chars or 32000)))
    raw = p.read_bytes()
    if len(raw) > 2_000_000:
        return {"ok": False, "error": "File exceeds 2 MB text read limit."}
    text = raw.decode("utf-8", errors="replace")
    truncated = len(text) > lim
    return {
        "ok": True,
        "path": str(p),
        "rel_path": str(p.relative_to(HANDOFF_ROOT)),
        "size": len(raw),
        "truncated": truncated,
        "content": text[:lim],
    }


def handoff_import_media(rel_path: str, target_name: str = "") -> dict[str, Any]:
    ok, target = _resolve_handoff(rel_path)
    if not ok:
        return {"ok": False, "error": str(target)}
    p = target  # type: ignore[assignment]
    if not p.is_file() or p.is_symlink():
        return {"ok": False, "error": f"Image not found: {p}"}
    ext = p.suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        return {"ok": False, "error": f"Unsupported image extension {ext}. Allowed: png, jpg, jpeg, webp."}
    base_name = str(target_name or p.name).strip()
    if target_name and Path(target_name).suffix:
        req_ext = Path(target_name).suffix.lower()
        if req_ext not in ALLOWED_IMAGE_EXTS:
            return {"ok": False, "error": f"Unsupported target image extension {req_ext}. Allowed: png, jpg, jpeg, webp."}
    stem = SAFE_SLUG_RE.sub("-", Path(base_name).stem).strip("-") or "handoff-media"
    out_ext = ".png" if ext in (".png", ".webp") else ".jpg"
    fname = f"{stem}{out_ext}"
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    dst = (MEDIA_DIR.resolve() / fname).resolve()
    if not dst.is_relative_to(MEDIA_DIR.resolve()):
        return {"ok": False, "error": "Target path escapes media directory."}
    import io
    w = 0
    h = 0
    try:
        from PIL import Image
        with Image.open(p) as im:
            clean = im.convert("RGB")
            w, h = clean.size
            buf = io.BytesIO()
            if out_ext == ".png":
                clean.save(buf, format="PNG", optimize=True)
            else:
                clean.save(buf, format="JPEG", quality=92, optimize=True)
        raw_bytes = buf.getvalue()
    except ImportError:
        fd_in = os.open(str(p), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd_in, "rb") as fin:
            raw_bytes = fin.read(32 * 1024 * 1024)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(dst), flags, 0o644)
    except FileExistsError:
        return {"ok": False, "error": f"Target already exists: {fname}"}
    with os.fdopen(fd, "wb") as fh:
        fh.write(raw_bytes)
    return {
        "ok": True,
        "source": str(p),
        "filename": fname,
        "path": str(dst),
        "width": w,
        "height": h,
        "hint": f"Attach with social_update_post(item_id=..., media_files=['{fname}']).",
    }


def _read_regular_file_nofollow(path: Path, max_bytes: int = 8192) -> str:
    """Read a regular non-symlink file safely using O_NOFOLLOW."""
    import stat as _stat
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return ""
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode):
            return ""
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(max_bytes)
        return raw.decode("utf-8", errors="replace")
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return ""


def _local_repo_readonly_lookup(clean_repo: str, query: str = "") -> dict[str, Any]:
    """Optional read-only lookup inside CAVALIER_LOCAL_REPOS_ROOT with strict realpath containment."""
    root_raw = os.environ.get("CAVALIER_LOCAL_REPOS_ROOT", "").strip()
    if not root_raw:
        return {"enabled": False, "found": False, "files": [], "readme_excerpt": "", "matches": []}
    if not REPO_NAME_RE.match(clean_repo) or ".." in clean_repo or "/" in clean_repo or "\\" in clean_repo:
        return {"enabled": True, "found": False, "error": "invalid_repo_name", "files": [], "readme_excerpt": "", "matches": []}
    try:
        root = Path(root_raw).expanduser().resolve(strict=True)
    except OSError:
        return {"enabled": True, "found": False, "files": [], "readme_excerpt": "", "matches": []}
    if not root.is_dir():
        return {"enabled": True, "found": False, "files": [], "readme_excerpt": "", "matches": []}

    cand_raw = root / clean_repo
    if cand_raw.is_symlink():
        return {"enabled": True, "found": False, "error": "symlink_rejected", "files": [], "readme_excerpt": "", "matches": []}
    try:
        cand = cand_raw.resolve(strict=True)
    except OSError:
        return {"enabled": True, "found": False, "files": [], "readme_excerpt": "", "matches": []}
    if cand == root or not cand.is_relative_to(root) or not cand.is_dir():
        return {"enabled": True, "found": False, "error": "path_escape_rejected", "files": [], "readme_excerpt": "", "matches": []}

    files: list[str] = []
    readme_excerpt = ""
    try:
        for entry in sorted(cand.iterdir(), key=lambda x: x.name.lower()):
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            files.append(entry.name + ("/" if entry.is_dir() else ""))
            if len(files) >= 40:
                break
        for rname in ("README.md", "readme.md", "README.rst"):
            rp = cand / rname
            if rp.exists() and not rp.is_symlink():
                rr = rp.resolve()
                if rr.is_relative_to(cand):
                    readme_excerpt = _read_regular_file_nofollow(rr, max_bytes=2048)[:2000]
                    break
    except OSError:
        pass

    matches: list[dict[str, str]] = []
    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{3,32}", query or "")][:4]
    if terms:
        checked = 0
        for entry in sorted(cand.iterdir(), key=lambda x: x.name.lower()):
            if checked >= 20 or len(matches) >= 5:
                break
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.suffix.lower() not in (".md", ".py", ".ts", ".rs", ".json", ".toml", ".txt", ".yml", ".yaml"):
                continue
            checked += 1
            txt = _read_regular_file_nofollow(entry, max_bytes=16384)
            low = txt.lower()
            for term in terms:
                pos = low.find(term)
                if pos != -1:
                    lo = max(0, pos - 40)
                    hi = min(len(txt), pos + 100)
                    matches.append({"file": entry.name, "excerpt": txt[lo:hi].replace("\n", " ").strip()[:160]})
                    break

    return {
        "enabled": True,
        "found": True,
        "files": files,
        "readme_excerpt": readme_excerpt,
        "matches": matches,
    }


def _scrub_pr_diff_text(text: str) -> str:
    """Redact PEM private keys, tokens/secrets, MACs, RFC1918 LAN IPs, and typographic dashes."""
    out = str(text or "").replace("\u2014", " - ").replace("\u2013", "-")
    out = _PR_PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _PR_PEM_UNTERMINATED_RE.sub("[REDACTED_PRIVATE_KEY]", out)
    out = _PR_SECRET_RE.sub("[REDACTED]", out)
    out = _PR_LAN_IP_RE.sub("[REDACTED_IP]", out)
    return out


def _sanitize_and_bound_pr_diff(
    raw_diff: str,
    pr_files: list[dict[str, Any]],
    *,
    repo_full: str,
    number: int,
) -> dict[str, Any]:
    """Scrub, omit binary hunks visibly, cap at 24 KiB, and isolate inside <untrusted_external_content>."""
    omissions: list[str] = []
    if not raw_diff:
        return {
            "wrapped": "",
            "bytes": 0,
            "truncated": False,
            "omissions": omissions,
        }

    # Process per-file diff sections so binary patches are visibly omitted before truncation.
    sections = re.split(r"(?m)^(?=diff --git )", raw_diff)
    cleaned_sections: list[str] = []
    included_paths: set[str] = set()
    for sec in sections:
        if not sec:
            continue
        sec_path = ""
        first_line = sec.splitlines()[0] if sec.splitlines() else ""
        if first_line.startswith("diff --git "):
            parts = first_line.split(" b/", 1)
            sec_path = _scrub_pr_diff_text(parts[1] if len(parts) == 2 else first_line[11:])[:200]
        is_binary = ("GIT binary patch" in sec) or bool(re.search(r"(?m)^Binary files .+ differ$", sec))
        if is_binary:
            label = sec_path or "binary_file"
            omissions.append(f"binary_file_omitted: {label}")
            cleaned_sections.append(f"diff --git a/{label} b/{label}\n[BINARY FILE OMITTED: {label}]\n")
            if sec_path:
                included_paths.add(sec_path)
            continue
        cleaned_sections.append(_scrub_pr_diff_text(sec))
        if sec_path:
            included_paths.add(sec_path)

    combined = "".join(cleaned_sections)
    raw_bytes = combined.encode("utf-8")
    truncated = False
    if len(raw_bytes) > MAX_PR_DIFF_BYTES:
        truncated = True
        marker = "\n[DIFF TRUNCATED AT 24 KiB]"
        budget = max(0, MAX_PR_DIFF_BYTES - len(marker.encode("utf-8")))
        cut = raw_bytes[:budget].decode("utf-8", errors="ignore")
        last_nl = cut.rfind("\n")
        if last_nl > max(0, len(cut) - 512):
            cut = cut[:last_nl]
        bounded = cut + marker
        omissions.append("diff_truncated_at_24kib")
        # Record visible omissions for files from PR metadata that did not appear in the bounded diff.
        shown_headers = set(re.findall(r"(?m)^diff --git a/.+? b/(.+)$", bounded))
        missing_count = 0
        for fobj in pr_files:
            fpath = str(fobj.get("path") or "").strip()
            if fpath and fpath not in shown_headers:
                omissions.append(f"truncated_file_omitted: {fpath}")
                missing_count += 1
            if missing_count >= 20:
                break
    else:
        bounded = combined

    wrapped = wrap_untrusted_content(
        bounded,
        source=f"github:pr_diff:{repo_full}#{number}",
        max_chars=MAX_PR_DIFF_BYTES + 256,
    )
    return {
        "wrapped": wrapped,
        "bytes": len(bounded.encode("utf-8")),
        "truncated": truncated,
        "omissions": omissions[:30],
    }


_TEST_FILE_RE = re.compile(r"(?i)(?:^|/)(?:tests?/|__tests__/|test_[^/]+\.py$|[^/]+_test\.py$|[^/]+\.(?:test|spec)\.[jt]sx?$)")
_SECURITY_DIFF_RE = re.compile(
    r"(?i)\b(?:innerHTML|outerHTML|dangerouslySetInnerHTML|document\.write|eval\s*\(|new\s+Function|"
    r"Content-Security-Policy|script-src|subprocess|Popen|os\.system|shell\s*=|sqlite3|\.execute\s*\(|"
    r"O_NOFOLLOW|HTTPRedirectHandler|X-Cavalier-|Authorization|Bearer|set_halted|_halt_blocked|verify_pin)\b"
)
_ROLLBACK_FILE_RE = re.compile(r"(?i)(?:^|/)(?:db\.py|schema[^/]*|migrations?/|Dockerfile|compose\.ya?ml|[^/]+\.service)$")
_ROLLBACK_DIFF_RE = re.compile(r"(?i)\b(?:ALTER\s+TABLE|CREATE\s+TABLE|DROP\s+TABLE|PRAGMA\s+table_info|ProtectSystem|ReadWritePaths)\b")
_CONFIG_DOC_FILE_RE = re.compile(
    r"(?i)(?:^|/)(?:pyproject\.toml|package\.json|pnpm-lock\.yaml|\.env[^/]*|README\.md|AUDIT\.md|SECURITY\.md|SKILL\.md|docs/)"
)


def build_pr_review_checklist(
    files: list[dict[str, Any]] | None,
    diff_text: str = "",
    *,
    head_sha: str = "",
    head_ref: str = "",
    base_ref: str = "",
    diff_truncated: bool = False,
    diff_omissions: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministically build a human-checkable PR review checklist from redacted PR metadata/diff.

    Invariants:
    - Pure deterministic analysis: zero LLM calls, zero external calls, zero auto-approve.
    - Every item cites exact changed file path(s) and concrete manual verification guidance.
    - Never falsely claims missing coverage when test files are absent; phrases as manual check.
    - Always emits an explicit truncation warning item when diff_truncated=True.
    """
    norm_files: list[str] = []
    seen_f: set[str] = set()
    for item in (files or [])[:100]:
        if isinstance(item, dict):
            raw_p = str(item.get("path") or "").strip()
        else:
            raw_p = str(item or "").strip()
        clean_p = _scrub_pr_diff_text(raw_p)[:200]
        if clean_p and clean_p not in seen_f:
            seen_f.add(clean_p)
            norm_files.append(clean_p)

    # Parse per-file diff snippets so security/rollback triggers cite exact files where patterns appear.
    file_diffs: dict[str, str] = {}
    for sec in re.split(r"(?m)^(?=diff --git )", str(diff_text or "")):
        if not sec:
            continue
        first_ln = sec.splitlines()[0] if sec.splitlines() else ""
        if first_ln.startswith("diff --git "):
            parts = first_ln.split(" b/", 1)
            p = _scrub_pr_diff_text(parts[1] if len(parts) == 2 else first_ln[11:])[:200]
            if p:
                file_diffs[p] = sec
                if p not in seen_f:
                    seen_f.add(p)
                    norm_files.append(p)

    items: list[dict[str, Any]] = []

    def _add_item(category: str, severity: str, title: str, verify: str, cited_files: list[str]) -> None:
        clean_cited = [f for f in cited_files if f][:12]
        if not clean_cited and norm_files:
            clean_cited = norm_files[:4]
        items.append({
            "id": f"chk-{len(items) + 1}",
            "category": category,
            "severity": severity,
            "title": _scrub_pr_diff_text(title)[:160],
            "verify": _scrub_pr_diff_text(verify)[:280],
            "files": clean_cited,
        })

    # 1. Explicit truncation warning ALWAYS first when diff > 24 KiB!
    truncated_warning = ""
    if diff_truncated:
        truncated_warning = "Truncated diff (>24 KiB): inspect remaining files manually."
        omitted_files: list[str] = []
        for om in (diff_omissions or []):
            s = str(om or "")
            if s.startswith("truncated_file_omitted: "):
                omitted_files.append(_scrub_pr_diff_text(s.split(": ", 1)[1])[:200])
            elif s.startswith("binary_file_omitted: "):
                omitted_files.append(_scrub_pr_diff_text(s.split(": ", 1)[1])[:200])
        _add_item(
            "truncation",
            "warn",
            truncated_warning,
            "The bounded PR diff exceeded 24 KiB, so automated checks did not inspect every hunk. Review the remaining changed files directly before approving.",
            omitted_files or norm_files[:8],
        )

    # 2. Tests / Verification (NEVER falsely claims missing coverage!)
    test_files = [f for f in norm_files if _TEST_FILE_RE.search(f)]
    code_files = [
        f for f in norm_files
        if f not in test_files and not _CONFIG_DOC_FILE_RE.search(f)
    ]
    if test_files:
        _add_item(
            "tests",
            "info",
            f"Verify test assertions in {len(test_files)} changed test file(s)",
            "Confirm updated tests cover negative/auth/boundary paths and pass cleanly in offline runs.",
            test_files,
        )
    elif code_files:
        _add_item(
            "tests",
            "warn",
            "Manually check test coverage for changed implementation files",
            "No test files appeared in the PR file list. Manually confirm whether existing test suites exercise these code paths or if a targeted regression test should be added.",
            code_files,
        )

    # 3. Security, CSP, DOM sinks, subprocess, SQL, auth
    sec_files: list[str] = []
    for f in norm_files:
        fdiff = file_diffs.get(f, "")
        if _SECURITY_DIFF_RE.search(fdiff) or any(k in f.lower() for k in ("auth", "server.py", "router.py", "security", "power", "cli_agents")):
            sec_files.append(f)
    if sec_files:
        _add_item(
            "security",
            "warn",
            f"Verify auth, CSP, DOM safety, and subprocess/SQL bounds ({len(sec_files)} file(s))",
            "Check for textContent/esc() (no raw innerHTML), shell=False + allowlisted env, parameterized SQL, O_NOFOLLOW containment, and PIN/HALT gates.",
            sec_files,
        )

    # 4. Schema & Rollback risk
    rb_files: list[str] = []
    for f in norm_files:
        fdiff = file_diffs.get(f, "")
        if _ROLLBACK_FILE_RE.search(f) or _ROLLBACK_DIFF_RE.search(fdiff):
            rb_files.append(f)
    if rb_files:
        _add_item(
            "rollback",
            "warn",
            f"Verify backward-compatible schema/service migration and rollback ({len(rb_files)} file(s))",
            "Confirm additive migrations use PRAGMA table_info / IF NOT EXISTS, preserve existing rows, and can roll back cleanly without data loss.",
            rb_files,
        )

    # 5. Config, dependencies, and public docs
    cfg_files = [f for f in norm_files if _CONFIG_DOC_FILE_RE.search(f)]
    if cfg_files:
        _add_item(
            "config_docs",
            "info",
            f"Verify public hygiene and contract parity in {len(cfg_files)} config/doc file(s)",
            "Check for zero leaked tokens, LAN IPs, local paths, or em/en dashes, and confirm documented contracts match code.",
            cfg_files,
        )

    # 6. Fallback general scope check if PR had files but no specialized rule fired
    if not items and norm_files:
        _add_item(
            "scope",
            "info",
            f"Review {len(norm_files)} changed file(s) for unintended side effects",
            "Confirm changes stay scoped to the PR objective with clean error handling.",
            norm_files[:8],
        )

    clean_sha = _scrub_pr_diff_text(str(head_sha or "").strip())[:40]
    return {
        "head_sha": clean_sha,
        "head_ref": _scrub_pr_diff_text(str(head_ref or "").strip())[:120],
        "base_ref": _scrub_pr_diff_text(str(base_ref or "").strip())[:120],
        "diff_truncated": bool(diff_truncated),
        "truncated_warning": truncated_warning,
        "files_reviewed_count": len(norm_files),
        "items": items[:12],
    }


def github_investigate_target(
    repo: str,
    number: int | None = None,
    kind: str = "issue",
    query: str = "",
) -> dict[str, Any]:
    """Read-only deep GitHub investigation for a repo, issue, or PR.

    Never posts, comments, labels, merges, or pushes.
    """
    owner = _gh_owner()
    if not owner:
        return {"ok": False, "error": "github_owner_not_configured"}
    valid, clean_repo = _validate_repo(repo, owner)
    if not valid:
        return {"ok": False, "error": clean_repo}
    full = f"{owner}/{clean_repo}"
    norm_kind = "pr" if str(kind or "issue").strip().lower() in ("pr", "pull", "pulls") else "issue"

    repo_overview: dict[str, Any] = {}
    ok_meta, out_meta, err_meta = _run_gh(
        [
            "repo", "view", full,
            "--json", "name,description,visibility,url,defaultBranchRef,pushedAt,latestRelease,stargazerCount,forkCount,isArchived",
        ],
        timeout=15.0,
    )
    if ok_meta:
        try:
            raw_meta = json.loads(out_meta or "{}")
            if isinstance(raw_meta, dict):
                repo_overview = {
                    "name": raw_meta.get("name") or clean_repo,
                    "description": (raw_meta.get("description") or "")[:300],
                    "visibility": raw_meta.get("visibility") or "",
                    "url": raw_meta.get("url") or f"https://github.com/{full}",
                    "default_branch": (raw_meta.get("defaultBranchRef") or {}).get("name") if isinstance(raw_meta.get("defaultBranchRef"), dict) else "main",
                    "pushedAt": raw_meta.get("pushedAt") or "",
                    "stars": raw_meta.get("stargazerCount", 0),
                    "forks": raw_meta.get("forkCount", 0),
                    "archived": bool(raw_meta.get("isArchived", False)),
                }
        except Exception:
            pass

    target_data: dict[str, Any] = {}
    pr_diff_info: dict[str, Any] = {}
    num_int: int | None = None
    if number is not None and str(number).strip() != "":
        try:
            num_int = int(number)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid_issue_number"}
        if num_int <= 0 or num_int > 99999999:
            return {"ok": False, "error": "invalid_issue_number"}
        view_fields = "number,title,state,author,body,comments,labels,createdAt,updatedAt,url"
        if norm_kind == "pr":
            view_fields += ",files,additions,deletions,headRefName,baseRefName,headRefOid"
        ok_t, out_t, _ = _run_gh(
            [
                norm_kind, "view", "--repo", full,
                "--json", view_fields,
                "--", str(num_int),
            ],
            timeout=15.0,
        )
        pr_files: list[dict[str, Any]] = []
        if ok_t:
            try:
                raw_t = json.loads(out_t or "{}")
                if isinstance(raw_t, dict):
                    raw_comments = raw_t.get("comments") if isinstance(raw_t.get("comments"), list) else []
                    owner_low = owner.lower()
                    owner_replied = False
                    norm_comments: list[dict[str, Any]] = []
                    for c in raw_comments[-15:]:
                        if not isinstance(c, dict):
                            continue
                        au = c.get("author")
                        login = str((au.get("login") if isinstance(au, dict) else au) or "").strip()
                        if login.lower() == owner_low:
                            owner_replied = True
                        norm_comments.append({
                            "author": login[:40],
                            "createdAt": str(c.get("createdAt") or ""),
                            "body": str(c.get("body") or "")[:1000],
                        })
                    target_data = {
                        "number": int(raw_t.get("number") or num_int),
                        "kind": norm_kind,
                        "title": str(raw_t.get("title") or "")[:240],
                        "state": str(raw_t.get("state") or "OPEN").upper(),
                        "author": str(((raw_t.get("author") or {}).get("login") if isinstance(raw_t.get("author"), dict) else raw_t.get("author")) or "")[:40],
                        "body": str(raw_t.get("body") or "")[:4000],
                        "createdAt": str(raw_t.get("createdAt") or ""),
                        "updatedAt": str(raw_t.get("updatedAt") or raw_t.get("createdAt") or ""),
                        "url": str(raw_t.get("url") or f"https://github.com/{full}/{'pull' if norm_kind == 'pr' else 'issues'}/{num_int}"),
                        "comment_count": len(raw_comments),
                        "owner_replied": owner_replied,
                        "comments": norm_comments,
                    }
                    if norm_kind == "pr":
                        raw_files = raw_t.get("files") if isinstance(raw_t.get("files"), list) else []
                        for fitem in raw_files[:100]:
                            if not isinstance(fitem, dict):
                                continue
                            fpath = _scrub_pr_diff_text(str(fitem.get("path") or "").strip())[:240]
                            if not fpath:
                                continue
                            pr_files.append({
                                "path": fpath,
                                "additions": int(fitem.get("additions") or 0),
                                "deletions": int(fitem.get("deletions") or 0),
                            })
                        target_data["files"] = pr_files
                        target_data["additions"] = int(raw_t.get("additions") or 0)
                        target_data["deletions"] = int(raw_t.get("deletions") or 0)
                        target_data["headRefName"] = _scrub_pr_diff_text(str(raw_t.get("headRefName") or ""))[:120]
                        target_data["baseRefName"] = _scrub_pr_diff_text(str(raw_t.get("baseRefName") or ""))[:120]
                        target_data["headRefOid"] = _scrub_pr_diff_text(str(raw_t.get("headRefOid") or ""))[:40]
            except Exception:
                pass

        if norm_kind == "pr":
            ok_diff, out_diff, _ = _run_gh(
                ["pr", "diff", "--color", "never", "--repo", full, "--", str(num_int)],
                timeout=15.0,
            )
            if ok_diff and out_diff:
                pr_diff_info = _sanitize_and_bound_pr_diff(
                    out_diff,
                    pr_files,
                    repo_full=full,
                    number=num_int,
                )
            else:
                pr_diff_info = {"wrapped": "", "bytes": 0, "truncated": False, "omissions": []}
            target_data.setdefault("files", pr_files)
            target_data["diff_wrapped"] = pr_diff_info["wrapped"]
            target_data["diff_bytes"] = pr_diff_info["bytes"]
            target_data["diff_truncated"] = pr_diff_info["truncated"]
            target_data["diff_omissions"] = pr_diff_info["omissions"]
            target_data["pr_checklist"] = build_pr_review_checklist(
                pr_files,
                pr_diff_info["wrapped"],
                head_sha=str(target_data.get("headRefOid") or ""),
                head_ref=str(target_data.get("headRefName") or ""),
                base_ref=str(target_data.get("baseRefName") or ""),
                diff_truncated=bool(pr_diff_info["truncated"]),
                diff_omissions=list(pr_diff_info["omissions"] or []),
            )

    recent_commits: list[dict[str, str]] = []
    ok_c, out_c, _ = _run_gh(["api", f"repos/{full}/commits?per_page=10"], timeout=15.0)
    if ok_c:
        try:
            raw_c = json.loads(out_c or "[]")
            if isinstance(raw_c, list):
                for cm in raw_c[:10]:
                    if not isinstance(cm, dict):
                        continue
                    c_obj = cm.get("commit") if isinstance(cm.get("commit"), dict) else {}
                    msg = str(c_obj.get("message") or "").splitlines()[0][:160] if c_obj.get("message") else ""
                    dt = str(((c_obj.get("author") or {}).get("date") if isinstance(c_obj.get("author"), dict) else "") or "")
                    recent_commits.append({
                        "sha": str(cm.get("sha") or "")[:12],
                        "message": msg,
                        "date": dt,
                    })
        except Exception:
            pass

    duplicate_hits: list[dict[str, Any]] = []
    raw_search = str(query or target_data.get("title") or "").strip()
    clean_search = re.sub(r"[\x00-\x1f\x7f\"'`$;&|<>]", " ", raw_search).lstrip("-").strip()[:100]
    if clean_search:
        ok_d, out_d, _ = _run_gh(
            [
                "issue", "list", "--repo", full, "--state", "all",
                "--search", clean_search, "--limit", "6",
                "--json", "number,title,state,url,updatedAt",
            ],
            timeout=12.0,
        )
        if ok_d:
            try:
                rows_d = json.loads(out_d or "[]")
                if isinstance(rows_d, list):
                    for d in rows_d[:6]:
                        if isinstance(d, dict):
                            duplicate_hits.append({
                                "number": d.get("number"),
                                "title": str(d.get("title") or "")[:180],
                                "state": str(d.get("state") or "").upper(),
                                "url": str(d.get("url") or "")[:240],
                                "updatedAt": str(d.get("updatedAt") or ""),
                            })
            except Exception:
                pass

    local_repo = _local_repo_readonly_lookup(clean_repo, query=clean_search)
    any_ok = bool(ok_meta or target_data or recent_commits or local_repo.get("found"))
    result: dict[str, Any] = {
        "ok": any_ok,
        "owner": owner,
        "repo": clean_repo,
        "full_name": full,
        "kind": norm_kind,
        "number": num_int,
        "repo_overview": repo_overview,
        "target": target_data,
        "recent_commits": recent_commits,
        "duplicate_hits": duplicate_hits,
        "local_repo": local_repo,
        "error": "" if any_ok else (err_meta.strip()[:200] or "github_investigate_failed"),
    }
    if norm_kind == "pr" and pr_diff_info:
        result["pr_diff"] = pr_diff_info
    if norm_kind == "pr" and isinstance(target_data.get("pr_checklist"), dict):
        # Backfill head_sha from recent_commits if gh pr view omitted headRefOid
        chk = dict(target_data["pr_checklist"])
        if not chk.get("head_sha") and recent_commits:
            chk["head_sha"] = str(recent_commits[0].get("sha") or "")[:40]
        target_data["pr_checklist"] = chk
        result["pr_checklist"] = chk
    return result
