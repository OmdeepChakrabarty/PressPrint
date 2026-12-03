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
