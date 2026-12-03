"""Public-repo evaluation: same-author commits vs injected other-author commits.

Protocol, per repository:

* pick the author with the most substantial commits (X);
* keep the newest 25% of X's commits as a held-out test set and train the
  dictionaries on the older 75%;
* build the repo dictionary from the rest of the repository, excluding the
  held-out commits and the injected author, so nothing scored leaks into a
  dictionary;
* inject every substantial commit by another author (Y) as the "drifted" class;
* compare the compression drift score against a character 4-gram similarity
  baseline on the same pairs.

Positive class = commits by Y (should look different). AUC 0.5 = coin flip.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

from .baseline import MIN_HISTORY_FOR_Z, Baseline, build_baseline
from .compress import compression_ratio
from .gitrepo import Commit, Repo
from .preprocess import MIN_SIGNAL_BYTES, clean_added_text
from .scoring import score_commit

DEFAULT_REPOS = ["pallets/click", "expressjs/express", "spf13/cobra"]
SIZE_BUCKETS = [(200, 500), (500, 2000), (2000, 10**9)]
NGRAM = 4
NGRAM_CORPUS_BYTES = 400_000


@dataclass
class Row:
    repo: str
    language: str
    label: int  # 1 = different author, 0 = same author
    sha: str
    subject: str
    bytes: int
    comp_repo: float
    comp_peer: float | None
    z_repo: float | None
    z_peer: float | None
    ngram: float
    flagged: bool


@dataclass
class RepoResult:
    repo: str
    language: str
    author_x: str
    author_y: str
    train_commits: int
    test_commits: int
    injected_commits: int
    build_seconds: float
    rows: list[Row] = field(default_factory=list)
    skipped: str | None = None


def _auc(positive: list[float], negative: list[float]) -> float | None:
    """Probability a positive score exceeds a negative score (ties count 1/2)."""
    if len(positive) < 3 or len(negative) < 3:
        return None
    wins = 0.0
    for p in positive:
        for n in negative:
            if p > n:
                wins += 1
            elif p == n:
                wins += 0.5
    return wins / (len(positive) * len(negative))


def _ngram_set(text: str, n: int = NGRAM) -> set[str]:
    compact = " ".join(text.split())
    return {compact[i:i + n] for i in range(max(0, len(compact) - n + 1))}


def _ngram_drift(text: str, corpus_grams: set[str]) -> float:
    grams = _ngram_set(text)
    if not grams:
        return 1.0
    return 1.0 - len(grams & corpus_grams) / len(grams)


def _score_row(baseline: Baseline, commit: Commit, label: int, repo_name: str,
               language: str, corpus_grams: set[str]) -> Row | None:
    text = commit.added_text()
    nbytes = len(text.encode("utf-8"))
    if nbytes < MIN_SIGNAL_BYTES:
        return None
    data = text.encode("utf-8")
    author = compression_ratio(data, baseline.dicts.get("author"))
    repo = compression_ratio(data, baseline.dicts.get("repo"))
    peer_dicts = [d for k, d in baseline.dicts.items() if k.startswith("peer")]
    peer = min((compression_ratio(data, d) for d in peer_dicts), default=None)

    # Reuse the scoring path so thresholds and Z-scores match the CLI exactly.
    result = score_commit(baseline, commit, threshold=2.5, include_drivers=False)

    comp_repo = repo - author
    comp_peer = (peer - author) if peer is not None else None
    return Row(
        repo=repo_name, language=language, label=label, sha=commit.sha,
        subject=commit.subject, bytes=nbytes,
        comp_repo=comp_repo, comp_peer=comp_peer,
        z_repo=result.get("z_score"), z_peer=result.get("peer_z_score"),
        ngram=_ngram_drift(clean_added_text(text), corpus_grams),
        flagged=bool(result.get("outlier")),
    )


def evaluate_repo(
    repo_arg: str,
    cache_dir: str | None = None,
    limit: int = 4000,
    threshold: float = 2.5,
    log=None,
) -> RepoResult:
    log = log or (lambda m: None)
    repo = Repo(repo_arg, cache_dir, log=log)
    commits = repo.load_commits(limit=limit)
    substantial = [c for c in commits if c.added_bytes() >= MIN_SIGNAL_BYTES]
    if not substantial:
        return RepoResult(repo_arg, "unknown", "", "", 0, 0, 0, 0.0,
                          skipped="no commits with >= 200 bytes of added text")

    groups: dict[str, list[Commit]] = {}
    for c in substantial:
        groups.setdefault(c.author_key, []).append(c)
    ranked = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    x_key, x_commits = ranked[0]
    if len(x_commits) < 16:
        return RepoResult(repo_arg, "unknown", x_commits[0].author, "", 0, 0, 0, 0.0,
                          skipped=f"top author has only {len(x_commits)} substantial commits")

    y_candidates = [(k, cs) for k, cs in ranked[1:] if len(cs) >= 5]
    if not y_candidates:
        return RepoResult(repo_arg, "unknown", x_commits[0].author, "", 0, 0, 0, 0.0,
                          skipped="no second author with >= 5 substantial commits")
    y_key, y_commits = max(y_candidates, key=lambda kv: len(kv[1]))

    # Newest 25% of X is held out. ``load_commits`` returns newest first.
    n_test = max(5, len(x_commits) // 4)
    test = x_commits[:n_test]
    train = x_commits[n_test:]
    if len(train) < 10:
        return RepoResult(repo_arg, "unknown", x_commits[0].author, y_commits[0].author,
                          0, 0, 0, 0.0, skipped="not enough training commits")

    cutoff = min(c.date for c in test)
    repo_dict_commits = [
        c for c in commits
        if not (c.author_key == x_key and c.date >= cutoff)
        and c.author_key != y_key
    ]

    started = time.perf_counter()
    baseline, timings = build_baseline(
        repo, x_key, cache_dir=cache_dir, limit=limit,
        train_commits=train, repo_dict_commits=repo_dict_commits, log=log,
    )
    build_seconds = time.perf_counter() - started

    corpus_text = "\n".join(c.added_text() for c in train)[:NGRAM_CORPUS_BYTES]
    corpus_grams = _ngram_set(corpus_text)

    rows: list[Row] = []
    for c in test:
        row = _score_row(baseline, c, 0, repo_arg, baseline.language, corpus_grams)
        if row:
            rows.append(row)
    for c in y_commits:
        row = _score_row(baseline, c, 1, repo_arg, baseline.language, corpus_grams)
        if row:
            rows.append(row)

    return RepoResult(
        repo=repo_arg, language=baseline.language,
        author_x=test[0].author if test else x_key,
        author_y=y_commits[0].author, train_commits=len(train),
        test_commits=len(test), injected_commits=len(y_commits),
        build_seconds=build_seconds, rows=rows,
    )


def _metric_aucs(rows: list[Row]) -> dict[str, float | None]:
    pos = [r for r in rows if r.label == 1]
    neg = [r for r in rows if r.label == 0]

    result: dict[str, float | None] = {}
    if not pos or not neg:
        return {"comp_repo": None, "comp_peer": None, "z_repo": None, "ngram": None}

    # comp_* are advantages: lower means more drift. z is already signed so
    # that a lower (more negative) value means drift.
    result["comp_repo"] = _auc(
        [-r.comp_repo for r in pos], [-r.comp_repo for r in neg]
    )
    if all(r.comp_peer is not None for r in rows):
        result["comp_peer"] = _auc(
            [-r.comp_peer for r in pos], [-r.comp_peer for r in neg]  # type: ignore[operator]
        )
    else:
        result["comp_peer"] = None
    if all(r.z_repo is not None for r in rows):
        result["z_repo"] = _auc(
            [-r.z_repo for r in pos], [-r.z_repo for r in neg]  # type: ignore[operator]
        )
    else:
        result["z_repo"] = None
    result["ngram"] = _auc([r.ngram for r in pos], [r.ngram for r in neg])
    return result


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _bucket_aucs(rows: list[Row]) -> list[tuple[str, float | None, int, int]]:
    out = []
    for low, high in SIZE_BUCKETS:
        subset = [r for r in rows if low <= r.bytes < high]
        pos = [r for r in subset if r.label == 1]
        neg = [r for r in subset if r.label == 0]
        label = f"{low}–{high if high < 10**9 else '∞'} B"
        auc = _auc([-r.comp_repo for r in pos], [-r.comp_repo for r in neg])
        out.append((label, auc, len(pos), len(neg)))
    return out


def _rates(rows: list[Row], threshold: float) -> tuple[float | None, float | None]:
    def rate(label: int) -> float | None:
        subset = [r for r in rows if r.label == label and r.z_repo is not None]
        if not subset:
            return None
        return sum(1 for r in subset if (r.z_repo or 0) <= -threshold) / len(subset)
    return rate(0), rate(1)


def _markdown(results: list[RepoResult], pooled: dict, elapsed: float,
              threshold: float, generated: str) -> str:
    lines: list[str] = []
    lines.append("# PressPrint evaluation\n")
    lines.append(
        "Same-author commits vs injected other-author commits, on public repositories, "
        "using the same code path as the CLI. Each author is compared only against "
        "their own history. This measures **style drift detection**, not AI-text detection.\n"
    )
    lines.append(f"Generated: {generated} · threshold: z ≤ −{threshold} · "
                 f"runtime: {elapsed:.0f}s\n")

    lines.append("## Protocol\n")
    lines.append(
        "- Per repo, the most active author is **X**. The newest 25% of X's commits "
        "(≥ 200 bytes each) are held out; dictionaries are trained on the older 75% only.\n"
        "- The repo-wide dictionary is built from the rest of the repository, excluding "
        "the held-out commits **and** the injected author, so no scored text leaks in.\n"
        "- The injected author **Y** is the next most active author; all of their "
        "substantial commits form the positive (drifted) class.\n"
        "- Positive class = Y. AUC 0.5 = chance. Scores are drift-oriented "
        "(higher = more unlike the author).\n"
        "- Character 4-gram baseline: drift = 1 − share of the commit's 4-grams that "
        "appear in X's training text.\n"
    )

    lines.append("## Results by repository\n")
    lines.append("| repo | language | author X | injected Y | X test | Y commits | "
                 "AUC compression | AUC peer dict | AUC char 4-gram | FPR @ threshold | TPR @ threshold | baseline build |")
    lines.append("| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in results:
        if r.skipped:
            lines.append(f"| {r.repo} | — | — | — | — | — | — | — | — | — | — | skipped: {r.skipped} |")
            continue
        aucs = _metric_aucs(r.rows)
        fpr, tpr = _rates(r.rows, threshold)
        lines.append(
            f"| {r.repo} | {r.language} | {r.author_x} | {r.author_y} | "
            f"{r.test_commits} | {r.injected_commits} | "
            f"{_fmt(aucs.get('comp_repo'))} | {_fmt(aucs.get('comp_peer'))} | "
            f"{_fmt(aucs.get('ngram'))} | "
            f"{'n/a' if fpr is None else f'{fpr:.0%}'} | "
            f"{'n/a' if tpr is None else f'{tpr:.0%}'} | {r.build_seconds:.2f}s |"
        )

    lines.append("\n### Pooled across all repositories\n")
    lines.append("| metric | AUC |\n| --- | ---: |")
    for key, label in (("comp_repo", "Compression vs repo dictionary"),
                       ("comp_peer", "Compression vs other-author dictionary"),
                       ("z_repo", "Z-score of compression drift"),
                       ("ngram", "Character 4-gram similarity")):
        lines.append(f"| {label} | {_fmt(pooled.get(key))} |")
    lines.append(f"\nPooled pairs: {pooled.get('positives', 0)} injected commits × "
                 f"{pooled.get('negatives', 0)} same-author commits.\n")

    lines.append("## Results by commit size\n")
    lines.append("| repo | size bucket | same-author | injected | AUC compression |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for r in results:
        if r.skipped:
            continue
        for label, auc, npos, nneg in _bucket_aucs(r.rows):
            lines.append(f"| {r.repo} | {label} | {nneg} | {npos} | {_fmt(auc)} |")

    lines.append("\n## Plain-language summary\n")
    comp = pooled.get("comp_repo")
    ngram = pooled.get("ngram")
    peer = pooled.get("comp_peer")
    if comp is None:
        lines.append("The evaluation did not produce enough scorable commits to compute AUC.\n")
    else:
        verdict = ("beats" if (ngram is not None and comp > ngram) else
                   "does not beat" if ngram is not None else "is compared against")
        lines.append(
            f"Pooled over the repositories that completed, the compression score has an AUC of "
            f"**{comp:.2f}** and the character 4-gram baseline has **{_fmt(ngram)}**, so compression "
            f"{verdict} the simpler baseline. An AUC of 0.5 is a coin flip and 1.0 is perfect "
            f"separation; these numbers mean the score separates 'this author' from 'another "
            f"author' at the stated rate, not that it identifies AI-written text.\n"
        )
        if peer is not None:
            if abs(peer - comp) < 0.01:
                relation = "about the same as"
            else:
                relation = "stronger than" if peer > comp else "weaker than"
            lines.append(
                f"Comparing against the best-fitting *other author's* dictionary gives AUC "
                f"**{peer:.2f}**, which is {relation} the repo-wide comparison on this data.\n"
            )
        small = [r for r in results if r.rows]
        lines.append(
            "The size breakdown shows where the method is weakest: short diffs have few bytes "
            "for the compressor to work with, so their scores are noisy. Treat every flag as a "
            "prompt to read the change, never as proof of anything. See Limitations in README.md.\n"
        )

    lines.append("## Reproduce\n")
    lines.append("```bash\npressprint eval --repos " + " ".join(r.repo for r in results) +
                 " --out EVAL.md\n```\n")
    return "\n".join(lines)


def run_evaluation(
    repos: list[str] | None = None,
    out: str = "EVAL.md",
    cache_dir: str | None = None,
    threshold: float = 2.5,
    limit: int = 4000,
    log=None,
) -> dict:
    log = log or (lambda m: None)
    repos = repos or DEFAULT_REPOS
    started = time.time()
    results: list[RepoResult] = []
    for repo in repos:
        log(f"[eval] {repo} ...")
        try:
            result = evaluate_repo(repo, cache_dir=cache_dir, limit=limit,
                                   threshold=threshold, log=log)
        except Exception as exc:  # noqa: BLE001 - one bad repo must not kill the run
            log(f"[eval] {repo} failed: {exc}")
            result = RepoResult(repo, "unknown", "", "", 0, 0, 0, 0.0, skipped=str(exc))
        results.append(result)
        if result.skipped:
            log(f"[eval] skipped: {result.skipped}")
        else:
            aucs = _metric_aucs(result.rows)
            log(f"[eval] done: AUC compression={_fmt(aucs.get('comp_repo'))} "
                f"ngram={_fmt(aucs.get('ngram'))} build={result.build_seconds:.2f}s")

    all_rows = [r for result in results for r in result.rows]
    pooled = _metric_aucs(all_rows)
    pooled["positives"] = sum(1 for r in all_rows if r.label == 1)
    pooled["negatives"] = sum(1 for r in all_rows if r.label == 0)

    generated = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    markdown = _markdown(results, pooled, time.time() - started, threshold, generated)
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")

    payload = {
        "generated": generated,
        "threshold": threshold,
        "repos": [
            {
                "repo": r.repo, "language": r.language, "author_x": r.author_x,
                "author_y": r.author_y, "train_commits": r.train_commits,
                "test_commits": r.test_commits, "injected_commits": r.injected_commits,
                "build_seconds": round(r.build_seconds, 3), "skipped": r.skipped,
                "aucs": _metric_aucs(r.rows) if r.rows else None,
            }
            for r in results
        ],
        "pooled": pooled,
        "rows": [
            {k: getattr(r, k) for k in
             ("repo", "language", "label", "sha", "bytes", "comp_repo",
              "comp_peer", "z_repo", "ngram", "flagged")}
            for r in all_rows
        ],
    }
    json_path = out_path.with_suffix(".json")
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    log(f"[eval] wrote {out_path} and {json_path}")
    return payload
