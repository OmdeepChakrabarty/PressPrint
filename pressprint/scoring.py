"""Drift scoring: compression ratios under several dictionaries, plus a Z-score."""

from __future__ import annotations

from .baseline import Baseline, MIN_HISTORY_FOR_Z
from .compress import compression_ratio, normalized_compression_distance
from .difftools import Diff
from .gitrepo import Commit
from .preprocess import MIN_SIGNAL_BYTES, byte_len, clean_added_text

DEFAULT_THRESHOLD = 2.5
MAX_INPUT_BYTES = 5 * 1024 * 1024
MIN_DRIVER_LINE_BYTES = 16


def _dict_ratios(text: str, baseline: Baseline) -> dict[str, float]:
    data = text.encode("utf-8")
    per = {name: compression_ratio(data, d) for name, d in baseline.dicts.items()}
    peers = {k: v for k, v in per.items() if k.startswith("peer")}
    out = {k: v for k, v in per.items() if not k.startswith("peer")}
    if peers:
        out["peer"] = min(peers.values())
    return out


def _zscore(advantage: float, baseline: Baseline, metric: str = "repo") -> tuple[float | None, bool]:
    stats = baseline.stats or {}
    if metric != "repo":
        stats = (stats.get(metric) or {})
    count = int(stats.get("count", 0))
    std = float(stats.get("std", 0.0))
    mean = float(stats.get("mean", 0.0))
    if count < MIN_HISTORY_FOR_Z:
        return None, False
    floor = float(stats.get("min_std", 1e-3))
    spread = max(std, floor)
    if spread <= 0:
        return None, False
    return (advantage - mean) / spread, True


def _drivers(text: str, baseline: Baseline, limit: int = 6) -> list[dict]:
    """Lines that compress relatively badly under the author dictionary."""
    author_dict = baseline.dicts.get("author")
    repo_dict = baseline.dicts.get("repo")
    if not author_dict or not repo_dict:
        return []
    scored: list[dict] = []
    seen: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if len(stripped.encode("utf-8")) < MIN_DRIVER_LINE_BYTES:
            continue
        if stripped in seen:
            continue
        seen.add(stripped)
        if len(stripped) > 400:
            stripped = stripped[:400]
        data = stripped.encode("utf-8")
        a = compression_ratio(data, author_dict)
        r = compression_ratio(data, repo_dict)
        scored.append({
            "line": stripped[:240],
            "delta": round(a - r, 4),
            "author_ratio": round(a, 4),
            "repo_ratio": round(r, 4),
        })
    scored.sort(key=lambda x: x["delta"], reverse=True)
    return scored[:limit]


def score_text(
    baseline: Baseline,
    text: str,
    threshold: float = DEFAULT_THRESHOLD,
    label: str = "text",
    include_drivers: bool = True,
    metadata: dict | None = None,
) -> dict:
    """Score arbitrary text against an author baseline."""
    cleaned = clean_added_text(text)
    nbytes = byte_len(cleaned)
    result: dict = {
        "label": label,
        "status": "ok",
        "bytes": nbytes,
        "lines": cleaned.count("\n") + 1 if cleaned else 0,
        "threshold": threshold,
        "author": baseline.author,
        "language": baseline.language,
        "baseline_commits": baseline.commit_count,
        "metadata": metadata or {},
    }
    if nbytes > MAX_INPUT_BYTES:
        cleaned = cleaned[:MAX_INPUT_BYTES]
        nbytes = byte_len(cleaned)
        result["truncated"] = True
        result["bytes"] = nbytes

    if nbytes < MIN_SIGNAL_BYTES:
        result["status"] = "insufficient_signal"
        result["message"] = (
            f"insufficient signal: {nbytes} bytes after preprocessing "
            f"(minimum {MIN_SIGNAL_BYTES}); aggregate more hunks or add text"
        )
        return result

    ratios = _dict_ratios(cleaned, baseline)
    author_ratio = ratios.get("author", 0.0)
    repo_ratio = ratios.get("repo", 0.0)
    advantage = repo_ratio - author_ratio
    z, reliable = _zscore(advantage, baseline)
    peer_ratio = ratios.get("peer")
    peer_advantage = (peer_ratio - author_ratio) if peer_ratio is not None else None
    peer_z, peer_reliable = (_zscore(peer_advantage, baseline, "peer")
                             if peer_advantage is not None else (None, False))

    data = cleaned.encode("utf-8")
    ncd_author = normalized_compression_distance(data, baseline.corpus) if baseline.corpus else None
    ncd_generic = None
    generic = baseline.dicts.get("generic")
    if generic and baseline.corpus:
        ncd_generic = normalized_compression_distance(data, baseline.corpus, generic)

    result.update({
        "ratios": {k: round(v, 5) for k, v in ratios.items()},
        "advantage": round(advantage, 5),
        "peer_advantage": round(peer_advantage, 5) if peer_advantage is not None else None,
        "peer_z_score": round(peer_z, 3) if peer_z is not None else None,
        "peer_reliable": peer_reliable,
        "ncd_author": round(ncd_author, 5) if ncd_author is not None else None,
        "ncd_generic": round(ncd_generic, 5) if ncd_generic is not None else None,
        "z_score": round(z, 3) if z is not None else None,
        "reliable": reliable,
        "outlier": bool(z is not None and z <= -threshold),
        "drift": round(max(0.0, -z), 3) if z is not None else None,
    })

    if not reliable:
        result["status"] = "insufficient_history"
        result["message"] = (
            f"insufficient history: {baseline.commit_count} commits with signal "
            f"(need {MIN_HISTORY_FOR_Z}); raw metrics only, no Z-score"
        )
    elif result["outlier"]:
        result["status"] = "outlier"
        result["message"] = (
            f"drift: this text compresses {abs(advantage):.4f} bytes/byte worse under "
            f"the author dictionary than the repo dictionary (z={z:.2f}, threshold {threshold})"
        )
    else:
        result["status"] = "ok"
        result["message"] = "consistent with the author's own history"

    if include_drivers:
        result["drivers"] = _drivers(cleaned, baseline)
    return result


