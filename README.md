# PressPrint

> **PressPrint flags commits that don't compress like their author, using a zstd dictionary built from the author's own history. It's training-free and GPU-free.**

PressPrint ingests any Git repository, builds a compression baseline from one
author's own commits in about a second, and scores new commits, pull requests or
pasted text for **stylistic drift** from that author.

It is a review *prompt*, not a verdict. It never claims to detect AI-generated
text: each author is compared only to themselves, and a flag means "this does not
look like your past work — read it", not "this was written by a machine".

---

## Why

Two failure modes show up before tests do:

- **Maintainer-trust abuse, XZ-style** — a long-time contributor gradually ships
  code whose style, intent and review surface no longer match their history.
- **Unreviewed AI-injected pull requests** — a contributor pastes a large change
  that is fluent but does not share their vocabulary, naming habits or rhythm.

Neural authorship detectors are a poor fit: they produce false positives (often
on non-native English speakers), work badly on code, need GPUs and training data,
and cannot explain themselves in a review thread.

## The core insight, in plain words

A compressor is an implicit statistical language model. Text that shares
vocabulary, syntax and rhythm with a baseline compresses better against it.
**Normalized Compression Distance** (Cilibrasi & Vitányi) turns that into a
distance with zero training. PressPrint uses zstd's built-in dictionary trainer,
so the only thing "learned" is a byte-level frequency table — no weights, no
gradients, no GPU.

## How it works

1. **Read the author's history.** For a repo and an author, PressPrint extracts
   the lines that author *added*, per commit and per hunk, using `git log -p`.
   Binary files, lockfiles, vendored/generated code and license banners are
   stripped.
2. **Build dictionaries.** zstd's dictionary trainer produces:
   - an **author dictionary** from that author's commits,
   - a **repo dictionary** from the whole repository (so a score reflects style,
     not "this touches a different module"),
   - **peer dictionaries** from up to two other active authors,
   - a **generic dictionary** from small donor repos in the same language,
   - a **reference dictionary** from a bundled, clearly-labelled illustrative
     corpus (never evidence of AI authorship).
3. **Score the change.** Compress the new text under each dictionary. The primary
   measure is `advantage = repo_ratio − author_ratio` (compressed bytes per input
   byte). Positive means the author dictionary fits better than the repo average.
4. **Compute a Z-score** of that advantage against the author's *own* historical
   distribution, and flag when `z ≤ −2.5` (configurable). The flag is one-sided:
   unusually *good* fit is not interesting.
5. **Explain it.** PressPrint lists the lines and files that fit the author
   dictionary worst, and shows all dictionary ratios side by side.

**Minimum signal:** less than 200 bytes of added text after preprocessing is
reported as `insufficient signal`, not scored. Hunks in a PR are aggregated to
reach the window.

## Install

```bash
git clone <this repo> && cd PressPrint
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/pressprint --version
```

Python 3.10+. Dependencies: `zstandard`, `PyYAML`. No GPU, no model downloads.

## Quick start

```bash
# Who has enough history in this repo?
pressprint authors pallets/click --top 8

# Build and cache a baseline (zstd dictionaries + Z-score statistics)
pressprint build-baseline pallets/click --author davidism

# Score one commit against that author
pressprint score-commit pallets/click --author davidism --commit 8847720

# Score a real GitHub pull request (uses the REST API, token optional)
export PRESSPRINT_GITHUB_TOKEN=ghp_...      # optional, avoids rate limits
pressprint score-pr pallets/click --author davidism --pr 3921

# Score a pasted diff, a file or stdin
pressprint score-pr . --author you --diff changes.diff
pressprint score-text --baseline ~/.cache/pressprint/baselines/click-davidism \
  --file draft.md
pressprint score-text --baseline ~/.cache/pressprint/baselines/click-davidism \
  --text "Some prose to compare against this author's style."

# Every command supports --json out.json and --threshold N.
```

Example output (real run on `pallets/click`):

```
PressPrint · David Lord · sample.diff

sample.diff
  status        ✓ ok
  bytes         518
  message       consistent with the author's own history
  author ratio  22.0%
  repo ratio    21.4%
  generic ratio 19.5%
  reference     33.4%  (reference dictionary, illustrative)
  peer ratio    21.4%  (best-fitting other author)
  advantage     -0.0058
  z-score       -0.56 (threshold ≤ -2.5)
```

### Measured baseline build time

Measured on this machine with a warm parse cache (a real run, not an estimate):

| repo | language | author commits | build time |
| --- | --- | ---: | ---: |
| `spf13/cobra` | Go | 54 | **0.21 s** |
| `pallets/click` | Python | 326 | **0.87 s** |
| `expressjs/express` | JavaScript | 1,161 | **2.51 s** |

The first run for a remote URL also clones the repository (1–3 s and up
depending on network), and the first parse of a large history takes a few
seconds; both are cached under `~/.cache/pressprint` (override with
`--cache-dir` or `PRESSPRINT_CACHE`). The build itself — dictionary training plus
statistics — is the number above.

## Dashboard

Two modes, both free:

```bash
# 1. Self-contained HTML report (no server, no CDN, no network calls)
pressprint report pallets/click --author davidism --out pressprint-report.html

# 2. Live dashboard with a scoring box for pasted text
pressprint dashboard pallets/click --author davidism --port 8000
# open http://127.0.0.1:8000
```

The report shows a commit timeline with drift Z-scores and highlighted outliers,
per-commit side-by-side bars (author vs repo vs other-author vs generic vs
reference dictionary), an explanation of which lines fit the author dictionary
worst, and a live scoring box when served by `pressprint dashboard`.

