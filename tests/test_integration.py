"""Integration tests: synthetic git repo, baseline, scoring, CLI and dashboard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from pressprint.action import validate_workflow, workflow_yaml
from pressprint.baseline import Baseline, build_baseline
from pressprint.gitrepo import Repo, parse_git_log
from pressprint.scoring import score_commit, score_text

ALICE_BODY = """\
def parse_configuration(path):
    \"\"\"Read configuration values from disk and normalise the keys.\"\"\"
    values = {{}}
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def merge_configuration(base, override):
    \"\"\"Merge two configuration mappings, preferring override values.\"\"\"
    merged = dict(base)
    merged.update(override)
    return merged
"""

BOB_BODY = """\
const cfg = require('./cfg');
function readCfg(p) {{
  const out = {{}};
  cfg.lines(p).forEach(l => {{ const [k,v] = l.split('='); out[k.trim()] = v.trim(); }});
  return out;
}}
function mergeCfg(a, b) {{ return Object.assign({{}}, a, b); }}
"""


def _git(repo: Path, *args: str, name: str | None = None, email: str | None = None) -> str:
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_DATE": "2024-01-01T00:00:00+00:00",
                "GIT_COMMITTER_DATE": "2024-01-01T00:00:00+00:00"})
    cmd = ["git"]
    if name and email:
        cmd += ["-c", f"user.name={name}", "-c", f"user.email={email}"]
    return subprocess.run(cmd + list(args), cwd=repo, check=True, capture_output=True,
                          text=True, env=env).stdout


@pytest.fixture(scope="module")
def sample_repo(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("repo")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "alice@example.com")
    _git(root, "config", "user.name", "Alice")
    for i in range(10):
        body = ALICE_BODY.format() + f"\n# revision {i}\n" + "x = 1\n" * 8
        (root / f"module_{i}.py").write_text(body)
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", f"alice change {i}",
             name="Alice", email="alice@example.com")
    for i in range(8):
        body = BOB_BODY.format() + f"\n// revision {i}\n"
        (root / f"script_{i}.js").write_text(body)
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", f"bob change {i}",
             name="Bob", email="bob@example.com")
    # A tiny commit to exercise the minimum window.
    (root / "tiny.txt").write_text("hi")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "tiny", name="Alice", email="alice@example.com")
    return root


def test_parse_git_log_extracts_files(sample_repo):
    raw = subprocess.run(
        ["git", "log", "--no-merges", "-p", "-U0", "--date=iso-strict",
         "--pretty=format:%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%s", "--max-count=5"],
        cwd=sample_repo, capture_output=True, text=True, check=True,
    ).stdout
    commits = parse_git_log(raw)
    assert len(commits) == 5
    assert all(c.sha and c.author for c in commits)
    assert any(c.files for c in commits)


def test_build_baseline_and_score(sample_repo, tmp_path):
    repo = Repo(str(sample_repo), tmp_path / "cache")
    commits = repo.load_commits(author="alice", limit=100)
    assert len(commits) == 11
    baseline, timings = build_baseline(repo, "alice", cache_dir=tmp_path / "cache",
                                       donors=[], log=lambda m: None)
    assert baseline.dicts["author"]
    assert baseline.dicts["repo"]
    assert baseline.dicts["author"] != baseline.dicts["repo"]
    assert baseline.stats["count"] >= 5
    assert timings["total"] > 0

    saved = baseline.save(tmp_path / "baseline")
    loaded = Baseline.load(saved)
    assert len(loaded.dicts["author"]) == len(baseline.dicts["author"])
    assert loaded.stats["mean"] == pytest.approx(baseline.stats["mean"])

    alice_commit = repo.load_commits(author="alice", limit=100)[1]
    result = score_commit(loaded, alice_commit, threshold=2.5)
    assert result["status"] in {"ok", "outlier"}
    assert result["bytes"] >= 200
    assert 0 < result["ratios"]["author"] < 1.5
    assert {"author", "repo", "generic", "reference"} <= set(result["ratios"])
    if "peer" in result["ratios"]:
        assert result["ratios"]["peer"] > 0

    bob_commit = repo.load_commits(author="bob", limit=100)[0]
    bob_result = score_commit(loaded, bob_commit, threshold=2.5)
    assert bob_result["bytes"] >= 200
    assert bob_result["advantage"] is not None


def test_insufficient_signal(sample_repo, tmp_path):
    repo = Repo(str(sample_repo), tmp_path / "cache")
    baseline, _ = build_baseline(repo, "alice", cache_dir=tmp_path / "cache", donors=[])
    result = score_text(baseline, "too small")
    assert result["status"] == "insufficient_signal"
    assert "insufficient signal" in result["message"]
    assert "ratios" not in result


def test_insufficient_history():
    from pressprint.baseline import Baseline
    baseline = Baseline(
        repo="x", author="Solo", language="text", head="", created="",
        dicts={"author": b"abcdef" * 100, "repo": b"abcdef" * 100},
        dict_meta={}, stats={"count": 1, "mean": 0.0, "std": 0.0},
        corpus=b"some corpus text " * 50, commit_count=1,
    )
    result = score_text(baseline, "word " * 200)
    assert result["status"] == "insufficient_history"
    assert result["z_score"] is None
    assert not result["outlier"]


def test_cli_end_to_end(sample_repo, tmp_path):
    cache = tmp_path / "cache"
    baseline_dir = tmp_path / "baseline"
    env = dict(os.environ, PRESSPRINT_CACHE=str(cache))
    base_cmd = [sys.executable, "-m", "pressprint"]

    built = subprocess.run(
        base_cmd + ["build-baseline", str(sample_repo), "--author", "alice",
                    "--out", str(baseline_dir), "--donors", "--cache-dir", str(cache)],
        capture_output=True, text=True, env=env,
    )
    assert built.returncode == 0, built.stderr
    assert (baseline_dir / "meta.json").exists()

    scored = subprocess.run(
        base_cmd + ["score-commit", str(sample_repo), "--author", "alice",
                    "--commit", "HEAD", "--baseline", str(baseline_dir),
                    "--cache-dir", str(cache), "--json", str(tmp_path / "score.json")],
        capture_output=True, text=True, env=env,
    )
    assert scored.returncode == 0, scored.stderr
    payload = json.loads((tmp_path / "score.json").read_text())
    assert payload["result"]["status"] == "insufficient_signal"

    report = subprocess.run(
        base_cmd + ["report", str(sample_repo), "--author", "alice",
                    "--baseline", str(baseline_dir), "--out", str(tmp_path / "report.html"),
                    "--cache-dir", str(cache)],
        capture_output=True, text=True, env=env,
    )
    assert report.returncode == 0, report.stderr
    html = (tmp_path / "report.html").read_text()
    assert "PressPrint" in html
    assert "__PRESSPRINT_DATA__" not in html
    assert '"timeline"' in html


def test_workflow_yaml_is_valid():
    text = workflow_yaml(threshold=2.5, install_from="pressprint")
    doc = yaml.safe_load(text)
    # PyYAML resolves the unquoted key ``on`` to True (YAML 1.1); GitHub treats
    # it as the string it is. Accept either spelling in the assertion.
    trigger = doc.get("on", doc.get(True))
    assert "pull_request" in trigger
    assert "pressprint" in doc["jobs"]
    assert validate_workflow(text) == []


def test_workflow_detects_missing_steps():
    problems = validate_workflow("name: x\non: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n")
    assert any("pull_request" in p or "steps" in p for p in problems)


def test_score_text_rejects_enormous_input(sample_repo, tmp_path):
    repo = Repo(str(sample_repo), tmp_path / "cache")
    baseline, _ = build_baseline(repo, "alice", cache_dir=tmp_path / "cache", donors=[])
    result = score_text(baseline, "word " * 2_000_000)
    assert result["truncated"] is True
    assert result["bytes"] <= 5 * 1024 * 1024
