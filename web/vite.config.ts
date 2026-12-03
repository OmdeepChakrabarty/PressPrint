import { defineConfig } from 'vite';

export default defineConfig({
  // @bokuweb/zstd-wasm loads its .wasm binary relative to its own module URL
  // (new URL('./zstd.wasm', import.meta.url)). Pre-bundling that dependency into
  // node_modules/.vite would break the relative URL in dev, so it must be
  // excluded. In build mode Rollup sees the real file and emits the .wasm as a
  // hashed static asset with the correct MIME type.
  optimizeDeps: {
    exclude: ['@bokuweb/zstd-wasm'],
  },
  build: {
    target: 'es2022',
    sourcemap: false,
  },
  worker: {
    format: 'es',
  },
});
