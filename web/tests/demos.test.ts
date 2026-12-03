import { describe, expect, it } from 'vitest';
import { buildBaseline } from '../src/engine/baseline';
import { createZstdCompressor, trainDictionary } from '../src/engine/compress';
import { scoreText } from '../src/engine/scoring';
import { DEMOS } from '../src/demos';

/**
 * Integration tests using the real zstd WebAssembly engine (the package ships
 * a Node-compatible build of the same WASM binary). These lock in the demo
 * scenarios' expected outcomes and prove the dictionary mechanics work: an
 * author's own text fits their dictionary better than a different author's.
 */

const compressor = await createZstdCompressor();

describe('real zstd WASM engine', () => {
  it('compresses repetitive text well and reports a sane compressor name', () => {
    const data = new TextEncoder().encode('the quick brown fox\n'.repeat(100));
    const raw = compressor.compressedSize(data);
    expect(raw).toBeGreaterThan(0);
    expect(raw).toBeLessThan(data.length / 2);
    expect(compressor.name).toContain('zstd');
  });

  it('gives a lower ratio under a matching raw-content dictionary', () => {
    const author = new TextEncoder().encode(
      'def parse_args(argv):\n    p = argparse.ArgumentParser()\n    p.add_argument("--verbose")\n'.repeat(30),
    );
    const other = new TextEncoder().encode(
      'The service processes each request in a resilient manner.\n'.repeat(30),
    );
    const sample = new TextEncoder().encode(
      'def parse_args(argv):\n    p = argparse.ArgumentParser()\n    p.add_argument("--out")\n    return p.parse_args(argv)\n',
    );
    const [authorDict] = trainDictionary([author]);
    const [otherDict] = trainDictionary([other]);
    const withAuthor = compressor.compressedSize(sample, authorDict);
    const withOther = compressor.compressedSize(sample, otherDict);
    expect(withAuthor).toBeLessThan(withOther);
  });
});

describe('demo scenarios (real engine)', () => {
  for (const demo of DEMOS) {
    it(`scenario "${demo.id}" builds a baseline and matches its expectation`, async () => {
      const { baseline } = await buildBaseline({
        authorSamples: demo.authorSamples,
        comparisonSamples: demo.comparisonSamples,
        authorLabel: demo.authorLabel,
        comparisonLabel: demo.comparisonLabel,
      });
      const result = scoreText(baseline, compressor, demo.newText, { label: demo.id });

      // Every scenario needs at least 5 signal samples for a reliable z-score.
      expect(baseline.stats.count).toBeGreaterThanOrEqual(5);
      expect(result.status).not.toBe('insufficient_signal');
      expect(result.status).not.toBe('insufficient_history');

      if (demo.id === 'code-two-authors') {
        expect(result.status).toBe('outlier');
      } else if (demo.id === 'essay-drift') {
        expect(result.status).toBe('outlier');
      } else if (demo.id === 'code-control') {
        expect(result.status).toBe('ok');
      }
    });
  }
});
