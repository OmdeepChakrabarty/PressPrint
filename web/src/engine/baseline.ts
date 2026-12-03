/**
 * In-browser baselines, adapted from pressprint/baseline.py.
 *
 * A baseline is three raw-content zstd dictionaries of bounded size plus the
 * training distribution of the drift metric:
 *
 *   - author dictionary      — from the author's own past samples
 *   - comparison dictionary  — from provided comparison samples (another
 *                              author, the rest of a repo, another student's
 *                              essays). When none are provided the metric
 *                              switches to self-fit mode (see below).
 *   - reference dictionary   — from the bundled illustrative corpus
 *                              ("reference dictionary, illustrative"; never
 *                              evidence of AI authorship).
 *
 * The flag metric follows DECISIONS.md decision 6 (one-sided, z-scored,
 * flagged at z <= -2.5). The z-score is built leave-one-out over the author's
 * own samples, which is the honest small-sample analogue of scoring the
 * author's own history in the CLI:
 *
 *   advantage mode:  adv_i = comparison_ratio(i) - author_ratio_LOO(i)
 *   self-fit mode:   adv_i = -author_ratio_LOO(i)
 *
 * In both modes drift means z <= -2.5. Following decision 8, a z-score needs
 * at least MIN_HISTORY_FOR_Z samples with >= 200 cleaned bytes; below that
 * raw metrics are reported with no flag.
 */

import {
  compressionRatio,
  createZstdCompressor,
  type CompressorWithMode,
  DICT_SIZE_AUTHOR,
  DICT_SIZE_COMPARISON,
  DICT_SIZE_REFERENCE,
  sampleCorpus,
  trainDictionary,
  type Compressor,
  type DictMeta,
} from './compress';
import { byteLen, cleanAddedText, MIN_SIGNAL_BYTES } from './preprocess';
import { referenceStyle } from '../data/reference_corpus';

export const MIN_HISTORY_FOR_Z = 5;
export const DEFAULT_THRESHOLD = 2.5;
/** Per-sample cap for the training distribution (DECISIONS.md decision 17). */
const TRAINING_SAMPLE_CAP = 32 * 1024;

export type MetricMode = 'advantage' | 'self';

export interface TrainingRow {
  label: string;
  bytes: number;
  advantage: number;
  authorRatio: number;
  comparisonRatio: number;
  referenceRatio: number;
}

export interface BaselineStats {
  metric: string;
  mean: number;
  std: number;
  count: number;
  min_std: number;
  reliable: boolean;
}

export interface BuiltBaseline {
  mode: MetricMode;
  language: string;
  authorLabel: string;
  comparisonLabel: string;
  /** Cleaned samples that carry signal, as UTF-8 bytes. */
  authorSampleBytes: Uint8Array[];
  authorDict: Uint8Array;
  comparisonDict: Uint8Array;
  referenceDict: Uint8Array;
  corpus: Uint8Array;
  dictMeta: Record<string, DictMeta>;
  stats: BaselineStats;
  training: TrainingRow[];
  sampleCount: number;
  signalSampleCount: number;
}

const encoder = new TextEncoder();

function stddev(values: readonly number[]): number {
  if (values.length <= 1) return 0;
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const variance =
    values.reduce((acc, x) => acc + (x - mean) ** 2, 0) / (values.length - 1);
  return Math.sqrt(variance);
}

/** Round to `digits` decimals without -0. */
function round(value: number, digits: number): number {
  const r = Number(value.toFixed(digits));
  return r === 0 ? 0 : r;
}

/**
 * Dictionary from the bundled illustrative reference corpus — a port of
 * baseline.reference_dictionary(). It is *not* model output collected from a
 * dataset; it is a small, project-authored sample of assistant-style code
 * commentary shipped so the third comparison bar is populated. Never evidence
 * of AI use.
 */
export function buildReferenceDictionary(): [Uint8Array, DictMeta] {
  const raw = encoder.encode(referenceStyle);
  // The bundled corpus is small, so it is chunked and repeated to give the
  // (raw-content) dictionary the same *requested* size as the others.
  // Repetition cannot add new register, it only size-matches the request.
  const chunk = 1024;
  const pieces: Uint8Array[] = [];
  for (let i = 0; i < raw.length; i += chunk) {
    const piece = raw.subarray(i, i + chunk);
    if (piece.length >= 64) pieces.push(piece);
  }
  // Python repeats the pieces 48 times for the trainer; the raw-content
  // dictionary only uses the corpus tail, so a bounded repetition preserves
  // the same requested-size semantics.
  const dictSamples: Uint8Array[] = [];
  for (let rep = 0; rep < 48; rep++) dictSamples.push(...pieces);
  const [dict, meta] = trainDictionary(dictSamples, DICT_SIZE_REFERENCE, raw);
  return [dict, meta];
}

export interface BuildBaselineInput {
  /** Author's own past samples (already-read text; cleaned here). */
  authorSamples: readonly string[];
  /** Optional comparison samples from another source/author. */
  comparisonSamples?: readonly string[] | undefined;
  authorLabel?: string | undefined;
  comparisonLabel?: string | undefined;
}

