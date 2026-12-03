/**
 * Drift scoring, ported from pressprint/scoring.py.
 *
 * Primary metric (DECISIONS.md decision 6): one-sided, z-scored against the
 * author's own history, flagged at z <= -2.5. Raw NCD is reported as a
 * diagnostic only — against a small corpus it saturates near 1.0 and has poor
 * resolution. A drift flag is a review prompt, never an accusation, and never
 * a claim of AI authorship.
 */

import {
  compressionRatio,
  type CompressorWithMode,
  normalizedCompressionDistance,
} from './compress';
import {
  dictRatios,
  DEFAULT_THRESHOLD,
  MIN_HISTORY_FOR_Z,
  type BuiltBaseline,
} from './baseline';
import { byteLen, cleanAddedText, MIN_SIGNAL_BYTES } from './preprocess';

/** Web input cap (the CLI allows 5 MiB; the browser stays at 2 MiB). */
export const MAX_INPUT_BYTES = 2 * 1024 * 1024;
const MIN_DRIVER_LINE_BYTES = 16;

export type Status =
  | 'ok'
  | 'outlier'
  | 'insufficient_signal'
  | 'insufficient_history';

export interface Driver {
  line: string;
  /** author - comparison ratio delta; null in self-fit mode. */
  delta: number | null;
  authorRatio: number;
  comparisonRatio: number;
}

export interface ScoreResult {
  label: string;
  status: Status;
  message: string;
  bytes: number;
  lines: number;
  threshold: number;
  mode: BuiltBaseline['mode'];
  truncated: boolean;
  ratios: Record<string, number>;
  advantage: number;
  z_score: number | null;
  reliable: boolean;
  outlier: boolean;
  drift: number | null;
  ncd_author: number | null;
  dictionaryMode: 'dictionary' | 'raw-fallback';
  drivers: Driver[];
}

function round(value: number, digits: number): number {
  const r = Number(value.toFixed(digits));
  return r === 0 ? 0 : r;
}

function zscore(advantage: number, baseline: BuiltBaseline): [number | null, boolean] {
  const stats = baseline.stats;
  if (stats.count < MIN_HISTORY_FOR_Z) return [null, false];
  const spread = Math.max(stats.std, stats.min_std);
  if (spread <= 0) return [null, false];
  return [(advantage - stats.mean) / spread, true];
}

/**
 * Lines that compress relatively badly under the author dictionary — a port
 * of scoring._drivers(). In self-fit mode (no comparison samples) there is no
 * cross-dictionary delta, so lines are ranked by author ratio alone and
 * `delta` is null.
 */
export function drivers(
  text: string,
  baseline: BuiltBaseline,
  compressor: CompressorWithMode,
  limit: number = 6,
): Driver[] {
  const encoder = new TextEncoder();
  const scored: Driver[] = [];
  const seen = new Set<string>();
  for (const line of text.split('\n')) {
    const stripped = line.trim();
    if (encoder.encode(stripped).length < MIN_DRIVER_LINE_BYTES) continue;
    if (seen.has(stripped)) continue;
    seen.add(stripped);
    const compressedForm = stripped.length > 400 ? stripped.slice(0, 400) : stripped;
    const data = encoder.encode(compressedForm);
    const a = compressionRatio(data, compressor, baseline.authorDict);
    const c = compressionRatio(data, compressor, baseline.comparisonDict);
    scored.push({
      line: stripped.slice(0, 240),
      delta: baseline.mode === 'advantage' ? round(a - c, 4) : null,
      authorRatio: round(a, 4),
      comparisonRatio: round(c, 4),
    });
  }
  if (baseline.mode === 'advantage') {
    scored.sort((x, y) => (y.delta ?? 0) - (x.delta ?? 0));
  } else {
    scored.sort((x, y) => y.authorRatio - x.authorRatio);
  }
  return scored.slice(0, limit);
}

export interface ScoreOptions {
  label?: string | undefined;
  threshold?: number | undefined;
}

