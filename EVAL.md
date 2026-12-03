# PressPrint evaluation

Same-author commits vs injected other-author commits, on public repositories, using the same code path as the CLI. Each author is compared only against their own history. This measures **style drift detection**, not AI-text detection.

Generated: 2026-12-03 14:47 UTC · threshold: z ≤ −2.5 · runtime: 124s

## Protocol

- Per repo, the most active author is **X**. The newest 25% of X's commits (≥ 200 bytes each) are held out; dictionaries are trained on the older 75% only.
- The repo-wide dictionary is built from the rest of the repository, excluding the held-out commits **and** the injected author, so no scored text leaks in.
- The injected author **Y** is the next most active author; all of their substantial commits form the positive (drifted) class.
- Positive class = Y. AUC 0.5 = chance. Scores are drift-oriented (higher = more unlike the author).
- Character 4-gram baseline: drift = 1 − share of the commit's 4-grams that appear in X's training text.

## Results by repository

| repo | language | author X | injected Y | X test | Y commits | AUC compression | AUC peer dict | AUC char 4-gram | FPR @ threshold | TPR @ threshold | baseline build |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pallets/click | python | Armin Ronacher | David Lord | 70 | 199 | 0.94 | 0.90 | 0.92 | 0% | 32% | 0.87s |
| expressjs/express | javascript | TJ Holowaychuk | Douglas Christopher Wilson | 236 | 356 | 0.76 | 0.77 | 0.79 | 4% | 22% | 2.51s |
| spf13/cobra | go | Albert Nigmatzianov | Steve Francia | 16 | 54 | 0.57 | 0.43 | 0.42 | 0% | 0% | 0.21s |

### Pooled across all repositories

| metric | AUC |
| --- | ---: |
| Compression vs repo dictionary | 0.77 |
| Compression vs other-author dictionary | 0.77 |
| Z-score of compression drift | 0.79 |
| Character 4-gram similarity | 0.81 |

Pooled pairs: 609 injected commits × 322 same-author commits.

## Results by commit size

| repo | size bucket | same-author | injected | AUC compression |
| --- | --- | ---: | ---: | ---: |
| pallets/click | 200–500 B | 20 | 44 | 0.94 |
| pallets/click | 500–2000 B | 30 | 91 | 0.94 |
| pallets/click | 2000–∞ B | 20 | 64 | 0.95 |
| expressjs/express | 200–500 B | 108 | 145 | 0.83 |
| expressjs/express | 500–2000 B | 106 | 154 | 0.72 |
| expressjs/express | 2000–∞ B | 22 | 57 | 0.80 |
| spf13/cobra | 200–500 B | 4 | 16 | 0.58 |
| spf13/cobra | 500–2000 B | 7 | 22 | 0.61 |
| spf13/cobra | 2000–∞ B | 5 | 16 | 0.34 |

## Plain-language summary

Pooled over the repositories that completed, the compression score has an AUC of **0.77** and the character 4-gram baseline has **0.81**, so compression does not beat the simpler baseline. An AUC of 0.5 is a coin flip and 1.0 is perfect separation; these numbers mean the score separates 'this author' from 'another author' at the stated rate, not that it identifies AI-written text.

Comparing against the best-fitting *other author's* dictionary gives AUC **0.77**, which is about the same as the repo-wide comparison on this data.

The size breakdown shows where the method is weakest: short diffs have few bytes for the compressor to work with, so their scores are noisy. Treat every flag as a prompt to read the change, never as proof of anything. See Limitations in README.md.

## Reproduce

```bash
pressprint eval --repos pallets/click expressjs/express spf13/cobra --out EVAL.md
```
