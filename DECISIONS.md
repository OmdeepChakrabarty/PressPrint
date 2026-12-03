# Decisions

Every non-obvious choice, with a one-line reason and the alternative(s) that were
rejected. This project was built headlessly: where the brief left a choice open,
the most defensible option was taken and recorded here.

## Product framing

1. **Never claim to detect AI text.** All copy (CLI, HTML, README, comment
   template) says "deviates from this author's own history". Reason: neural
   authorship detection is unreliable and harmful when wrong; the brief's framing
   rules require it. Alternative rejected: a score labelled "AI probability".

2. **Say "training-free", not "parameter-free".** A zstd dictionary contains no
   learned parameters in the model sense, but the trainer does build a frequency
   table. Reason: accuracy. Alternative rejected: "parameter-free", which would be
   misleading.

3. **Descriptions of the motivating risk use "maintainer-trust abuse, XZ-style".**
   Reason: the XZ incident was a long con by a trusted contributor, not a
   compromised account, and wording matters. Alternative rejected: "compromised
   maintainer account".

## Core method

4. **Use zstd's dictionary trainer; no custom compressor.** Reason: the brief
   requires it and it is fast, deterministic and dependency-light (one C library
   binding). Alternatives rejected: brotli/custom PPM, and storing raw corpora.

5. **All comparison dictionaries are trained at the same 32 KiB size** (except the
   small reference corpus). Reason: compressed ratios are only comparable when the
   dictionaries have equal capacity; an early build used 32/64/64 KiB and the repo
   dictionary systematically "won" for that reason alone. Alternative rejected:
   normalising ratios post hoc, which hides the capacity difference instead of
   removing it.

6. **Primary metric is `repo_ratio − author_ratio`, z-scored against the author's
   own history; flag when z ≤ −2.5.** Reason: one-sided, interpretable, and matches
   the brief's default. Alternative rejected: raw NCD as the flag metric — NCD
   against a 64 KiB corpus saturates near 1.0 for 200–5000-byte inputs and has poor
   resolution (it is still reported as a diagnostic).

7. **Peer dictionaries from up to two other active authors are reported as a
   second axis, not used for the flag.** Reason: the brief asks for "other authors'
   dictionaries"; keeping the flag metric fixed avoids a metric chosen after seeing
   test results. Alternative rejected: ensemble of repo/peer/generic advantages,
   which would be harder to explain and to tune.

8. **Z-score requires at least 5 commits with ≥200 bytes; below that the output is
   `insufficient history` with raw metrics only.** Reason: a mean/std from 1–4
   points is noise. Alternative rejected: silently emitting z-scores (worse) or
   refusing to score at all (less useful).

9. **Minimum window is 200 bytes of cleaned added text; PR hunks are aggregated
   before the check.** Reason: the brief's rule, and zstd frame overhead dominates
   below that. Alternative rejected: padding short texts, which fabricates signal.

10. **Preprocessing keeps leading indentation but collapses blank runs and strips
    license banners.** Reason: indentation carries style signal, whereas whitespace
    churn and copyright headers are noise. Alternative rejected: full comment
    stripping, which would erase a lot of author voice in Python/JS.

11. **Generated/vendored/lockfile/binary paths are skipped by pattern and content
    marker.** Reason: they dominate diffs and say nothing about author style.
    Alternative rejected: language-aware parsing (too heavy, no extra value here).

12. **The "LLM-style" comparison dictionary is a bundled, synthetic reference
    corpus authored for this project, labelled "reference dictionary,
    illustrative".** Reason: no honest, freely licensed corpus of model-generated
    samples was available offline, and the brief explicitly allows a clearly
    labelled reference panel in that case. It is never presented as evidence of AI
    authorship. Alternative rejected: downloading a model-output dataset (licence
    and network-risk ambiguity). The corpus is MIT-licensed with the project. It
    is only 3.5 KiB, so the resulting dictionary is 5.4 KiB rather than 32 KiB and
    is **not size-matched** with the other bars; the dashboard says so explicitly
    and the bar is illustrative only.

13. **Generic dictionaries come from small, shallow-cloned donor repos per
    language, with a fallback to the target repo's other authors.** Reason: the
    brief asks for "other public repos in the same language"; the fallback keeps
    the tool usable offline. Alternative rejected: hard-failing without network.

