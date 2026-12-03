/**
 * Engine worker: owns WASM initialization, baseline building and scoring so
 * large pasted files never freeze the browser tab.
 *
 * All text arrives as plain strings over postMessage and is treated as
 * untrusted input: capped, cleaned, and only ever rendered by the main thread
 * via textContent.
 */

import { buildBaseline, type BuiltBaseline } from '../engine/baseline';
import { scoreText, type ScoreResult } from '../engine/scoring';

export interface BuildRequest {
  kind: 'build';
  id: number;
  authorSamples: string[];
  comparisonSamples?: string[] | undefined;
  authorLabel?: string | undefined;
  comparisonLabel?: string | undefined;
}

export interface ScoreRequest {
  kind: 'score';
  id: number;
  text: string;
  label?: string | undefined;
}

export type WorkerRequest =
  | { kind: 'init'; id: number }
  | BuildRequest
  | ScoreRequest;

export interface BaselineReport {
  mode: BuiltBaseline['mode'];
  compressorName: string;
  dictionaryMode: 'dictionary' | 'raw-fallback';
  dictBytes: Record<string, number>;
  dictMeta: BuiltBaseline['dictMeta'];
  stats: BuiltBaseline['stats'];
  training: BuiltBaseline['training'];
  sampleCount: number;
  signalSampleCount: number;
  dropped: { index: number; reason: string }[];
}

export type WorkerResponse =
  | { kind: 'ready'; id: number; compressorName: string; dictionaryMode: 'dictionary' | 'raw-fallback' }
  | { kind: 'baseline'; id: number; report: BaselineReport }
  | { kind: 'result'; id: number; result: ScoreResult }
  | { kind: 'error'; id: number | null; message: string };

let compressor: Awaited<ReturnType<typeof import('../engine/compress').createZstdCompressor>> | null = null;
let baseline: BuiltBaseline | null = null;

function reportFor(b: BuiltBaseline): BaselineReport {
  return {
    mode: b.mode,
    compressorName: compressor?.name ?? 'unknown',
    dictionaryMode: compressor?.dictionaryMode ?? 'raw-fallback',
    dictBytes: {
      author: b.authorDict.length,
      comparison: b.comparisonDict.length,
      reference: b.referenceDict.length,
      corpus: b.corpus.length,
    },
    dictMeta: b.dictMeta,
    stats: b.stats,
    training: b.training,
    sampleCount: b.sampleCount,
    signalSampleCount: b.signalSampleCount,
    dropped: [],
  };
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
  const req = event.data;
  try {
    if (req.kind === 'init') {
      const mod = await import('../engine/compress');
      compressor = await mod.createZstdCompressor();
      const res: WorkerResponse = {
        kind: 'ready',
        id: req.id,
        compressorName: compressor.name,
        dictionaryMode: compressor.dictionaryMode,
      };
      self.postMessage(res);
      return;
    }

    if (req.kind === 'build') {
      if (compressor === null) {
        const mod = await import('../engine/compress');
        compressor = await mod.createZstdCompressor();
      }
      const built = await buildBaseline({
        authorSamples: req.authorSamples,
        comparisonSamples: req.comparisonSamples,
        authorLabel: req.authorLabel,
        comparisonLabel: req.comparisonLabel,
      }, compressor);
      baseline = built.baseline;
      const report = reportFor(built.baseline);
      report.dropped = built.dropped;
      const res: WorkerResponse = { kind: 'baseline', id: req.id, report };
      self.postMessage(res);
      return;
    }

    if (req.kind === 'score') {
      if (baseline === null || compressor === null) {
        const res: WorkerResponse = {
          kind: 'error',
          id: req.id,
          message: 'No baseline built yet.',
        };
        self.postMessage(res);
        return;
      }
      const result = scoreText(baseline, compressor, req.text, { label: req.label });
      const res: WorkerResponse = { kind: 'result', id: req.id, result };
      self.postMessage(res);
      return;
    }
  } catch (error) {
    const res: WorkerResponse = {
      kind: 'error',
      id: 'id' in req ? req.id : null,
      message: error instanceof Error ? error.message : String(error),
    };
    self.postMessage(res);
  }
};
