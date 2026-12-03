"""PressPrint command line interface."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import TAGLINE, __version__
from .action import comment_markdown, validate_workflow, workflow_yaml, write_workflow
from .baseline import Baseline, build_baseline, detect_language
from .dashboard import build_payload, serve, write_html
from .difftools import parse_unified_diff
from .github import GitHubError, fetch_pr, repo_slug
from .gitrepo import Commit, Repo, author_keys, cache_root
from .preprocess import MIN_SIGNAL_BYTES
from .report import (
    build_commit_payload,
    export_json,
    fmt_num,
    pct,
    print_commit_table,
    print_score,
    table,
)
from .scoring import DEFAULT_THRESHOLD, score_commit, score_diff, score_history, score_text

EXIT_OUTLIER = 2


def _log(msg: str) -> None:
    print(msg, file=sys.stderr)


def _baseline_dir(args) -> Path:
    if getattr(args, "baseline", None):
        return Path(args.baseline)
    root = cache_root(getattr(args, "cache_dir", None)) / "baselines"
    author = getattr(args, "author", "author")
    slug = Path(str(getattr(args, "repo", "repo"))).name or "repo"
    safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in f"{slug}-{author}")
    return root / safe


def _load_or_build(args, repo: Repo, timings_out: dict | None = None) -> Baseline:
    path = _baseline_dir(args)
    if (path / "meta.json").exists():
        return Baseline.load(path)
    _log(f"no baseline at {path}; building one ...")
    baseline, timings = build_baseline(
        repo, args.author, cache_dir=getattr(args, "cache_dir", None),
        limit=getattr(args, "limit", 4000), donors=getattr(args, "donors", None),
        log=_log,
    )
    baseline.save(path)
    _log(f"baseline saved to {path}")
    if timings_out is not None:
        timings_out.update(timings)
    _log(f"baseline build: {timings['total']:.2f}s (author dict {timings['author_dict']:.2f}s, "
         f"repo dict {timings['repo_dict']:.2f}s, generic dict {timings['generic_dict']:.2f}s)")
    return baseline


def _print_baseline_summary(baseline: Baseline, timings: dict | None = None) -> None:
    print(f"\nBaseline: {baseline.author}  ·  {baseline.repo}")
    print(f"  language        {baseline.language}")
    print(f"  commits         {baseline.commit_count}")
    print(f"  training rows   {baseline.stats.get('count', 0)} (>= {MIN_SIGNAL_BYTES} bytes)")
    print(f"  historical mean {fmt_num(baseline.stats.get('mean'), 4)}  "
          f"std {fmt_num(baseline.stats.get('std'), 4)}")
    print(f"  z-score usable  {'yes' if baseline.stats.get('reliable') else 'no (small history)'}")
    rows = []
    for name, meta in baseline.dict_meta.items():
        rows.append([name, meta.get("method", "?"), meta.get("sample_count", "—"),
                     len(baseline.dicts.get(name, b"")), meta.get("source", "—")])
    print()
    print(table(["dictionary", "method", "samples", "bytes", "source"], rows,
                ["l", "l", "r", "r", "l"]))
    if timings:
        print(f"\n  build time      {timings.get('total', 0):.2f}s "
              f"(parse {timings.get('parse', 0):.2f}s, author {timings.get('author_dict', 0):.2f}s, "
              f"repo {timings.get('repo_dict', 0):.2f}s, generic {timings.get('generic_dict', 0):.2f}s)")


def _maybe_json(payload: dict, path: str | None) -> None:
    if path:
        out = export_json(payload, path)
        _log(f"wrote JSON to {out}")


def _exit_for(result: dict, args) -> int:
    if getattr(args, "fail_on_outlier", False) and result.get("outlier"):
        return EXIT_OUTLIER
    return 0


def _write_summary(path: str | None, text: str) -> None:
    if not path:
        return
    target = Path(path)
    if path == "-" or path == os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------
# commands


def cmd_authors(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    commits = repo.load_commits(limit=args.limit)
    keys = author_keys(commits)
    rows = []
    for key, (name, email) in list(keys.items())[: args.top]:
        count = sum(1 for c in commits if c.author_key == key)
        rows.append([name, email, count])
    print(table(["author", "email", "commits"], rows, ["l", "l", "r"]))
    return 0


def cmd_build_baseline(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    started = time.perf_counter()
    baseline, timings = build_baseline(
        repo, args.author, cache_dir=args.cache_dir, limit=args.limit,
        donors=args.donors, log=_log,
    )
    out = Path(args.out) if args.out else _baseline_dir(args)
    baseline.save(out)
    elapsed = time.perf_counter() - started
    _print_baseline_summary(baseline, timings)
    print(f"\nSaved baseline to {out}")
    print(f"Measured baseline build: {timings['total']:.2f}s "
          f"(wall {elapsed:.2f}s; target < 3.0s on a cached repo)")
    payload = {"command": "build-baseline", "baseline_dir": str(out), "timings": timings,
               "meta": baseline.to_meta()}
    _maybe_json(payload, args.json)
    return 0


def cmd_score_commit(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    timings: dict = {}
    baseline = _load_or_build(args, repo, timings)
    commit = repo.commit_by_sha(args.commit)
    result = score_commit(baseline, commit, threshold=args.threshold)
    print(f"\nPressPrint · {baseline.author} · commit {commit.sha[:12]}")
    print_score(result, verbose=not args.quiet)
    payload = {"command": "score-commit", "repo": repo.source, "author": baseline.author,
               "baseline": {"commits": baseline.commit_count, "stats": baseline.stats,
                            "timings": timings},
               "result": result}
    _maybe_json(payload, args.json)
    return _exit_for(result, args)


def cmd_score_text(args) -> int:
    if not args.baseline:
        _log("score-text requires --baseline (build one with build-baseline, or pass --repo/--author)")
        return 1
    baseline = Baseline.load(args.baseline)
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8", errors="replace")
        label = Path(args.file).name
    elif args.text is not None:
        text = args.text
        label = "pasted text"
    else:
        text = sys.stdin.read()
        label = "stdin"
    if args.diff:
        parsed = parse_unified_diff(text)
        result = score_diff(baseline, parsed, threshold=args.threshold, label=label)
    else:
        result = score_text(baseline, text, threshold=args.threshold, label=label)
    print(f"\nPressPrint · {baseline.author} · {label}")
    print_score(result, verbose=not args.quiet)
    _maybe_json({"command": "score-text", "author": baseline.author, "result": result}, args.json)
    return _exit_for(result, args)


def _pr_diff(args) -> tuple[str, dict]:
    slug = args.repo_slug or repo_slug(args.repo)
    if not slug:
        try:
            slug = repo_slug(Repo(args.repo, args.cache_dir).remote_url())
        except Exception:  # noqa: BLE001
            slug = None
    if not slug:
        raise GitHubError("could not determine owner/repo; pass --repo-slug owner/repo")
    fetched = fetch_pr(slug, args.pr, token=args.token)
    return fetched["diff"], fetched["meta"]


def cmd_score_pr(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    timings: dict = {}
    baseline = _load_or_build(args, repo, timings)
    pr_meta: dict = {}

    if args.pr:
        diff_text, pr_meta = _pr_diff(args)
        diff = parse_unified_diff(diff_text)
        label = f"PR #{args.pr} {pr_meta.get('title', '')}".strip()
        result = score_diff(baseline, diff, threshold=args.threshold, label=label,
                            metadata={"pr": args.pr, "url": pr_meta.get("html_url", ""),
                                      "pr_author": pr_meta.get("user", "")})
        per_commit: list[dict] = []
    elif args.diff:
        text = sys.stdin.read() if args.diff == "-" else Path(args.diff).read_text(
            encoding="utf-8", errors="replace")
        diff = parse_unified_diff(text)
        result = score_diff(baseline, diff, threshold=args.threshold, label=Path(args.diff).name)
        per_commit = []
    elif args.range:
        commits = repo.commits_in_range(args.range)
        if not commits:
            _log(f"no commits in range {args.range}")
            return 1
        per_commit = [score_commit(baseline, c, threshold=args.threshold) for c in commits]
        combined = "\n".join(c.added_text() for c in commits)
        result = score_text(baseline, combined, threshold=args.threshold,
                            label=f"range {args.range} ({len(commits)} commits)",
                            metadata={"commits": len(commits)})
    else:
        _log("score-pr needs one of --pr, --diff or --range")
        return 1

    print(f"\nPressPrint · {baseline.author} · {result.get('label', '')}")
    print_score(result, verbose=not args.quiet)
    if per_commit:
        print("\nPer-commit scores")
        print_commit_table(per_commit)

    summary = comment_markdown(result, {
        "author": baseline.author, "commit_count": baseline.commit_count,
        "html_url": pr_meta.get("html_url", ""),
    })
    if args.comment_out:
        Path(args.comment_out).write_text(summary, encoding="utf-8")
        _log(f"wrote PR comment body to {args.comment_out}")
    _write_summary(args.summary, summary)

    payload = {
        "command": "score-pr", "repo": repo.source, "author": baseline.author,
        "pr": pr_meta or ({"number": args.pr} if args.pr else None),
        "baseline": {"commits": baseline.commit_count, "stats": baseline.stats,
                     "timings": timings},
        "result": result, "per_commit": per_commit,
    }
    _maybe_json(payload, args.json)
    return _exit_for(result, args)


def cmd_report(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    timings: dict = {}
    baseline = _load_or_build(args, repo, timings)
    commits = repo.load_commits(author=args.author, limit=args.repo_limit)
    payload = build_commit_payload(baseline, commits, args.threshold, timings,
                                   max_commits=args.max_commits)
    out = Path(args.out or "pressprint-report.html")
    payload["static"] = True
    write_html(payload, out)
    print(f"\nPressPrint report · {baseline.author} · {baseline.language}")
    print(f"  commits scored  {payload['summary']['scored']}")
    print(f"  outliers        {payload['summary']['outliers']}")
    print(f"  flagged below   z <= -{args.threshold}")
    print(f"  report          {out.resolve()}")
    print(f"\nOpen it with:  xdg-open {out}  (or just double-click the file)")

    timeline = payload["timeline"]
    if timeline:
        rows = []
        for r in timeline[-args.max_commits:]:
            rows.append([r["sha"][:8], (r["subject"] or "")[:44], r["bytes"],
                         pct(r["ratios"]["author"]), pct(r["ratios"]["repo"]),
                         fmt_num(r["z_score"], 2), "⚠ drift" if r["outlier"] else "ok"])
        print()
        print(table(["commit", "subject", "bytes", "author", "repo", "z", ""], rows,
                    ["l", "l", "r", "r", "r", "r", "l"]))
    _maybe_json(payload, args.json)
    return 0


def cmd_dashboard(args) -> int:
    repo = Repo(args.repo, args.cache_dir, log=_log)
    timings: dict = {}
    baseline = _load_or_build(args, repo, timings)
    commits = repo.load_commits(author=args.author, limit=args.repo_limit)
    payload = build_commit_payload(baseline, commits, args.threshold, timings,
                                   max_commits=args.max_commits)
    payload["static"] = False
    serve(baseline, payload, host=args.host, port=args.port, threshold=args.threshold)
    return 0


def cmd_export_action(args) -> int:
    out = write_workflow(args.out, threshold=args.threshold, install_from=args.install_from)
    text = out.read_text(encoding="utf-8")
    problems = validate_workflow(text)
    print(f"Wrote {out} ({len(text.splitlines())} lines)")
    print("Validation: " + ("OK - valid YAML, pull_request trigger, steps present"
                            if not problems else "; ".join(problems)))
    if args.stdout:
        print()
        print(text)
    return 0 if not problems else 1


def cmd_eval(args) -> int:
    from .eval import run_evaluation
    run_evaluation(repos=args.repos, out=args.out, cache_dir=args.cache_dir,
                   threshold=args.threshold, limit=args.limit, log=_log)
    return 0


# --------------------------------------------------------------------------
# parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pressprint",
        description=TAGLINE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  pressprint authors pallets/click\n"
            "  pressprint build-baseline pallets/click --author davidism\n"
            "  pressprint score-commit pallets/click --author davidism --commit HEAD\n"
            "  pressprint score-pr . --author someone --pr 123\n"
            "  pressprint score-text --baseline baselines/me --file draft.md\n"
            "  pressprint report pallets/click --author davidism --out report.html\n"
            "  pressprint dashboard pallets/click --author davidism --port 8000\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"pressprint {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--cache-dir", default=None, help="cache directory (default ~/.cache/pressprint)")
        p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                       help="drift Z-score threshold (default 2.5)")
        p.add_argument("--json", default=None, help="write JSON output to this path")

    def repo_args(p, author_required=True):
        p.add_argument("repo", help="local path or GitHub repository")
        p.add_argument("--author", required=author_required, help="git author name or email")

    p = sub.add_parser("authors", help="list the most active authors in a repo")
    p.add_argument("repo")
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--cache-dir", default=None)
    p.set_defaults(func=cmd_authors)

    p = sub.add_parser("build-baseline", help="train zstd dictionaries for one author")
    repo_args(p)
    p.add_argument("--out", default=None)
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--donors", nargs="*", default=None,
                   help="repos used for the generic dictionary (owner/name or URLs)")
    common(p)
    p.set_defaults(func=cmd_build_baseline)

    p = sub.add_parser("score-commit", help="score one commit against an author baseline")
    repo_args(p)
    p.add_argument("--commit", required=True, help="commit sha or ref")
    p.add_argument("--baseline", default=None)
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--donors", nargs="*", default=None)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--fail-on-outlier", action="store_true")
    common(p)
    p.set_defaults(func=cmd_score_commit)

    p = sub.add_parser("score-pr", help="score a GitHub PR, a diff file or a commit range")
    repo_args(p)
    p.add_argument("--pr", type=int, default=None, help="pull request number (uses GitHub API)")
    p.add_argument("--repo-slug", default=None, help="owner/repo for the API call")
    p.add_argument("--token", default=None, help="GitHub token (default: env var)")
    p.add_argument("--diff", default=None, help="path to a unified diff, or - for stdin")
    p.add_argument("--range", default=None, help="git revision range, e.g. main..feature")
    p.add_argument("--baseline", default=None)
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--donors", nargs="*", default=None)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--json", default=None)
    p.add_argument("--comment-out", default=None, help="write a PR comment body to this file")
    p.add_argument("--summary", default=None, help="append markdown to this file, e.g. GITHUB_STEP_SUMMARY")
    p.add_argument("--fail-on-outlier", action="store_true")
    p.add_argument("--cache-dir", default=None)
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    p.set_defaults(func=cmd_score_pr)

    p = sub.add_parser("score-text", help="score pasted text, a file or a diff")
    p.add_argument("--baseline", required=False, default=None)
    p.add_argument("--author", default=None)
    p.add_argument("--file", default=None)
    p.add_argument("--text", default=None)
    p.add_argument("--diff", action="store_true", help="treat the input as a unified diff")
    p.add_argument("--json", default=None)
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--fail-on-outlier", action="store_true")
    p.set_defaults(func=cmd_score_text)

    p = sub.add_parser("report", help="build a self-contained HTML report")
    repo_args(p)
    p.add_argument("--baseline", default=None)
    p.add_argument("--out", default="pressprint-report.html")
    p.add_argument("--max-commits", type=int, default=60)
    p.add_argument("--repo-limit", type=int, default=200)
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--donors", nargs="*", default=None)
    common(p)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("dashboard", help="serve the interactive dashboard locally")
    repo_args(p)
    p.add_argument("--baseline", default=None)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--max-commits", type=int, default=60)
    p.add_argument("--repo-limit", type=int, default=200)
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--donors", nargs="*", default=None)
    common(p)
    p.set_defaults(func=cmd_dashboard)

    p = sub.add_parser("export-action", help="write a GitHub Actions workflow")
    p.add_argument("--out", default=".github/workflows/pressprint.yml")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    p.add_argument("--install-from", default="pressprint",
                   help="pip requirement, e.g. 'git+https://github.com/you/PressPrint.git@main'")
    p.add_argument("--stdout", action="store_true")
    p.set_defaults(func=cmd_export_action)

    p = sub.add_parser("eval", help="run the public-repo evaluation and write EVAL.md")
    p.add_argument("--repos", nargs="*", default=None)
    p.add_argument("--out", default="EVAL.md")
    p.add_argument("--cache-dir", default=None)
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    p.add_argument("--limit", type=int, default=4000)
    p.set_defaults(func=cmd_eval)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (GitHubError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
