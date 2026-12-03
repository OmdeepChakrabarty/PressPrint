# PressPrint Web — author-relative stylistic drift in the browser

The PressPrint drift detector, rebuilt as a **100% client-side web app**:
Vite + TypeScript + zstd compiled to WebAssembly. No backend, no GPU, no git
binary, no Python — every byte of compression and scoring runs locally in the
visitor's browser.

**Framing (from `DECISIONS.md`, unchanged):** PressPrint reports
*author-relative stylistic drift — a review prompt, not an accusation*. It
never claims to detect AI-generated text, and no score is an "AI
probability". The reference bar is labelled **"reference dictionary,
illustrative"** and is never evidence of authorship of any kind.

## The three ways to use it

| Mode | Who it's for | What happens |
| --- | --- | --- |
| **A — Paste or upload text** | Writers, teachers, editors | Paste/drop 2+ samples of an author's earlier writing, optionally add comparison samples from a different source, then check a new sample. |
| **B — One-click demos** | First-time visitors | Three bundled scenarios (different-author code, drifted essay, consistent control) run the real engine immediately, no typing. |
| **C — Public repo quick-check** | Maintainers, reviewers | Enter `owner/repo` + author: recent public commits are fetched from GitHub's REST API in the browser, per-commit added lines form the baseline (other authors' commits form the comparison), and the newest author commit can be scored held-out. Rate limits are handled explicitly; an optional token lives in tab memory only. |

## What the engine computes

A faithful port of the CLI's math (`pressprint/preprocess.py`,
`pressprint/compress.py`, `pressprint/scoring.py`, `pressprint/baseline.py`):

- **Preprocessing** — license-banner stripping, whitespace normalization that
  keeps indentation, generated/vendored/lockfile/binary skipping, and the
  200-byte minimum-signal rule.
- **Dictionary ratios** — raw-content zstd dictionaries (the same fallback the
  CLI uses when its trainer is unavailable; browsers cannot run
  `ZDICT_trainFromBuffer`) capped at the **same 32 KiB capacity** for author
  and comparison, so neither side wins by being larger (DECISIONS.md 5).
- **The flag metric** — one-sided z-score at **z ≤ −2.5** (DECISIONS.md 6),
  built leave-one-out over the author's own samples; below 5 signal samples
  the result is `Insufficient History` with raw metrics only (DECISIONS.md 8).
  Without comparison samples the metric switches to an explicitly labelled
  self-fit mode.
- **NCD** — normalized compression distance, reported as a diagnostic only
  (it saturates for small texts; DECISIONS.md 6).
- **Line-by-line drivers** — the worst-fitting lines under the author
  dictionary, mirroring `_drivers()` (16-byte floor, deduped, top 6).

Dictionaries are never faked: if dictionary compression fails in a build, the
engine falls back to raw zstd compression and says so in the results panel.

## Privacy and input handling

- Pasted/uploaded text never leaves the tab. Mode C talks only to
  `api.github.com`; a token, if provided, is held in a JS variable in memory
  only — never in localStorage, never sent anywhere else.
- All untrusted text is rendered exclusively via `textContent`/`createElement`
  (no `innerHTML`), inputs are capped at 2 MB, and GitHub API responses are
  parsed defensively.

## Development

```bash
cd web
npm install
npm run dev        # dev server
npm test           # unit + real-WASM integration tests (Vitest)
npm run build      # type-check + production build
npm run preview    # smoke-test the production build locally
```

Layout:

```
src/engine/        preprocessing, compression, baseline, scoring (ports of the Python core)
src/worker/        engine worker: WASM init + scoring off the main thread
src/github.ts      Mode C client (fetch, diff parsing, rate-limit handling)
src/demos.ts       Mode B scenarios
src/data/          bundled illustrative reference corpus (MIT, copied from pressprint/data)
tests/             Vitest unit tests + real-WASM integration tests
```

Notes:

- `@bokuweb/zstd-wasm` is excluded from Vite's dep pre-bundling
  (`optimizeDeps.exclude`) because it loads its `.wasm` file relative to its
  own module URL; Rollup rewrites that to a hashed asset at build time and the
  bundle is served with `Content-Type: application/wasm`.
- The engine runs in a Web Worker (`engine.worker.ts`) so large pastes never
  freeze the page. The WASM module is initialized exactly once per worker.

## Deploying to Vercel

The site is a fully static build; `web/vercel.json` sets the build command,
output directory, cache headers, and the `application/wasm` MIME type for
`.wasm` assets.

1. Push this branch (`feat/web-wasm`) to GitHub.
2. In Vercel: **Add New… → Project** and import the repository.
3. In **Build & Output Settings**, set **Root Directory** to `web`.
4. Framework preset: **Vite** (Build Command `npm run build`, Output `dist` —
   already configured by `web/vercel.json`).
5. Click **Deploy**. No environment variables are needed — the app is fully
   static and makes no calls to any backend.

Vercel serves the `.wasm` binary with the correct `application/wasm` MIME
type via the header rule in `vercel.json`.

## Known limits (stated honestly)

- Browser dictionaries are raw-content, not entropy-trained, so absolute
  ratios differ from the CLI's; comparisons *within* a baseline are still
  apples-to-apples because capacities are matched.
- Fewer than 5 signal samples means raw metrics only — the badge says so.
- Self-fit mode (no comparison samples) is a weaker, single-axis metric and is
  labelled as such in the UI.
- GitHub mode reads only the most recent ~300 commits and skips files whose
  patches the API omits (large diffs).
