"""Git history ingestion with an on-disk parse cache.

Everything is derived from ``git log -p -U0``: added lines per commit and per
hunk. Commits are cached as JSONL keyed by the resolved HEAD sha so repeated
baseline builds and scoring runs do not re-walk history.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .difftools import Hunk, parse_unified_diff
from .preprocess import clean_added_text, should_skip_file

MAX_HUNK_LINES = 400
MAX_FILE_ADDED_BYTES = 256 * 1024
MAX_FILES_PER_COMMIT = 60
DEFAULT_MAX_COMMITS = 4000
CACHE_SCHEMA = 1


class GitError(RuntimeError):
    pass


def cache_root(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        root = Path(explicit).expanduser()
    elif os.environ.get("PRESSPRINT_CACHE"):
        root = Path(os.environ["PRESSPRINT_CACHE"]).expanduser()
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "pressprint"
    root.mkdir(parents=True, exist_ok=True)
    return root


def run_git(args: list[str], cwd: Path | None = None, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


@dataclass
class Commit:
    sha: str
    author: str
    email: str
    date: str
    subject: str
    files: list[dict] = field(default_factory=list)

    @property
    def author_key(self) -> str:
        return (self.email or self.author or "").strip().lower()

    def added_text(self, max_bytes: int | None = None) -> str:
        """Cleaned added text for the whole commit."""
        chunks: list[str] = []
        size = 0
        for f in self.files:
            for h in f.get("hunks", []):
                text = h.get("text", "")
                if not text:
                    continue
                chunks.append(text)
                size += len(text.encode("utf-8"))
                if max_bytes is not None and size >= max_bytes:
                    return "\n".join(chunks)[:max_bytes]
        return "\n".join(chunks)

    def added_bytes(self) -> int:
        # Baseline building and author ranking call this for every commit, so
        # the size is cached after the first computation.
        cached = getattr(self, "_added_bytes", None)
        if cached is None:
            cached = sum(len(h.get("text", "").encode("utf-8"))
                         for f in self.files for h in f.get("hunks", []))
            self._added_bytes = cached
        return cached

    def to_dict(self) -> dict:
        return {
            "sha": self.sha,
            "author": self.author,
            "email": self.email,
            "date": self.date,
            "subject": self.subject,
            "files": self.files,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Commit":
        return cls(
            sha=d["sha"], author=d.get("author", ""), email=d.get("email", ""),
            date=d.get("date", ""), subject=d.get("subject", ""),
            files=d.get("files", []),
        )


def _slugify(source: str) -> str:
    slug = source.rstrip("/").split("/")[-1]
    slug = re.sub(r"\.git$", "", slug)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", slug)
    return slug or "repo"


def resolve_source(source: str) -> str:
    """Normalise a repo reference into a git-cloneable URL or local path."""
    if os.path.isdir(source) or os.path.isfile(os.path.join(source, ".git")):
        return os.path.abspath(source)
    if source.startswith(("http://", "https://", "git://", "ssh://", "git@")):
        return source
    if re.fullmatch(r"[\w.-]+/[\w.-]+", source):
        return f"https://github.com/{source}.git"
    return source


class Repo:
    """A local checkout (cloned and cached when given a URL)."""

    def __init__(self, source: str, cache_dir: str | os.PathLike | None = None, log=None):
        self.source = source
        self.cache = cache_root(cache_dir)
        self.log = log or (lambda msg: None)
        self._path: Path | None = None

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = self._ensure_local()
        return self._path

    def _ensure_local(self) -> Path:
        resolved = resolve_source(self.source)
        if os.path.isdir(resolved):
            return Path(resolved)
        key = hashlib.sha1(resolved.encode()).hexdigest()[:16]
        repos_dir = self.cache / "repos"
        repos_dir.mkdir(parents=True, exist_ok=True)
        target = repos_dir / f"{_slugify(self.source)}-{key}"
        if (target / ".git").exists():
            return target
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        self.log(f"cloning {resolved} ...")
        started = time.time()
        proc = subprocess.run(
            ["git", "clone", "--single-branch", "--no-tags", resolved, str(target)],
            capture_output=True, text=True, errors="replace",
        )
        if proc.returncode != 0:
            raise GitError(f"could not clone {resolved}: {proc.stderr.strip()}")
        self.log(f"cloned in {time.time() - started:.1f}s")
        return target

    def head_sha(self) -> str:
        return run_git(["rev-parse", "HEAD"], self.path).strip()

    def remote_url(self) -> str:
        out = run_git(["config", "--get", "remote.origin.url"], self.path, check=False).strip()
        return out

    def default_branch(self) -> str:
        out = run_git(["rev-parse", "--abbrev-ref", "HEAD"], self.path, check=False).strip()
        return out or "main"

    def is_git_repo(self) -> bool:
        return (self.path / ".git").exists()

    def commit_by_sha(self, sha: str) -> Commit:
        """Load a single commit's diff, even outside the parse cache window."""
        # Merge commits are scored against their first parent instead of being
        # skipped, so ``--commit <merge sha>`` still produces a diff.
        raw = run_git(
            ["show", "--diff-merges=first-parent", "-p", "-U0", "--date=iso-strict",
             "--pretty=format:%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%s", sha],
            self.path,
        )
        commits = parse_git_log(raw)
        if not commits:
            raise GitError(f"commit {sha} not found")
        return commits[0]

    def commits_in_range(self, rev_range: str, limit: int = 200) -> list[Commit]:
        raw = run_git(
            ["log", "--no-merges", "-p", "-U0", "--date=iso-strict",
             f"--pretty=format:%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%s",
             f"--max-count={limit}", rev_range],
            self.path,
        )
        return parse_git_log(raw)

    def _cache_file(self, author: str | None) -> Path:
        try:
            head = self.head_sha()
        except GitError:
            head = "unknown"
        tag = hashlib.sha1((author or "").encode()).hexdigest()[:10]
        d = self.cache / "history"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{_slugify(self.source)}-{head[:12]}-{tag}-v{CACHE_SCHEMA}.jsonl"

    def load_commits(
        self,
        author: str | None = None,
        limit: int = DEFAULT_MAX_COMMITS,
        refresh: bool = False,
    ) -> list[Commit]:
        """Return commits (newest first) with added lines per hunk.

        ``author`` matches the git author name or email (case-insensitive
        substring, like ``git log --author``).
        """
        cache_file = self._cache_file(author)
        if cache_file.exists() and not refresh:
            try:
                return _read_jsonl(cache_file)[:limit]
            except (OSError, ValueError):
                pass
        # Parse the default window once and slice on read, so an author
        # baseline, a repo-wide dictionary and a report all share one cache.
        commits = self._parse_history(author, max(limit, DEFAULT_MAX_COMMITS))
        try:
            _write_jsonl(cache_file, commits)
        except OSError:
            pass
        return commits[:limit]

    def _parse_history(self, author: str | None, limit: int) -> list[Commit]:
        args = ["log", "--no-merges", "-p", "-U0", "--date=iso-strict",
                f"--pretty=format:%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%s",
                f"--max-count={limit}"]
        if author:
            args.append(f"--author={author}")
        raw = run_git(args, self.path)
        return parse_git_log(raw)


