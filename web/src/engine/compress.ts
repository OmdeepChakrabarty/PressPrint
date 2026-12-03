/**
 * Compression primitives, ported from pressprint/compress.py.
 *
 * Training-free by construction: the only thing "learned" is a zstd
 * dictionary, which is a byte-level frequency table. The browser cannot run
 * zstd's dictionary trainer, so every dictionary here is a *raw-content*
 * dictionary (a bounded tail of the corpus) — exactly the fallback
 * pressprint/compress.py uses when the trainer is unavailable. Raw-content
 * dictionaries are valid zstd dictionaries; they are just not entropy-tuned.
 *
 * Compression runs on zstd compiled to WebAssembly (@bokuweb/zstd-wasm), which
 * exposes ZSTD_compress_usingDict with a raw dictionary buffer. If dictionary
 * compression fails at runtime, we fall back to raw compression and say so —
 * results are never faked.
 */

export const DEFAULT_LEVEL = 19;
// All comparison dictionaries use the same size: compression ratios are only
// comparable when the dictionaries have the same capacity.
export const DICT_SIZE_AUTHOR = 32 * 1024;
export const DICT_SIZE_COMPARISON = 32 * 1024;
export const DICT_SIZE_REFERENCE = 8 * 1024;

/** zstd hard limit for dictionary content is 112640 bytes. */
export const MAX_DICT_BYTES = 112640;

export interface DictMeta {
  method: 'raw_content';
  requested_size: number;
  sample_count: number;
  sample_bytes: number;
  dict_bytes: number;
}

export interface Compressor {
  readonly name: string;
  /** Compressed bytes for `data`, optionally under a raw-content dictionary. */
  compressedSize(data: Uint8Array, dict?: Uint8Array | null): number;
}

/** A compressor that reports whether dictionary mode is actually active. */
export type CompressorWithMode = Compressor & {
  readonly dictionaryMode: 'dictionary' | 'raw-fallback';
};

interface ZstdModule {
  init(path?: string): Promise<void>;
  compress(buf: Uint8Array, level?: number): Uint8Array;
  compressUsingDict?(cctx: number, buf: Uint8Array, dict: Uint8Array, level?: number): Uint8Array;
  createCCtx?(): number;
  freeCCtx?(cctx: number): void;
}

/** Concatenate byte arrays with a separator byte. */
function joinBytes(parts: readonly Uint8Array[], separator: number): Uint8Array {
  if (parts.length === 0) return new Uint8Array(0);
  let total = parts.length - 1;
  for (const p of parts) total += p.length;
  const out = new Uint8Array(total);
  let offset = 0;
  for (let i = 0; i < parts.length; i++) {
    if (i > 0) out[offset++] = separator;
    out.set(parts[i]!, offset);
    offset += parts[i]!.length;
  }
  return out;
}

/**
 * Train a zstd dictionary from samples, with a raw-content dictionary.
 *
 * Returns (dict_bytes, metadata). The zstd trainer needs compiled WASM
 * entrypoints the browser build does not ship, so this port always produces a
 * raw-content dictionary built from the (size-capped) sample corpus — the same
 * fallback pressprint uses for small corpora.
 */
export function trainDictionary(
  samples: readonly Uint8Array[],
  size: number = DICT_SIZE_AUTHOR,
  fallback?: Uint8Array,
): [Uint8Array, DictMeta] {
  const capped = Math.max(1024, Math.min(size, MAX_DICT_BYTES));
  const kept = samples.filter((s) => s.length > 0);
  const total = kept.reduce((n, s) => n + s.length, 0);
  const meta: DictMeta = {
    method: 'raw_content',
    requested_size: capped,
    sample_count: kept.length,
    sample_bytes: total,
    dict_bytes: 0,
  };
  let corpus = fallback ?? joinBytes(kept, 0x0a);
  if (corpus.length === 0) {
    corpus = new TextEncoder().encode('# PressPrint empty dictionary');
  }
  const data = corpus.length > capped ? corpus.slice(-capped) : corpus;
  meta.dict_bytes = data.length;
  return [data, meta];
}