def _aggregate(texts: list[str]) -> str:
    return "\n".join(t for t in texts if t)


def score_commit(
    baseline: Baseline,
    commit: Commit,
    threshold: float = DEFAULT_THRESHOLD,
    include_drivers: bool = True,
) -> dict:
    text = commit.added_text()
    result = score_text(
        baseline, text, threshold=threshold,
        label=f"{commit.sha[:10]} {commit.subject}",
        include_drivers=include_drivers,
        metadata={
            "sha": commit.sha, "date": commit.date, "author": commit.author,
            "email": commit.email, "subject": commit.subject,
            "files": len(commit.files),
        },
    )
    if result["status"] != "insufficient_signal":
        result["breakdown"] = _breakdown(baseline, commit.files, threshold, kind="file")
    return result


def _breakdown(
    baseline: Baseline, files: list[dict], threshold: float, kind: str = "file"
) -> list[dict]:
    rows: list[dict] = []
    author_dict = baseline.dicts.get("author")
    repo_dict = baseline.dicts.get("repo")
    for f in files:
        text = "\n".join(h["text"] for h in f.get("hunks", []))
        if len(text.encode("utf-8")) < MIN_SIGNAL_BYTES:
            continue
        data = text.encode("utf-8")
        a = compression_ratio(data, author_dict)
        r = compression_ratio(data, repo_dict)
        adv = r - a
        z, _ = _zscore(adv, baseline)
        peer_ratios = [compression_ratio(data, d) for k, d in baseline.dicts.items()
                       if k.startswith("peer")]
        shown = {k: round(compression_ratio(data, d), 4) for k, d in baseline.dicts.items()
                 if not k.startswith("peer")}
        if peer_ratios:
            shown["peer"] = round(min(peer_ratios), 4)
        rows.append({
            "kind": kind, "path": f["path"], "bytes": len(data),
            "ratios": shown,
            "advantage": round(adv, 4),
            "z_score": round(z, 2) if z is not None else None,
            "outlier": bool(z is not None and z <= -threshold),
        })
    rows.sort(key=lambda x: (x["advantage"]))
    return rows


def score_diff(
    baseline: Baseline,
    diff: Diff,
    threshold: float = DEFAULT_THRESHOLD,
    label: str = "diff",
    metadata: dict | None = None,
) -> dict:
    """Aggregate hunks across a PR/diff into one score, with per-file detail."""
    texts = [f.added_text for f in diff.files if f.added_text]
    result = score_text(
        baseline, _aggregate(texts), threshold=threshold, label=label,
        metadata={**(metadata or {}), "files": len(diff.files), "hunks": sum(len(f.hunks) for f in diff.files)},
    )
    if result["status"] != "insufficient_signal":
        files = [{"path": f.path, "hunks": [{"text": h.added_text, "header": h.header} for h in f.hunks]}
                 for f in diff.files]
        result["breakdown"] = _breakdown(baseline, files, threshold, kind="file")
        for row in result["breakdown"]:
            row["files_touched"] = 1
    return result


def score_history(baseline: Baseline, threshold: float = DEFAULT_THRESHOLD) -> list[dict]:
    """Timeline rows from the baseline's own training commits."""
    rows: list[dict] = []
    for item in baseline.training:
        z, reliable = None, False
        adv = item["advantage"]
        count = int(baseline.stats.get("count", 0))
        std = float(baseline.stats.get("std", 0.0))
        mean = float(baseline.stats.get("mean", 0.0))
        if count >= MIN_HISTORY_FOR_Z and max(std, baseline.stats.get("min_std", 1e-3)) > 0:
            z = (adv - mean) / max(std, baseline.stats.get("min_std", 1e-3))
            reliable = True
        row = {
            "sha": item["sha"], "date": item["date"], "subject": item["subject"],
            "bytes": item["bytes"],
            "ratios": {
                "author": round(item["author_ratio"], 4),
                "repo": round(item["repo_ratio"], 4),
                "generic": round(item.get("generic_ratio", 0.0), 4),
                "reference": round(item.get("reference_ratio", 0.0), 4),
                "peer": round(item["peer_ratio"], 4) if item.get("peer_ratio") is not None else None,
            },
            "advantage": round(adv, 4),
            "z_score": round(z, 2) if z is not None else None,
            "outlier": bool(z is not None and z <= -threshold),
            "reliable": reliable,
        }
        rows.append(row)
    return rows
