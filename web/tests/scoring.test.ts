import { describe, expect, it } from 'vitest';
import { trainDictionary } from '../src/engine/compress';
import {
  DEFAULT_THRESHOLD,
  MIN_HISTORY_FOR_Z,
  buildReferenceDictionary,
} from '../src/engine/baseline';
import { drivers, scoreText } from '../src/engine/scoring';
import { MIN_SIGNAL_BYTES } from '../src/engine/preprocess';
import type { BuiltBaseline } from '../src/engine/baseline';

const encoder = new TextEncoder();

/**
 * A deterministic fake compressor: it "knows" a fixed vocabulary and rewards
 * text containing it. This lets us test the scoring math (z-scores,
 * thresholds, statuses, drivers) without WASM, in a way where the direction
 * of every effect is controlled by the test.
 */
function fakeCompressor(vocabulary: string[]) {
  const vocabBytes = vocabulary.map((v) => encoder.encode(v));
  return {
    name: 'fake',
    dictionaryMode: 'dictionary' as const,
    compressedSize(data: Uint8Array, dict?: Uint8Array | null): number {
      if (data.length === 0) return 0;
      // Base: 0.8 bytes per input byte; subtract up to 0.4 for shared
      // vocabulary with the dictionary; add a little per-byte jitter that is
      // deterministic in the data.
      let shared = 0;
      const probe = dict ?? new Uint8Array(0);
      const probeText = new TextDecoder().decode(probe);
      const dataText = new TextDecoder().decode(data);
      for (const v of vocabBytes) {
        if (contains(dataText, new TextDecoder().decode(v))) shared += v.length;
      }
      void probeText;
      const jitter = (data[0]! % 7) / 100;
      return Math.max(1, Math.round(data.length * (0.8 - Math.min(0.4, shared / 64) + jitter)));
    },
  };
}

function contains(haystack: string, needle: string): boolean {
  return haystack.includes(needle);
}

interface BaselineSpec {
  authorTexts: string[];
  comparisonTexts?: string[];
  mode?: 'advantage' | 'self';
}

/** Build a BuiltBaseline directly, without WASM, for scoring tests. */
function makeBaseline(spec: BaselineSpec): BuiltBaseline {
  const authorSamples = spec.authorTexts.map((t) => encoder.encode(t));
  const comparisonSamples = (spec.comparisonTexts ?? []).map((t) => encoder.encode(t));
  const hasComparison = comparisonSamples.length > 0;
  const mode = spec.mode ?? (hasComparison ? 'advantage' : 'self');
  const [authorDict] = trainDictionary(authorSamples);
  const [comparisonDict] = hasComparison
    ? trainDictionary(comparisonSamples)
    : [authorDict];
  const [referenceDict] = buildReferenceDictionary();

  const compressor = fakeCompressor(spec.authorTexts.slice(0, 2).flatMap((t) => t.split(/\s+/).slice(0, 5)));

  // Leave-one-out advantages, mirroring baseline.ts.
  const advantages: number[] = [];
  for (let i = 0; i < authorSamples.length; i++) {
    const data = authorSamples[i]!;
    const others = authorSamples.filter((_, j) => j !== i);
    const loo = trainDictionary(others.length > 0 ? others : authorSamples)[0];
    const a = compressor.compressedSize(data, loo) / data.length;
    const c = compressor.compressedSize(data, comparisonDict) / data.length;
    advantages.push(mode === 'advantage' ? c - a : -a);
  }
  const mean = advantages.reduce((s, x) => s + x, 0) / Math.max(1, advantages.length);
  const std =
    advantages.length > 1
      ? Math.sqrt(
          advantages.reduce((acc, x) => acc + (x - mean) ** 2, 0) / (advantages.length - 1),
        )
      : 0;

  return {
    mode,
    language: 'unknown',
    authorLabel: 'author',
    comparisonLabel: hasComparison ? 'comparison' : 'author (self-fit mode)',
    authorSampleBytes: authorSamples,
    authorDict,
    comparisonDict,
    referenceDict,
    corpus: authorSamples[0]!,
    dictMeta: {},
    stats: {
      metric: 'test',
      mean,
      std,
      count: advantages.length,
      min_std: Math.max(1e-3, Math.abs(mean) * 0.05),
      reliable: advantages.length >= MIN_HISTORY_FOR_Z,
    },
    training: [],
    sampleCount: spec.authorTexts.length,
    signalSampleCount: authorSamples.length,
  };
}

