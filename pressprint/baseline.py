"""Per-author and repo-wide baselines, built from zstd dictionaries."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .compress import (
    DICT_SIZE_AUTHOR,
    DICT_SIZE_GENERIC,
    DICT_SIZE_REFERENCE,
    DICT_SIZE_REPO,
    compression_ratio,
    sample_corpus,
    train_dictionary,
)
from .gitrepo import Commit, Repo, cache_root
from .preprocess import _EXT_LANGUAGES, MIN_SIGNAL_BYTES, language_for_path

BASELINE_VERSION = 1
MIN_HISTORY_FOR_Z = 5

# Small, public donor repositories used to build a language-wide "generic"
# dictionary. They are cloned shallowly and only source text is sampled.
GENERIC_DONORS: dict[str, list[str]] = {
    "python": ["pallets/click", "pallets/jinja"],
    "javascript": ["expressjs/body-parser", "koajs/koa"],
    "typescript": ["sindresorhus/type-fest", "vercel/swr"],
    "go": ["spf13/pflag", "urfave/cli"],
    "rust": ["BurntSushi/memchr", "sharkdp/fd"],
    "java": ["google/gson", "junit-team/junit4"],
    "ruby": ["sinatra/sinatra", "rspec/rspec-core"],
    "c": ["libgit2/libgit2"],
    "cpp": ["fmtlib/fmt"],
    "csharp": ["dotnet/command-line-api"],
    "php": ["symfony/console"],
    "markdown": [],
    "text": [],
}

SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".venv", "venv"}
SOURCE_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
    ".kt", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift",
    ".scala", ".sh", ".sql", ".md", ".rst", ".txt", ".lua", ".ex", ".dart",
}


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "author"


def _matches_author(commit: Commit, author: str) -> bool:
    needle = author.strip().lower()
    if not needle:
        return False
    return needle in (commit.author or "").lower() or needle in (commit.email or "").lower()


def detect_language(commits: list[Commit]) -> str:
    counts: dict[str, int] = {}
    for c in commits:
        for f in c.files:
            lang = language_for_path(f["path"])
            if lang != "unknown":
                counts[lang] = counts.get(lang, 0) + 1
    if not counts:
        return "unknown"
    return max(counts, key=lambda k: counts[k])


def per_file_samples(commits: list[Commit], min_bytes: int = 64) -> list[bytes]:
    """One sample per file change, so the trainer sees many small texts."""
    samples: list[bytes] = []
    for c in commits:
        for f in c.files:
            text = "\n".join(h["text"] for h in f["hunks"])
            data = text.encode("utf-8")
            if len(data) >= min_bytes:
                samples.append(data)
    return samples


def chunk_samples(texts: list[bytes], chunk: int = 2048) -> list[bytes]:
    out: list[bytes] = []
    for t in texts:
        if len(t) <= chunk:
            out.append(t)
        else:
            for i in range(0, len(t), chunk):
                piece = t[i:i + chunk]
                if len(piece) >= 64:
                    out.append(piece)
    return out


@dataclass
class Baseline:
    repo: str
    author: str
    language: str
    head: str
    created: str
    dicts: dict[str, bytes]
    dict_meta: dict[str, dict]
    stats: dict
    corpus: bytes
    commit_count: int
    training: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def ratio(self, text: str, dict_name: str) -> float:
        return compression_ratio(text.encode("utf-8"), self.dicts.get(dict_name))

    def to_meta(self) -> dict:
        return {
            "version": BASELINE_VERSION,
            "pressprint_version": __version__,
            "repo": self.repo,
            "author": self.author,
            "language": self.language,
            "head": self.head,
            "created": self.created,
            "commit_count": self.commit_count,
            "dict_bytes": {k: len(v) for k, v in self.dicts.items()},
            "dict_meta": self.dict_meta,
            "stats": self.stats,
            "training": self.training,
            "extra": self.extra,
        }

    def save(self, directory: str | os.PathLike) -> Path:
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        for name, data in self.dicts.items():
            (out / f"{name}.zdict").write_bytes(data)
        (out / "corpus.txt").write_bytes(self.corpus)
        (out / "meta.json").write_text(json.dumps(self.to_meta(), indent=2), encoding="utf-8")
        return out

    @classmethod
    def load(cls, directory: str | os.PathLike) -> "Baseline":
        src = Path(directory)
        meta = json.loads((src / "meta.json").read_text(encoding="utf-8"))
        dicts: dict[str, bytes] = {}
        for name in meta.get("dict_bytes", {}):
            path = src / f"{name}.zdict"
            if path.exists():
                dicts[name] = path.read_bytes()
        corpus = (src / "corpus.txt").read_bytes() if (src / "corpus.txt").exists() else b""
        return cls(
            repo=meta.get("repo", ""), author=meta.get("author", ""),
            language=meta.get("language", "unknown"), head=meta.get("head", ""),
            created=meta.get("created", ""), dicts=dicts,
            dict_meta=meta.get("dict_meta", {}), stats=meta.get("stats", {}),
            corpus=corpus, commit_count=meta.get("commit_count", 0),
            training=meta.get("training", []), extra=meta.get("extra", {}),
        )


def build_generic_dictionary(
    language: str,
    donors: list[str] | None = None,
    cache_dir: str | os.PathLike | None = None,
    repo: Repo | None = None,
    log=None,
) -> tuple[bytes, dict]:
    """Language-wide dictionary from other public repos, cached on disk.

    Falls back to the repo's other authors (still same-language text) if no
    donor repository can be reached.
    """
    log = log or (lambda m: None)
    donors = donors if donors is not None else GENERIC_DONORS.get(language, [])
    root = cache_root(cache_dir) / "dicts"
    root.mkdir(parents=True, exist_ok=True)
    key_src = json.dumps({"language": language, "donors": donors,
                          "size": DICT_SIZE_GENERIC, "schema": 2}).encode()
    import hashlib
    key = hashlib.sha1(key_src).hexdigest()[:12]
    dict_path = root / f"generic-{language}-{key}.zdict"
    meta_path = root / f"generic-{language}-{key}.json"
    if dict_path.exists() and meta_path.exists():
        try:
            return dict_path.read_bytes(), json.loads(meta_path.read_text())
        except (OSError, ValueError):
            pass

    samples: list[bytes] = []
    used_donors: list[str] = []
    for donor in donors:
        try:
            text = _sample_public_repo(donor, cache_dir, language)
        except Exception as exc:  # noqa: BLE001 - donors are best-effort
            log(f"generic donor {donor} unavailable: {exc}")
            continue
        if text:
            samples.extend(text)
            used_donors.append(donor)
    source = "public_donors"

    if not samples and repo is not None:
        source = "repo_other_authors"
        all_commits = repo.load_commits(limit=1500)
        lang_commits = [c for c in all_commits if _commit_matches_language(c, language)]
        samples = per_file_samples(lang_commits[:400])
        if not samples:
            samples = per_file_samples(all_commits[:400])

    fallback = sample_corpus(samples, max_bytes=64 * 1024)
    data, meta = train_dictionary(chunk_samples(samples), DICT_SIZE_GENERIC, fallback)
    meta["source"] = source
    meta["donors"] = used_donors
    meta["language"] = language
    try:
        dict_path.write_bytes(data)
        meta_path.write_text(json.dumps(meta, indent=2))
    except OSError:
        pass
    return data, meta


def _commit_matches_language(commit: Commit, language: str) -> bool:
    if language == "unknown":
        return True
    return any(language_for_path(f["path"]) == language for f in commit.files)


def _sample_public_repo(donor: str, cache_dir, language: str) -> list[bytes]:
    """Shallow-clone a donor repo and return source-file text samples."""
    resolved = donor if donor.startswith(("http://", "https://")) else f"https://github.com/{donor}.git"
    root = cache_root(cache_dir) / "donors"
    root.mkdir(parents=True, exist_ok=True)
    import hashlib
    target = root / (hashlib.sha1(resolved.encode()).hexdigest()[:12] + "-" + _slug(donor))
    if not (target / ".git").exists():
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", resolved, str(target)],
            capture_output=True, text=True, errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "clone failed")
    samples: list[bytes] = []
    total = 0
    wanted_exts = {ext for ext, lang in _EXT_LANGUAGES.items() if lang == language} or {".md", ".txt"}
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1].lower()
            if ext not in wanted_exts:
                continue
            path = Path(dirpath) / name
            try:
                if path.stat().st_size > 200_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "code generated by" in text[:400].lower():
                continue
            data = text.encode("utf-8")
            if len(data) < 200:
                continue
            samples.append(data[:8000])
            total += len(data)
            if total > 400_000:
                return samples
    return samples




def build_baseline(
    repo: Repo,
    author: str,
    cache_dir: str | os.PathLike | None = None,
    limit: int = 4000,
    donors: list[str] | None = None,
    train_commits: list[Commit] | None = None,
    repo_dict_commits: list[Commit] | None = None,
    log=None,
    refresh: bool = False,
) -> tuple[Baseline, dict]:
    """Build an author baseline. Returns ``(baseline, timings)``."""
    log = log or (lambda m: None)
    timings: dict[str, float] = {}
    t0 = time.perf_counter()

    if train_commits is None:
        all_commits = repo.load_commits(limit=limit, refresh=refresh)
        author_commits = [c for c in all_commits if _matches_author(c, author)]
        repo_commits_loaded = all_commits
        timings["parse"] = time.perf_counter() - t0
    else:
        author_commits = list(train_commits)
        repo_commits_loaded = []
        timings["parse"] = 0.0

    if not author_commits:
        raise ValueError(f"no commits found for author {author!r} in {repo.source}")

    language = detect_language(author_commits)

    t_train = time.perf_counter()
    author_samples = per_file_samples(author_commits)
    author_fallback = sample_corpus(author_samples, max_bytes=64 * 1024)
    author_dict, author_meta = train_dictionary(
        chunk_samples(author_samples), DICT_SIZE_AUTHOR, author_fallback
    )
    timings["author_dict"] = time.perf_counter() - t_train

    t_repo = time.perf_counter()
    if repo_dict_commits is not None:
        repo_commits = repo_dict_commits
    elif repo_commits_loaded:
        repo_commits = repo_commits_loaded
    else:
        # Training split supplied: the repo dictionary must still reflect the
        # rest of the repository, otherwise it is byte-identical to the author
        # dictionary and the comparison collapses.
        repo_commits = repo.load_commits(limit=limit)
    repo_samples = per_file_samples(repo_commits[:1200])
    repo_dict, repo_meta = train_dictionary(
        chunk_samples(repo_samples), DICT_SIZE_REPO, sample_corpus(repo_samples, 96 * 1024)
    )
    timings["repo_dict"] = time.perf_counter() - t_repo

    t_gen = time.perf_counter()
    generic_dict, generic_meta = build_generic_dictionary(
        language, donors=donors, cache_dir=cache_dir, repo=repo, log=log
    )
    timings["generic_dict"] = time.perf_counter() - t_gen

    reference_dict, reference_meta = reference_dictionary()
    reference_meta = dict(reference_meta)
    reference_meta["label"] = "reference dictionary, illustrative"

    # Dictionaries for a couple of other active authors in the same repo. They
    # answer "would this text fit somebody else here better than its author?".
    t_peers = time.perf_counter()
    peer_dicts, peer_meta = _peer_dictionaries(
        repo_dict_commits if repo_dict_commits is not None else repo_commits,
        author_key=author_commits[0].author_key,
    )
    timings["peer_dicts"] = time.perf_counter() - t_peers

    dicts = {
        "author": author_dict,
        "repo": repo_dict,
        "generic": generic_dict,
        "reference": reference_dict,
        **peer_dicts,
    }
    dict_meta = {
        "author": author_meta,
        "repo": repo_meta,
        "generic": generic_meta,
        "reference": reference_meta,
        **peer_meta,
    }
    corpus = sample_corpus(author_samples, max_bytes=64 * 1024)

    # Training distribution of the "author advantage" metric.
    advantages: list[float] = []
    peer_advantages: list[float] = []
    training: list[dict] = []
    for c in author_commits:
        # Cap very large commits for the training distribution: ratios on a
        # 300 KB commit are dominated by topic, not style, and level-19
        # compression of many such commits would blow the build-time budget.
        text = c.added_text(max_bytes=32 * 1024)
        nbytes = len(text.encode("utf-8"))
        if nbytes < MIN_SIGNAL_BYTES:
            continue
        data = text.encode("utf-8")
        a = compression_ratio(data, author_dict)
        r = compression_ratio(data, repo_dict)
        g = compression_ratio(data, generic_dict)
        ref = compression_ratio(data, reference_dict)
        adv = r - a
        peer_ratios = [compression_ratio(data, d) for d in peer_dicts.values()]
        peer_adv = (min(peer_ratios) - a) if peer_ratios else None
        advantages.append(adv)
        if peer_adv is not None:
            peer_advantages.append(peer_adv)
        training.append({
            "sha": c.sha, "date": c.date, "subject": c.subject, "bytes": nbytes,
            "advantage": adv, "author_ratio": a, "repo_ratio": r,
            "generic_ratio": g, "reference_ratio": ref,
            "peer_advantage": peer_adv,
            "peer_ratio": min(peer_ratios) if peer_ratios else None,
        })

    mean = sum(advantages) / len(advantages) if advantages else 0.0
    if len(advantages) > 1:
        var = sum((x - mean) ** 2 for x in advantages) / (len(advantages) - 1)
        std = var ** 0.5
    else:
        std = 0.0
    peer_mean = sum(peer_advantages) / len(peer_advantages) if peer_advantages else 0.0
    if len(peer_advantages) > 1:
        peer_var = sum((x - peer_mean) ** 2 for x in peer_advantages) / (len(peer_advantages) - 1)
        peer_std = peer_var ** 0.5
    else:
        peer_std = 0.0
    stats = {
        "metric": "repo_ratio - author_ratio",
        "mean": mean,
        "std": std,
        "count": len(advantages),
        "min_std": max(1e-3, abs(mean) * 0.05),
        "reliable": len(advantages) >= MIN_HISTORY_FOR_Z,
        "peer": {
            "metric": "peer_ratio - author_ratio",
            "mean": peer_mean,
            "std": peer_std,
            "count": len(peer_advantages),
            "min_std": max(1e-3, abs(peer_mean) * 0.05),
            "reliable": len(peer_advantages) >= MIN_HISTORY_FOR_Z,
        },
    }

    baseline = Baseline(
        repo=repo.source,
        author=author_commits[0].author or author,
        language=language,
        head=repo.head_sha() if repo.is_git_repo() else "",
        created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        dicts=dicts,
        dict_meta=dict_meta,
        stats=stats,
        corpus=corpus,
        commit_count=len(author_commits),
        training=training,
        extra={"donors": donors, "author_key": author_commits[0].author_key,
               "peer_authors": [m.get("author") for m in peer_meta.values()]},
    )
    timings["total"] = time.perf_counter() - t0
    return baseline, timings


def _peer_dictionaries(
    commits: list[Commit], author_key: str, count: int = 2,
    min_commits: int = 5, min_bytes: int = 8 * 1024,
) -> tuple[dict[str, bytes], dict[str, dict]]:
    """One dictionary per active *other* author, for the peer comparison."""
    groups: dict[str, list[Commit]] = {}
    for c in commits[:2000]:
        if not c.author_key or c.author_key == author_key:
            continue
        if c.added_bytes() < MIN_SIGNAL_BYTES:
            continue
        groups.setdefault(c.author_key, []).append(c)

    ranked: list[tuple[str, list[Commit], int]] = []
    for key, cs in groups.items():
        if len(cs) < min_commits:
            continue
        samples = per_file_samples(cs)
        total = sum(len(s) for s in samples)
        if total < min_bytes:
            continue
        ranked.append((key, cs, total))
    ranked.sort(key=lambda item: -item[2])

    dicts: dict[str, bytes] = {}
    meta: dict[str, dict] = {}
    for i, (key, cs, total) in enumerate(ranked[:count], start=1):
        samples = per_file_samples(cs)
        fallback = sample_corpus(samples, max_bytes=48 * 1024)
        data, info = train_dictionary(chunk_samples(samples), DICT_SIZE_AUTHOR, fallback)
        info.update({"author": cs[0].author, "author_key": key,
                     "source": "peer_author", "commits": len(cs), "total_bytes": total})
        name = f"peer{i}"
        dicts[name] = data
        meta[name] = info
    return dicts, meta


def reference_dictionary() -> tuple[bytes, dict]:
    """Dictionary from the bundled illustrative reference corpus.

    This is *not* model output collected from a dataset. It is a small,
    project-authored sample of assistant-style code commentary, shipped so the
    third comparison bar is populated. The dashboard labels it
    "reference dictionary, illustrative" and it is never evidence of AI use.
    """
    data_path = Path(__file__).parent / "data" / "reference_style.txt"
    text = data_path.read_text(encoding="utf-8")
    raw = text.encode("utf-8")
    # The bundled corpus is small, so it is chunked and repeated to give zstd's
    # trainer enough material for a dictionary of the same size as the other
    # three. Repetition cannot add new register, it only size-matches the dict.
    chunk = 1024
    pieces = [raw[i:i + chunk] for i in range(0, len(raw), chunk)]
    pieces = [p for p in pieces if len(p) >= 64]
    samples = pieces * 48
    data, meta = train_dictionary(samples, DICT_SIZE_REFERENCE, raw)
    meta["source"] = "bundled_reference_corpus"
    meta["illustrative"] = True
    meta["corpus_bytes"] = len(raw)
    return data, meta