The HTML is a single file with inline CSS/JS, so it can be published on any free
static host (GitHub Pages, Netlify, a Hugging Face static Space). **No hosted
instance is linked here**: publishing needs an account and token that this run did
not have, so the one-command local run above is the supported path. See
`DECISIONS.md`.

## GitHub Action

```bash
pressprint export-action --out .github/workflows/pressprint.yml
```

The generated workflow (validated by the CLI and by the test suite) runs on
`pull_request`, checks out full history, installs PressPrint, builds a baseline
from the PR author's commits, scores the PR diff through the GitHub API, writes a
Markdown summary to the job summary, and posts a single explanatory comment.
It does **not** fail the build by default — drift is a review prompt.

Notes:

- `permissions: pull-requests: write` is required for the comment step.
- `fetch-depth: 0` is required: the baseline needs the author's history.
- Until PressPrint is on PyPI, pass
  `--install-from "git+https://github.com/<you>/PressPrint.git@main"`.
- Add `--fail-on-outlier` to the generated command if you want a non-zero exit
  on drift (the CLI then exits with code 2).

## Evaluation

Run it yourself:

```bash
pressprint eval --repos pallets/click expressjs/express spf13/cobra --out EVAL.md
```

Protocol: for each repo, the most active author is **X**; the newest 25% of X's
commits are held out and dictionaries are trained on the older 75%. The next most
active author **Y** is injected as the "drifted" class. The repo dictionary
excludes both the held-out commits and Y, so nothing scored leaks into a
dictionary. Full method and per-size tables are in [`EVAL.md`](EVAL.md).

| repo | language | author X | injected Y | AUC compression | AUC char 4-gram | FPR | TPR |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| pallets/click | Python | Armin Ronacher | David Lord | 0.94 | 0.92 | 0% | 32% |
| expressjs/express | JavaScript | TJ Holowaychuk | Douglas C. Wilson | 0.76 | 0.79 | 4% | 22% |
| spf13/cobra | Go | Albert Nigmatzianov | Steve Francia | 0.57 | 0.42 | 0% | 0% |
| **pooled** | | | | **0.77** | **0.81** | | |

**Honest result:** compression does **not** beat the character 4-gram baseline on
this data (0.77 vs 0.81 pooled AUC). It wins clearly on Python (0.94), loses
narrowly on JavaScript, and beats the 4-gram baseline on the small Go sample
(0.57 vs 0.42) while both are weak there. At the default threshold the detector is
very conservative: it flags 0–4% of same-author commits and 0–32% of injected
commits.

Why keep it despite losing on AUC? It is training-free, CPU-only, dependency-light,
explainable line by line, and its errors have a different shape from n-gram
similarity — which makes it useful as one signal next to tests and review, not as
a replacement for either. This is reported because it is true, not because it
flatters the project.

## Command reference

| command | what it does |
| --- | --- |
| `authors REPO` | list active authors and commit counts |
| `build-baseline REPO --author A` | train dictionaries, save `meta.json` + `.zdict` files |
| `score-commit REPO --author A --commit SHA` | score one commit |
| `score-pr REPO --author A (--pr N \| --diff F \| --range A..B)` | score a PR or diff, aggregate hunks |
| `score-text --baseline DIR (--text \| --file \| --diff)` | score pasted text, a document or a diff |
| `report REPO --author A --out report.html` | static self-contained dashboard |
| `dashboard REPO --author A --port 8000` | local live dashboard + scoring endpoint |
| `export-action --out .github/workflows/pressprint.yml` | generate and validate a workflow |
| `eval --repos ... --out EVAL.md` | run the public-repo evaluation |

Global environment variables: `PRESSPRINT_CACHE` (cache directory),
`PRESSPRINT_GITHUB_TOKEN` / `GITHUB_TOKEN` / `GH_TOKEN` (higher API limits).

## Limitations

- **Very short commits.** Under 200 bytes there is not enough signal; longer than
  that, short diffs are still noisy (see the size buckets in `EVAL.md`).
- **New contributors with little history.** Fewer than 5 commits with signal means
  no Z-score at all (`insufficient history`); with 5–15 commits the Z-score is
  statistically fragile. Prefer the raw ratios.
- **Topic shift.** A legitimate commit that introduces a new subsystem, language
  or documentation genre can look like drift. The repo dictionary reduces this,
  but does not remove it.
- **Adversarial mimicry.** Anyone who deliberately copies an author's style will
  defeat this, and compression-based methods are not robust to a knowledgeable
  attacker.
- **Z-score unreliability on small histories.** The mean/std are estimated from
  the author's own past commits; heavy-tailed histories (a few huge commits) make
  the threshold unstable. It is a heuristic, not a statistical guarantee.
- **Repo-coverage bias.** The repo dictionary is trained on recent commits of the
  same repository; a repo with mixed languages or vendored content will produce
  weaker comparisons.
- **Not a detector.** PressPrint does not identify AI-generated text, authorship,
  intent or malware. It compares a contribution to the same author's history.
  Never use a flag as an accusation.

## Layout

```
pressprint/          CLI, git ingestion, preprocessing, zstd dictionaries,
                     scoring, report/dashboard, GitHub Action export, evaluation
pressprint/data/     bundled illustrative reference corpus
tests/               unit + integration tests (synthetic git repo, CLI, HTML)
EVAL.md              evaluation report and per-size breakdown (EVAL.json: raw rows)
DECISIONS.md         every judgement call with reason and alternatives
RESOURCES_USED.md    third-party resources cherry-picked, and what was skipped
```

## License

MIT.