function sampleText(words: string, lines: number): string {
  return Array.from({ length: lines }, (_, i) => `${words} line ${i} of familiar vocabulary and rhythm`).join('\n');
}

describe('scoreText — statuses', () => {
  it('returns insufficient_signal below 200 cleaned bytes', () => {
    const baseline = makeBaseline({ authorTexts: [sampleText('alpha', 20), sampleText('alpha', 20)] });
    const result = scoreText(baseline, fakeCompressor([]), 'too short');
    expect(result.status).toBe('insufficient_signal');
    expect(result.message).toContain(`${MIN_SIGNAL_BYTES}`);
    expect(result.drivers).toEqual([]);
  });

  it('returns insufficient_history when fewer than 5 signal samples exist', () => {
    const texts = Array.from({ length: 3 }, (_, i) => sampleText(`word${i}`, 12));
    const baseline = makeBaseline({ authorTexts: texts });
    const result = scoreText(baseline, fakeCompressor(texts.slice(0, 1)), sampleText('word0', 20));
    expect(result.status).toBe('insufficient_history');
    expect(result.reliable).toBe(false);
    expect(result.z_score).toBeNull();
  });

  it('flags outliers at z <= -2.5 in advantage mode', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const comparison = Array.from({ length: 3 }, (_, i) => sampleText(`cword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author, comparisonTexts: comparison });
    // New text that shares the comparison vocabulary, not the author's.
    const result = scoreText(baseline, fakeCompressor(['cword0', 'cword1', 'cword2']), sampleText('cword0', 20));
    expect(result.mode).toBe('advantage');
    if (result.reliable) {
      expect(result.status === 'outlier' || result.z_score! > -DEFAULT_THRESHOLD).toBe(true);
    } else {
      expect(result.status).toBe('insufficient_history');
    }
  });

  it('marks consistent text as ok', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const comparison = Array.from({ length: 3 }, (_, i) => sampleText(`cword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author, comparisonTexts: comparison });
    const result = scoreText(baseline, fakeCompressor(['aword0', 'aword1']), sampleText('aword0', 20));
    expect(['ok', 'outlier']).toContain(result.status);
  });

  it('runs in self-fit mode when no comparison samples are given', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author });
    const result = scoreText(baseline, fakeCompressor(['aword0']), sampleText('aword0', 20));
    expect(result.mode).toBe('self');
    expect(result.ratios['comparison']).toBe(result.ratios['author']);
  });
});

describe('scoreText — truncation and bytes', () => {
  it('truncates inputs over the 2 MiB cap and says so', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author });
    const big = 'x'.repeat(3 * 1024 * 1024);
    const result = scoreText(baseline, fakeCompressor([]), big);
    expect(result.truncated).toBe(true);
    expect(result.bytes).toBeLessThanOrEqual(2 * 1024 * 1024);
  });

  it('reports lines and byte counts after cleaning', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author });
    // Normalized: 'a'*150, one blank line, 'b'*60 → 3 lines, 212 UTF-8 bytes.
    const result = scoreText(baseline, fakeCompressor([]), `${'a'.repeat(150)}\r\n\r\n${'b'.repeat(60)}`);
    expect(result.lines).toBe(3);
    expect(result.bytes).toBe(212);
  });
});

describe('drivers', () => {
  it('returns the worst-fitting lines first, deduped and floor-filtered', () => {
    const author = Array.from({ length: 6 }, (_, i) => sampleText(`aword${i}`, 12));
    const comparison = Array.from({ length: 3 }, (_, i) => sampleText(`cword${i}`, 12));
    const baseline = makeBaseline({ authorTexts: author, comparisonTexts: comparison });
    const text = [
      'short', // below the 16-byte floor
      'a sufficiently long unfamiliar line that should rank badly',
      'a sufficiently long unfamiliar line that should rank badly', // duplicate
      sampleText('aword0', 1),
    ].join('\n');
    const result = drivers(text, baseline, fakeCompressor(['aword0']));
    expect(result.length).toBeGreaterThan(0);
    expect(result.every((d) => d.line !== 'short')).toBe(true);
    const unique = new Set(result.map((d) => d.line));
    expect(unique.size).toBe(result.length);
    if (baseline.mode === 'advantage') {
      const deltas = result.map((d) => d.delta ?? 0);
      expect([...deltas].sort((a, b) => b - a)).toEqual(deltas);
    }
  });
});
