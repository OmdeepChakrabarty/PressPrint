"""GitHub Action export: a ready-to-paste workflow plus validation."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

WORKFLOW_TEMPLATE = """\
name: PressPrint drift check

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  pressprint:
    runs-on: ubuntu-latest
    steps:
      - name: Check out full history
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install PressPrint
        run: pip install __INSTALL_FROM__

      - name: Score this pull request
        id: score
        env:
          PRESSPRINT_GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          pressprint score-pr . \\
            --author "${{ github.event.pull_request.user.login }}" \\
            --pr "${{ github.event.pull_request.number }}" \\
            --repo-slug "${{ github.repository }}" \\
            --threshold __THRESHOLD__ \\
            --json pressprint.json \\
            --comment-out pressprint-comment.md \\
            --summary "$GITHUB_STEP_SUMMARY"
        continue-on-error: true

      - name: Comment on the pull request
        if: hashFiles('pressprint-comment.md') != ''
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: gh pr comment "${{ github.event.pull_request.number }}" --body-file pressprint-comment.md

      - name: Upload the JSON report
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: pressprint-report
          path: pressprint.json
          if-no-files-found: ignore
"""


def workflow_yaml(threshold: float = 2.5, install_from: str = "pressprint") -> str:
    return (
        WORKFLOW_TEMPLATE.replace("__THRESHOLD__", str(threshold))
        .replace("__INSTALL_FROM__", install_from)
    )


def validate_workflow(text: str) -> list[str]:
    """Return a list of problems; empty means structurally valid."""
    problems: list[str] = []
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f"invalid YAML: {exc}"]
    if not isinstance(doc, dict):
        return ["workflow must be a mapping"]
    if "on" not in doc and True not in doc:
        problems.append("missing 'on' trigger")
    triggers = doc.get("on", doc.get(True))
    if isinstance(triggers, dict) and "pull_request" not in triggers:
        problems.append("workflow does not trigger on pull_request")
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        problems.append("missing jobs")
        return problems
    for name, job in jobs.items():
        if not isinstance(job, dict) or "steps" not in job:
            problems.append(f"job {name} has no steps")
            continue
        if job.get("runs-on") is None:
            problems.append(f"job {name} has no runs-on")
        for i, step in enumerate(job["steps"]):
            if not isinstance(step, dict):
                problems.append(f"job {name} step {i} is not a mapping")
                continue
            if not ({"uses", "run"} & set(step)):
                problems.append(f"job {name} step {i} has neither 'uses' nor 'run'")
    run_text = json.dumps(doc)
    if "pressprint score-pr" not in run_text and "pressprint" not in run_text:
        problems.append("workflow never invokes pressprint")
    return problems


def write_workflow(
    out: str | Path, threshold: float = 2.5, install_from: str = "pressprint"
) -> Path:
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = workflow_yaml(threshold, install_from)
    problems = validate_workflow(text)
    if problems:
        raise ValueError("generated workflow failed validation: " + "; ".join(problems))
    path.write_text(text, encoding="utf-8")
    return path


def comment_markdown(result: dict, meta: dict | None = None) -> str:
    """PR comment body. Deliberately cautious wording."""
    status = result.get("status")
    ratios = result.get("ratios") or {}
    z = result.get("z_score")
    lines: list[str] = []
    if status == "outlier":
        lines.append("### PressPrint: drift from this author's own history")
    elif status == "insufficient_signal":
        lines.append("### PressPrint: insufficient signal")
    else:
        lines.append("### PressPrint: within this author's own range")

    lines.append("")
    lines.append(
        "PressPrint compares this change only against the same author's past commits. "
        "It flags style drift; it does not detect AI-generated text and a flag is not an accusation."
    )
    lines.append("")
    if ratios:
        lines.append("| measure | value |")
        lines.append("| --- | --- |")
        lines.append(f"| added bytes scored | {result.get('bytes', 0)} |")
        lines.append(f"| ratio under author dictionary | {(ratios.get('author') or 0) * 100:.1f}% |")
        lines.append(f"| ratio under repo dictionary | {(ratios.get('repo') or 0) * 100:.1f}% |")
        lines.append(f"| drift Z-score | {z:.2f} |" if z is not None else "| drift Z-score | n/a |")
        lines.append(f"| threshold | {result.get('threshold')} |")
        lines.append("")
    lines.append(f"_{result.get('message', '')}_")

    drivers = result.get("drivers") or []
    if drivers:
        lines.append("")
        lines.append("<details><summary>Lines that fit the author dictionary worst</summary>")
        lines.append("")
        for d in drivers[:5]:
            snippet = d["line"].replace("`", "'")
            lines.append(f"- `+{d['delta']:.3f}` {snippet}")
        lines.append("")
        lines.append("</details>")

    if meta:
        lines.append("")
        lines.append(
            f"<sub>Baseline: {meta.get('commit_count', '?')} commits by "
            f"{meta.get('author', 'the author')} · zstd dictionaries, training-free · "
            f"<a href=\"{meta.get('html_url', '')}\">workflow run</a></sub>"
        )
    return "\n".join(lines) + "\n"