/** Concatenate a bounded, deterministic sample corpus for NCD reference. */
export function sampleCorpus(
  samples: readonly Uint8Array[],
  maxBytes: number = 96 * 1024,
  perSample: number = 8 * 1024,
): Uint8Array {
  const chunks: Uint8Array[] = [];
  let used = 0;
  for (const s of samples) {
    if (s.length === 0) continue;
    let piece = s.subarray(0, perSample);
    if (used + piece.length > maxBytes) {
      piece = piece.subarray(0, maxBytes - used);
    }
    if (piece.length === 0) break;
    chunks.push(piece);
    used += piece.length;
    if (used >= maxBytes) break;
  }
  return joinBytes(chunks, 0x0a);
}

export function compressionRatio(
  data: Uint8Array,
  compressor: Compressor,
  dict?: Uint8Array | null,
): number {
  const n = data.length;
  if (n === 0) return 0;
  return compressor.compressedSize(data, dict) / n;
}

/**
 * NCD(x, y) = (C(xy) - min(C(x), C(y))) / max(C(x), C(y)).
 *
 * The Cilibrasi & Vitanyi formulation, computed with zstd. Diagnostic metric
 * only — see DECISIONS.md decision 6.
 */
export function normalizedCompressionDistance(
  x: Uint8Array,
  y: Uint8Array,
  compressor: Compressor,
  dict?: Uint8Array | null,
): number {
  if (x.length === 0 || y.length === 0) return 1.0;
  const cx = compressor.compressedSize(x, dict);
  const cy = compressor.compressedSize(y, dict);
  const cxy = compressor.compressedSize(joinBytes([x, y], 0x0a), dict);
  const high = Math.max(cx, cy);
  const low = Math.min(cx, cy);
  if (high <= 0) return 1.0;
  return Math.max(0, Math.min(1.5, (cxy - low) / high));
}

/**
 * Load the zstd WASM module exactly once per page/worker. Calling init()
 * twice re-instantiates the module and invalidates in-flight state, so the
 * promise is cached module-wide.
 */
let modulePromise: Promise<ZstdModule> | null = null;

function loadZstd(): Promise<ZstdModule> {
  if (modulePromise === null) {
    modulePromise = (async () => {
      const mod = (await import('@bokuweb/zstd-wasm')) as unknown as ZstdModule;
      await mod.init();
      return mod;
    })();
  }
  return modulePromise;
}

/**
 * Build a Compressor backed by zstd compiled to WebAssembly.
 *
 * Dictionary mode is feature-detected: if `compressUsingDict` is missing from
 * the WASM build, or a dictionary compression call fails, dictionary requests
 * fall back to raw compression and the compressor reports that honestly via
 * `dictionaryMode`.
 */
export async function createZstdCompressor(): Promise<CompressorWithMode> {
  const mod = await loadZstd();
  const hasDictApi =
    typeof mod.compressUsingDict === 'function' &&
    typeof mod.createCCtx === 'function' &&
    typeof mod.freeCCtx === 'function';

  let dictionaryMode: 'dictionary' | 'raw-fallback' = hasDictApi ? 'dictionary' : 'raw-fallback';

  const raw = (data: Uint8Array): number => mod.compress(data, DEFAULT_LEVEL).length;

  const compressor = {
    get name(): string {
      return dictionaryMode === 'dictionary'
        ? `zstd-wasm (level ${DEFAULT_LEVEL}, raw-content dictionaries)`
        : `zstd-wasm (level ${DEFAULT_LEVEL}, raw compression; dictionary mode unavailable)`;
    },
    get dictionaryMode(): 'dictionary' | 'raw-fallback' {
      return dictionaryMode;
    },
    compressedSize(data: Uint8Array, dict?: Uint8Array | null): number {
      if (data.length === 0) return 0;
      if (dict && dict.length > 0 && dictionaryMode === 'dictionary') {
        // A fresh CCtx per call: zstd keeps raw-content dictionary state on a
        // reused context (chain continuation), which silently corrupts results
        // across successive dictionary loads. A fresh context per call removes
        // that state entirely, matching python-zstandard's reset-per-call
        // behaviour. The cost is negligible next to compression itself.
        const cctx = mod.createCCtx!();
        try {
          return mod.compressUsingDict!(cctx, data, dict, DEFAULT_LEVEL).length;
        } catch {
          // Never fake results: degrade to raw compression and label it.
          dictionaryMode = 'raw-fallback';
        } finally {
          mod.freeCCtx!(cctx);
        }
      }
      return raw(data);
    },
  };
  return compressor;
}