def parse_git_log(raw: str) -> list[Commit]:
    """Parse ``git log -p`` output into commits with cleaned per-hunk text."""
    commits: list[Commit] = []
    for chunk in raw.split("\x1e"):
        chunk = chunk.lstrip("\n")
        if not chunk.strip():
            continue
        header_end = chunk.find("\n")
        if header_end == -1:
            continue
        header = chunk[:header_end]
        parts = header.split("\x1f")
        if len(parts) < 5:
            continue
        sha, name, email, date, subject = parts[:5]
        body = chunk[header_end + 1:]
        files = _extract_files(body)
        commit = Commit(sha=sha.strip(), author=name.strip(), email=email.strip(),
                        date=date.strip(), subject=subject.strip(), files=files)
        commits.append(commit)
    return commits


def _extract_files(diff_body: str) -> list[dict]:
    diff = parse_unified_diff(diff_body)
    out: list[dict] = []
    for f in diff.files[:MAX_FILES_PER_COMMIT]:
        if f.is_deleted and not f.added_text:
            continue
        if should_skip_file(f.path):
            continue
        hunks: list[dict] = []
        file_bytes = 0
        for h in f.hunks:
            lines = h.added_lines[:MAX_HUNK_LINES]
            text = clean_added_text("\n".join(lines))
            if not text.strip():
                continue
            encoded = text.encode("utf-8")
            file_bytes += len(encoded)
            if file_bytes > MAX_FILE_ADDED_BYTES:
                break
            hunks.append({"header": h.header, "text": text})
        if hunks:
            out.append({"path": f.path, "hunks": hunks})
    return out


def _write_jsonl(path: Path, commits: list[Commit]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for c in commits:
            fh.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _read_jsonl(path: Path) -> list[Commit]:
    out: list[Commit] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(Commit.from_dict(json.loads(line)))
    return out


def author_keys(commits: list[Commit]) -> dict[str, tuple[str, str]]:
    """Map lowercase email -> (display name, email), most frequent first."""
    counts: dict[str, int] = {}
    display: dict[str, tuple[str, str]] = {}
    for c in commits:
        key = c.author_key
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        display.setdefault(key, (c.author, c.email))
    return {k: display[k] for k in sorted(counts, key=lambda k: -counts[k])}