/** Score arbitrary text against a built baseline. */
export function scoreText(
  baseline: BuiltBaseline,
  compressor: CompressorWithMode,
  text: string,
  options: ScoreOptions = {},
): ScoreResult {
  const label = options.label ?? 'text';
  const threshold = options.threshold ?? DEFAULT_THRESHOLD;
  const encoder = new TextEncoder();

  let cleaned = cleanAddedText(text);
  let nbytes = byteLen(cleaned);
  const base: ScoreResult = {
    label,
    status: 'ok',
    message: '',
    bytes: nbytes,
    lines: cleaned ? cleaned.split('\n').length : 0,
    threshold,
    mode: baseline.mode,
    truncated: false,
    ratios: {},
    advantage: 0,
    z_score: null,
    reliable: false,
    outlier: false,
    drift: null,
    ncd_author: null,
    dictionaryMode: compressor.dictionaryMode,
    drivers: [],
  };

  if (nbytes > MAX_INPUT_BYTES) {
    // Shrink on a character boundary, never mid-codepoint.
    let cut = cleaned.length;
    while (byteLen(cleaned.slice(0, cut)) > MAX_INPUT_BYTES) {
      cut = Math.floor(cut * 0.9);
    }
    cleaned = cleaned.slice(0, cut);
    nbytes = byteLen(cleaned);
    base.truncated = true;
    base.bytes = nbytes;
  }

  if (nbytes < MIN_SIGNAL_BYTES) {
    base.status = 'insufficient_signal';
    base.message =
      `insufficient signal: ${nbytes} bytes after preprocessing (minimum ${MIN_SIGNAL_BYTES}); ` +
      'add more text';
    return base;
  }

  const data = encoder.encode(cleaned);
  const ratios = dictRatios(data, baseline, compressor);
  const authorRatio = ratios['author'] ?? 0;
  const comparisonRatio = ratios['comparison'] ?? 0;
  const referenceRatio = ratios['reference'] ?? 0;
  const advantage =
    baseline.mode === 'advantage' ? comparisonRatio - authorRatio : -authorRatio;
  const [z, reliable] = zscore(advantage, baseline);

  const ncdAuthor =
    baseline.corpus.length > 0
      ? normalizedCompressionDistance(data, baseline.corpus, compressor)
      : null;

  base.ratios = {
    author: round(authorRatio, 5),
    comparison: round(comparisonRatio, 5),
    reference: round(referenceRatio, 5),
  };
  base.advantage = round(advantage, 5);
  base.z_score = z === null ? null : round(z, 3);
  base.reliable = reliable;
  base.outlier = z !== null && z <= -threshold;
  base.drift = z === null ? null : round(Math.max(0, -z), 3);
  base.ncd_author = ncdAuthor === null ? null : round(ncdAuthor, 5);

  if (!reliable) {
    base.status = 'insufficient_history';
    base.message =
      `insufficient history: ${baseline.stats.count} samples with signal ` +
      `(need ${MIN_HISTORY_FOR_Z}); raw metrics only, no z-score`;
  } else if (base.outlier) {
    base.status = 'outlier';
    base.message =
      baseline.mode === 'advantage'
        ? `drift: this text compresses ${Math.abs(advantage).toFixed(4)} bytes/byte worse under ` +
          `the author dictionary than the comparison dictionary (z=${(z ?? 0).toFixed(2)}, threshold ${threshold})`
        : `drift: this text compresses ${(advantage * -1).toFixed(4)} bytes/byte worse under the ` +
          `author dictionary than the author's own samples typically do (z=${(z ?? 0).toFixed(2)}, threshold ${threshold})`;
  } else {
    base.status = 'ok';
    base.message =
      baseline.mode === 'advantage'
        ? 'consistent with the author\u2019s own history relative to the comparison baseline'
        : 'consistent with how the author\u2019s own samples compress under their dictionary';
  }

  base.drivers = drivers(cleaned, baseline, compressor);
  return base;
}