## Ingestion and performance

14. **History is read with the local `git` binary (`git log -p -U0`), not the
    GitHub API.** Reason: no rate limits, works on local repos, one code path for
    every language. The API is used only for PR diffs, where it is unavoidable.

15. **Remote repositories are full single-branch clones cached on disk, with a
    JSONL parse cache keyed by HEAD sha.** Reason: `git log -p` on a partial clone
    fetches blobs lazily and is far slower than one clone. Alternative rejected:
    GitHub commits API pagination (rate limits, 300-file caps).

16. **One full-history parse is reused by author baselines, repo dictionaries and
    reports.** Reason: an initial build parsed twice and took 5.6 s on express;
    sharing the cache and caching per-commit byte counts brought it to 2.55 s.
    Alternative rejected: an on-disk SQLite index (more moving parts for no
    measured need).

17. **Training statistics cap each commit at 32 KiB.** Reason: level-19
    compression of several 300 KiB commits dominated build time and measures topic,
    not style. Alternative rejected: lowering the compression level everywhere,
    which would change the scoring space.

18. **The generic dictionary cache key includes dictionary size and a schema
    version.** Reason: a stale 64 KiB dictionary was silently reused after the size
    changed to 32 KiB, invalidating comparisons.

## Interfaces and hosting

19. **CLI with `argparse` and plain-text tables; JSON export on every command.**
    Reason: zero dependencies beyond the two required libraries, and JSON is what
    the Action and dashboards consume. Alternative rejected: Click + Rich (extra
    dependencies, colour breaks in CI logs).

20. **Dashboard is a single self-contained HTML file, plus a stdlib
    `http.server` for live scoring.** Reason: no CDN, no tracking, no build step;
    the static file works from disk and on any free host. Alternatives rejected:
    Flask/FastAPI (extra dependency), a React build (unnecessary), a hosted
    backend (needs credentials).

21. **No live deployment URL was produced.** Reason: publishing to a Hugging Face
    Space or GitHub Pages requires an account/token that this headless run does
    not have; the brief allows a documented one-command local run when deployment
    is blocked. The static export is deploy-ready. Alternatives rejected: an
    anonymous ephemeral tunnel (expires, and is not a durable free host).

22. **A real GitHub PR (`pallets/click#3921`) was used to verify the PR path; the
    diff is cached for seven days.** Reason: it exercises the API, rate-limit
    handling, diff parsing and aggregation without needing a token.

23. **The GitHub Action comments but does not fail by default; `--fail-on-outlier`
    is opt-in.** Reason: a drift flag is a prompt, and blocking contributors on a
    heuristic is hostile. The YAML is validated structurally at generation time
    (PyYAML parse + required keys + steps) and in the test suite.

## Evaluation

24. **Held-out protocol: newest 25% of author X's commits are never used to train
    the dictionaries or the Z-score statistics; the repo dictionary excludes the
    held-out commits and the injected author.** Reason: an early in-sample version
    produced meaningless AUCs because the repo dictionary was byte-identical to
    the author dictionary. Alternative rejected: leave-one-out per commit (too
    slow, same idea).

25. **Inject the next most active author as the positive class, rather than
    synthetic or AI-generated text.** Reason: the brief specifies injecting real
    author-Y commits, and real commits are the honest test. Alternative rejected:
    LLM-generated commits (would need an API key and would test the wrong claim).

26. **Report the character 4-gram baseline even though it wins pooled (0.81 vs
    0.77).** Reason: the brief requires an honest comparison. Compression is kept
    because it is training-free, explains itself per line, and errs differently,
    not because it has the higher AUC. Alternatives rejected: hiding the loss,
    tuning the metric on the eval set until it won (overfitting), or dropping the
    baseline.

27. **Report per-size buckets and FPR/TPR at the default threshold.** Reason: the
    short-diff weakness and the conservative operating point are the most important
    practical facts for a reviewer.

28. **Evaluation covers Python, JavaScript and Go.** Reason: the brief's "3+ public
    repos in different languages". A fourth repo was skipped to keep the run under
    a few minutes; adding one is a CLI flag, not code.
