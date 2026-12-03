"""Plain-text tables and JSON export."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .scoring import score_commit
from .baseline import Baseline
from .gitrepo import Commit

FLAG = "!!"


def _clip(text: str, width: int) -> str:
    text = str(text if text is not None else "")
    if len(text) <= width:
        return text
    return text[: max(0, width - 1)] + "…"


def table(headers: list[str], rows: list[list[str]], aligns: list[str] | None = None) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    aligns = aligns or ["l"] * len(headers)

    def fmt_row(cells: list[str]) -> str:
        parts = []
        for i, cell in enumerate(cells):
            cell = str(cell)
            if aligns[i] == "r":
                parts.append(cell.rjust(widths[i]))
            else:
                parts.append(cell.ljust(widths[i]))
        return "  ".join(parts).rstrip()

    lines = [fmt_row(headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt_row([str(c) for c in row]) for row in rows)
    return "\n".join(lines)


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def fmt_num(value, digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def print_score(result: dict, verbose: bool = True) -> None:
    status = result.get("status", "ok")
    marker = {"outlier": "⚠ DRIFT", "ok": "✓ ok", "insufficient_signal": "· insufficient signal",
              "insufficient_history": "· insufficient history"}.get(status, status)
    print(f"\n{result.get('label', 'result')}")
    print(f"  status        {marker}")
    print(f"  bytes         {result.get('bytes', 0)}")
    print(f"  message       {result.get('message', '')}")
    ratios = result.get("ratios") or {}
    if ratios:
        print(f"  author ratio  {pct(ratios.get('author'))}")
        print(f"  repo ratio    {pct(ratios.get('repo'))}")
        print(f"  generic ratio {pct(ratios.get('generic'))}")
        print(f"  reference     {pct(ratios.get('reference'))}  (reference dictionary, illustrative)")
        print(f"  peer ratio    {pct(ratios.get('peer'))}  (best-fitting other author)")
        print(f"  advantage     {fmt_num(result.get('advantage'), 4)}")
        print(f"  peer adv.     {fmt_num(result.get('peer_advantage'), 4)}")
        print(f"  z-score       {fmt_num(result.get('z_score'), 2)} (threshold ≤ -{result.get('threshold')})")
        if result.get("peer_z_score") is not None:
            print(f"  peer z-score  {fmt_num(result.get('peer_z_score'), 2)}")
        print(f"  NCD author    {fmt_num(result.get('ncd_author'), 4)}")

    breakdown = result.get("breakdown") or []
    if verbose and breakdown:
        print("\n  per-file breakdown")
        rows = []
        for b in breakdown:
            rows.append([
                _clip(b["path"], 46), b["bytes"], pct((b.get("ratios") or {}).get("author")),
                pct((b.get("ratios") or {}).get("repo")), fmt_num(b.get("z_score"), 2),
                FLAG if b.get("outlier") else "",
            ])
        print(_indent(table(["file", "bytes", "author", "repo", "z", ""], rows,
                            ["l", "r", "r", "r", "r", "l"]), 2))

    drivers = result.get("drivers") or []
    if verbose and drivers:
        print("\n  lines that fit the author dictionary worst")
        for d in drivers[:5]:
            print(f"    +{d['delta']:.3f}  {_clip(d['line'], 100)}")


def _indent(text: str, spaces: int) -> str:
    pad = " " * spaces
    return "\n".join(pad + line for line in text.splitlines())


def print_commit_table(results: list[dict]) -> None:
    rows = []
    for r in results:
        ratios = r.get("ratios") or {}
        rows.append([
            _clip((r.get("metadata") or {}).get("sha", "")[:8], 8),
            _clip((r.get("metadata") or {}).get("subject", ""), 44),
            r.get("bytes", 0), pct(ratios.get("author")), pct(ratios.get("repo")),
            fmt_num(r.get("z_score"), 2),
            "⚠ drift" if r.get("outlier") else ("· n/a" if r.get("z_score") is None else "ok"),
        ])
    print(table(["commit", "subject", "bytes", "author", "repo", "z", ""], rows,
                ["l", "l", "r", "r", "r", "r", "l"]))


def export_json(payload: dict, path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def build_commit_payload(
    baseline: Baseline,
    commits: list[Commit],
    threshold: float,
    timings: dict | None = None,
    max_commits: int = 80,
) -> dict:
    scored: list[dict] = []
    timeline: list[dict] = []
    details: dict[str, dict] = {}
    for commit in commits[:max_commits]:
        result = score_commit(baseline, commit, threshold=threshold)
        scored.append(result)
        if result["status"] == "insufficient_signal":
            continue
        ratios = result.get("ratios", {})
        timeline.append({
            "sha": commit.sha,
            "date": commit.date,
            "subject": commit.subject,
            "bytes": result["bytes"],
            "ratios": {
                "author": ratios.get("author", 0.0),
                "repo": ratios.get("repo", 0.0),
                "generic": ratios.get("generic", 0.0),
                "reference": ratios.get("reference", 0.0),
                "peer": ratios.get("peer", 0.0),
            },
            "advantage": result.get("advantage"),
            "z_score": result.get("z_score"),
            "outlier": result.get("outlier", False),
            "reliable": result.get("reliable", False),
        })
        details[commit.sha] = {
            "message": result.get("message", ""),
            "drivers": result.get("drivers", []),
            "breakdown": result.get("breakdown", []),
            "status": result.get("status"),
        }
    timeline.sort(key=lambda r: r["date"] or "")
    return {
        "schema": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo": baseline.repo,
        "author": baseline.author,
        "language": baseline.language,
        "baseline": {
            "created": baseline.created,
            "commits": baseline.commit_count,
            "stats": baseline.stats,
            "dict_meta": baseline.dict_meta,
            "timings": timings or {},
        },
        "threshold": threshold,
        "summary": {
            "commits": len(scored),
            "scored": len(timeline),
            "outliers": sum(1 for r in timeline if r["outlier"]),
            "insufficient_signal": sum(1 for r in scored if r["status"] == "insufficient_signal"),
        },
        "timeline": timeline,
        "details": details,
        "results": scored,
    }
