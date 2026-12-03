"""GitHub REST helper: fetch PR diffs, respect rate limits, cache responses."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


class RateLimited(GitHubError):
    pass


def token_from_env() -> str | None:
    for name in ("PRESSPRINT_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    return None


def repo_slug(source: str) -> str | None:
    """Extract ``owner/name`` from a GitHub URL, shorthand or remote URL."""
    if not source:
        return None
    m = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", source)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    if re.fullmatch(r"[\w.-]+/[\w.-]+", source):
        return source
    return None


def _cache_path(slug: str, number: int, kind: str) -> Path:
    root = Path(os.environ.get("PRESSPRINT_CACHE", Path.home() / ".cache" / "pressprint"))
    d = root / "github"
    d.mkdir(parents=True, exist_ok=True)
    safe = hashlib.sha1(f"{slug}#{number}".encode()).hexdigest()[:12]
    return d / f"{slug.replace('/', '_')}-{number}-{kind}-{safe}.json"


def _request(url: str, accept: str, token: str | None) -> tuple[bytes, dict]:
    headers = {"Accept": accept, "User-Agent": "PressPrint/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        remaining = exc.headers.get("X-RateLimit-Remaining") if exc.headers else None
        if exc.code in (403, 429) and remaining == "0":
            reset = exc.headers.get("X-RateLimit-Reset")
            when = ""
            if reset and reset.isdigit():
                when = time.strftime(" at %H:%M:%S UTC", time.gmtime(int(reset)))
            hint = " Set PRESSPRINT_GITHUB_TOKEN (or GITHUB_TOKEN) for a higher limit." if not token else ""
            raise RateLimited(f"GitHub API rate limit exhausted{when}.{hint}") from exc
        raise GitHubError(f"GitHub API returned HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise GitHubError(f"Could not reach GitHub: {exc.reason}") from exc


def fetch_pr(slug: str, number: int, token: str | None = None, refresh: bool = False) -> dict:
    """Return ``{"meta": ..., "diff": ...}`` for a pull request."""
    token = token or token_from_env()
    meta_path = _cache_path(slug, number, "meta")
    diff_path = _cache_path(slug, number, "diff")
    if not refresh and meta_path.exists() and diff_path.exists():
        try:
            meta = json.loads(meta_path.read_text())
            diff_text = diff_path.read_text()
            if meta.get("cached_at", 0) > time.time() - 7 * 24 * 3600:
                return {"meta": meta, "diff": diff_text}
        except (OSError, ValueError):
            pass

    meta_raw, _ = _request(f"{API}/repos/{slug}/pulls/{number}",
                          "application/vnd.github+json", token)
    meta = json.loads(meta_raw.decode("utf-8", "replace"))
    diff_raw, _ = _request(f"{API}/repos/{slug}/pulls/{number}",
                          "application/vnd.github.v3.diff", token)
    diff_text = diff_raw.decode("utf-8", "replace")
    meta_out = {
        "number": number,
        "title": meta.get("title", ""),
        "user": (meta.get("user") or {}).get("login", ""),
        "state": meta.get("state", ""),
        "created_at": meta.get("created_at", ""),
        "additions": meta.get("additions", 0),
        "deletions": meta.get("deletions", 0),
        "changed_files": meta.get("changed_files", 0),
        "html_url": meta.get("html_url", ""),
        "cached_at": time.time(),
    }
    try:
        meta_path.write_text(json.dumps(meta_out))
        diff_path.write_text(diff_text)
    except OSError:
        pass
    return {"meta": meta_out, "diff": diff_text}