export interface BuildBaselineOutput {
  baseline: BuiltBaseline;
  compressor: CompressorWithMode;
  /** Samples dropped because they carried no signal, with reasons. */
  dropped: { index: number; reason: string }[];
}

export async function buildBaseline(
  input: BuildBaselineInput,
  existingCompressor?: CompressorWithMode,
): Promise<BuildBaselineOutput> {
  // Reuse the caller's compressor when given one: the WASM module must be
  // initialized exactly once (see loadZstd in compress.ts).
  const compressor = existingCompressor ?? (await createZstdCompressor());

  const dropped: { index: number; reason: string }[] = [];
  const authorRaw = input.authorSamples.map((t) => cleanAddedText(t));
  const authorSamples: Uint8Array[] = [];
  authorRaw.forEach((t, i) => {
    if (t.length === 0) {
      dropped.push({ index: i, reason: 'empty after preprocessing' });
    } else if (byteLen(t) < MIN_SIGNAL_BYTES) {
      dropped.push({ index: i, reason: `only ${byteLen(t)} bytes after preprocessing (minimum ${MIN_SIGNAL_BYTES})` });
    } else {
      authorSamples.push(encoder.encode(t));
    }
  });

  const comparisonSamples = (input.comparisonSamples ?? [])
    .map((t) => cleanAddedText(t))
    .filter((t) => t.length > 0)
    .map((t) => encoder.encode(t));

  if (authorSamples.length === 0) {
    throw new Error(
      `no baseline samples carry signal: each sample needs at least ${MIN_SIGNAL_BYTES} bytes after preprocessing`,
    );
  }

  // --- Dictionaries -------------------------------------------------------
  const [authorDict, authorMeta] = trainDictionary(authorSamples, DICT_SIZE_AUTHOR);
  const hasComparison = comparisonSamples.length > 0;
  const [comparisonDict, comparisonMeta] = hasComparison
    ? trainDictionary(comparisonSamples, DICT_SIZE_COMPARISON)
    : [authorDict, authorMeta];
  const [referenceDict, referenceMeta] = buildReferenceDictionary();

  const corpus = sampleCorpus(authorSamples, 64 * 1024);

  // --- Training distribution (leave-one-out) ------------------------------
  const mode: MetricMode = hasComparison ? 'advantage' : 'self';
  const advantages: number[] = [];
  const training: TrainingRow[] = [];

  for (let i = 0; i < authorSamples.length; i++) {
    const data = authorSamples[i]!.subarray(0, TRAINING_SAMPLE_CAP);
    const others = authorSamples.filter((_, j) => j !== i);
    const authorLoo = trainDictionary(others.length > 0 ? others : authorSamples, DICT_SIZE_AUTHOR)[0];
    const a = compressionRatio(data, compressor, authorLoo);
    const c = compressionRatio(data, compressor, comparisonDict);
    const ref = compressionRatio(data, compressor, referenceDict);
    const adv = mode === 'advantage' ? c - a : -a;
    advantages.push(adv);
    training.push({
      label: input.authorLabel ?? `sample ${i + 1}`,
      bytes: data.length,
      advantage: round(adv, 4),
      authorRatio: round(a, 4),
      comparisonRatio: round(c, 4),
      referenceRatio: round(ref, 4),
    });
  }

  const mean = advantages.length > 0 ? advantages.reduce((s, x) => s + x, 0) / advantages.length : 0;
  const std = stddev(advantages);
  const stats: BaselineStats = {
    metric: mode === 'advantage'
      ? 'comparison_ratio - author_ratio (leave-one-out)'
      : '-author_ratio (leave-one-out self-fit)',
    mean,
    std,
    count: advantages.length,
    min_std: Math.max(1e-3, Math.abs(mean) * 0.05),
    reliable: advantages.length >= MIN_HISTORY_FOR_Z,
  };

  const baseline: BuiltBaseline = {
    mode,
    language: 'unknown',
    authorLabel: input.authorLabel ?? 'author',
    comparisonLabel: hasComparison
      ? (input.comparisonLabel ?? 'comparison')
      : 'author (self-fit mode)',
    authorSampleBytes: authorSamples,
    authorDict,
    comparisonDict,
    referenceDict,
    corpus,
    dictMeta: {
      author: authorMeta,
      comparison: comparisonMeta,
      reference: referenceMeta,
    },
    stats,
    training,
    sampleCount: input.authorSamples.length,
    signalSampleCount: authorSamples.length,
  };

  return { baseline, compressor, dropped };
}

/** Ratio of a text under each baseline dictionary, rounded for display. */
export function dictRatios(
  data: Uint8Array,
  baseline: BuiltBaseline,
  compressor: Compressor,
): Record<string, number> {
  return {
    author: round(compressionRatio(data, compressor, baseline.authorDict), 5),
    comparison: round(compressionRatio(data, compressor, baseline.comparisonDict), 5),
    reference: round(compressionRatio(data, compressor, baseline.referenceDict), 5),
  };
}
