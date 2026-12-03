# Resources used

Source: [`affaan-m/ecc`](https://github.com/affaan-m/ecc) at commit
`4adeee6732a12d1540f49a4d50a38ce8c97f9a53` (MIT — licence copied alongside the
reference files). Cloned to a temporary directory, read, and **only** the items
below were copied into this repository.

The repository is an "agent harness operating system": installers, hooks, 72
agent definitions, 328 skills, 99 commands, npm packages, a GitHub App and MCP
configs. Almost none of that is useful for a single-purpose Python CLI, and
blanket-installing it would add network calls, hooks and tooling this project
does not need. Everything selected is static Markdown guidance — no executable
installer, hook or server was run.

## Selected — installed as skills (`.agents/skills/`)

These use the skill format this environment loads (a directory with `SKILL.md`),
so they are available as reusable instructions during maintenance.

| resource | source path | why |
| --- | --- | --- |
| python-patterns | `skills/python-patterns/SKILL.md` | Pythonic idioms, typing and structure for the package. |
| python-testing | `skills/python-testing/SKILL.md` | Test organisation, fixtures and mocking conventions; directly shaped `tests/`. |
| security-review | `skills/security-review/SKILL.md` | Checklist for input handling, secrets and unsafe subprocess use — relevant because PressPrint shells out to `git` and reads untrusted diffs. |
| dashboard-builder | `skills/dashboard-builder/SKILL.md` | Structuring a self-contained, no-build dashboard. |
| frontend-patterns | `skills/frontend-patterns/SKILL.md` | Accessibility/HTML/CSS patterns for the single-file report. |
| eval-harness | `skills/eval-harness/SKILL.md` | Evaluation discipline: held-out splits, explicit metrics, honest reporting. |

## Selected — advisory agent/command checklists (`.agents/reference/ecc/`)

These are Markdown role prompts, not runnable code. They are kept as review
checklists for future changes; nothing auto-executes them.

| resource | source path | why |
| --- | --- | --- |
| python-reviewer | `agents/python-reviewer.md` | Focused Python review priorities (typing, exceptions, performance). |
| code-reviewer | `agents/code-reviewer.md` | General change-review checklist used before committing. |
| security-reviewer | `agents/security-reviewer.md` | Input-validation and secrets review for the CLI/server boundaries. |
| planner | `agents/planner.md` | Brief planning template for multi-phase work. |
| test-coverage | `commands/test-coverage.md` | Reminder to exercise the real CLI end to end, not just units. |
| review-pr | `commands/review-pr.md` | PR-review structure mirrored by the generated GitHub comment. |

## Notable items deliberately skipped

| item | why skipped |
| --- | --- |
| `install.sh`, `install.ps1`, `docker/`, `.claude-plugin`, `.codex-plugin`, npm packages | Install whole harnesses, write global config/hooks and make network calls; unnecessary and untrusted for this task. |
| `hooks/` (~many shell scripts) | Executed automatically by agent harnesses; would add surprise behaviour and network/session persistence. |
| `mcp-configs/` | Would connect external MCP servers; not needed, expands attack surface. |
| 300+ other skills and ~68 other agents | Domain-specific to other stacks; no material benefit to a Python CLI with a small dashboard. |
| `ecc2/`, `src/`, `pi/`, orchestrator code | Alternate harness runtime; irrelevant. |
| GitHub App / hosted "ECC Pro" | Commercial hosted service requiring an account; not a dependency of this project. |
| 20 translated READMEs, assets, sponsor material | Documentation/branding noise. |
| `examples/` (RAG, GAN, memory prototypes) | Unrelated prototypes; would add dependencies. |

## Trust and safety checks performed

- Cloned shallow, then read every selected file in full before copying.
- Grepped the selected files for `curl`, `wget`, `base64 -d`, `eval $(`,
  exfiltration language, `.env` access, API keys and outbound URLs. The only
  hits are illustrative code snippets and documentation links inside the
  guidance (e.g. an example `Authorization` header, a link to FastAPI docs);
  none is executed by this project.
- No selected file is executable, installs anything, requires credentials or
  makes network calls at runtime.
- The MIT licence from the source repository is included at
  `.agents/reference/ecc/LICENSE`, and the source commit is pinned above.

## How the resources changed the work

Concretely, not just nominally:

- **python-testing / test-coverage** → the synthetic-git-repo fixture, CLI
  subprocess tests, and the rule that every reported feature is run, not assumed.
- **eval-harness** → held-out split by time, explicit positive/negative classes,
  AUC with ties, per-bucket reporting, and reporting a losing result honestly.
- **security-review** → diff/PR text treated as untrusted data, size caps on
  inputs (5 MiB scoring, 2 MiB POST), no HTML injection of user text in the
  dashboard (`esc()` everywhere), and `git` invoked with argument lists rather
  than a shell.
- **dashboard-builder / frontend-patterns** → the single-file HTML report with
  inline CSS/JS, keyboard/ARIA-labelled chart, and no external requests.

---

# Second cherry-pick — `feat/web-wasm` (browser/WASM site)

Source: the same repository and commit as above
(`4adeee6732a12d1540f49a4d50a38ce8c97f9a53`, MIT), re-cloned shallowly to a
temporary directory for the `feat/web-wasm` branch, which adds a standalone
client-side web app under `web/` (Vite + TypeScript + WebAssembly, deployed as
a static site on Vercel). Only items that directly help OpenCode build, test
and deploy that TypeScript/Vite/WASM site were taken; the Python package,
tests and core docs are untouched by this pick. Everything selected is static
Markdown guidance — no installer, hook, plugin or MCP config was run.

## Selected — installed as skills (`.agents/skills/`)

| resource | source path | why |
| --- | --- | --- |
| vite-patterns | `skills/vite-patterns/SKILL.md` | Vite config/build guidance for the new `web/` app: `optimizeDeps` handling, dev-vs-build mismatches, and the rule that `vite preview` is a smoke test, not a prod server. Directly needed to bundle and load the zstd `.wasm` binary correctly. |
| typescript-patterns | `skills/typescript-patterns/SKILL.md` | Strict-TS patterns (narrowing, `unknown` at boundaries, discriminated unions) for the ported preprocessing/scoring engine and the untrusted-input handling. |
| frontend-a11y | `skills/frontend-a11y/SKILL.md` | Accessibility checklist for the new form-heavy UI (labelled textareas, `aria-live` result regions, keyboard operability). |
| verification-loop | `skills/verification-loop/SKILL.md` | Six-phase build → type check → lint → tests → security grep → diff review discipline used to verify the `web/` app before finishing. |

## Selected — OpenCode command (`.opencode/commands/`)

| resource | source path | why |
| --- | --- | --- |
| verify | `.opencode/commands/verify.md` | Native `/verify` command (frontmatter `agent: build`) that runs the type check, lint, tests, build and coverage gate before commit/PR. |
| build-fix | `.opencode/commands/build-fix.md` | Native `/build-fix` command for resolving build/TypeScript errors with minimal diffs — expected to be used while wiring up Vite + WASM. |

## Selected — advisory agent checklists (`.agents/reference/ecc/`)

| resource | source path | why |
| --- | --- | --- |
| typescript-reviewer | `agents/typescript-reviewer.md` | TS review priorities (type safety, async correctness, XSS/`innerHTML`) applied when reviewing the ported engine and UI code. |
| a11y-architect | `agents/a11y-architect.md` | WCAG 2.2 checklist used to review the dashboard UI (labels, target sizes, focus order, live regions). |

## Notable items deliberately skipped this time

| item | why skipped |
| --- | --- |
| `.opencode/plugins/`, `.opencode/tools/`, `.opencode/index.ts`, `opencode.json` | Executable TypeScript plugin/tool code that only works when running OpenCode inside the ecc repo itself; the trust rules say prefer static Markdown only. |
| `skills/deployment-patterns/` | Docker, blue-green/canary and CI/CD server patterns — not applicable to a static, backend-free Vercel site. |
| `skills/react-patterns/`, `skills/react-performance/`, `skills/e2e-testing/` | The web app is vanilla TypeScript + Vite (no React), and verification is unit tests + `vite build` + `vite preview`, not Playwright. |
| `rules/typescript/`, `rules/web/` | Rule-file variants of guidance already covered by the two skills above; kept the pick minimal. |
| Everything else (installers, hooks, MCP configs, other ~320 skills/agents) | Same reasons as the first pick. |

## Trust and safety checks performed (second pick)

- Cloned shallow, read every selected file in full before copying, and grepped
  them for `curl`, `wget`, `eval`, `.env` access, base64, API keys/tokens,
  exfiltration and outbound URLs. All hits are illustrative documentation (Vite
  env-var guidance, a sample login form, security checklists that *warn about*
  secrets and `eval`); none is executed. No file selected is executable.
- Skill folder names match the lowercase hyphenated `name:` field in each
  `SKILL.md` frontmatter (`vite-patterns`, `typescript-patterns`,
  `frontend-a11y`, `verification-loop`) so the native skill loader discovers
  them.
- Commands live in `.opencode/commands/` (the V2 command directory); their
  frontmatter (`agent: build`) is metadata only.
- The temporary clone was deleted after copying, and the source commit remains
  pinned above.
