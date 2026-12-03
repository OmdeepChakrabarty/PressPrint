"""Compression primitives: zstd dictionaries, normalized compression distance.

Training-free by construction: the only thing "learned" is a zstd dictionary,
which is a byte-level frequency table produced by zstd's own dictionary
trainer. No model weights, no gradients, no GPU.
"""

from __future__ import annotations

import threading
import zstandard as zstd

DEFAULT_LEVEL = 19
# All comparison dictionaries use the same size: compression ratios are only
# comparable when the dictionaries have the same capacity.
DICT_SIZE_AUTHOR = 32 * 1024
DICT_SIZE_REPO = 32 * 1024
DICT_SIZE_GENERIC = 32 * 1024
DICT_SIZE_REFERENCE = 8 * 1024

# zstd hard limit for dictionary content is 112640 bytes.
MAX_DICT_BYTES = 112640

_tls = threading.local()


def _compressor(dict_bytes: bytes | None, level: int = DEFAULT_LEVEL) -> zstd.ZstdCompressor:
    # Cache per thread, keyed by the dictionary bytes themselves. Keeping the
    # bytes in the cache value prevents id() reuse from returning a stale
    # compressor for a recycled object.
    key = (dict_bytes or b"", level)
    cache = getattr(_tls, "compressors", None)
    if cache is None:
        cache = {}
        _tls.compressors = cache
    comp = cache.get(key)
    if comp is None:
        kwargs = dict(
            level=level,
            write_checksum=False,
            write_content_size=False,
            write_dict_id=False,
        )
        if dict_bytes:
            zstd_dict = zstd.ZstdCompressionDict(dict_bytes)
            comp = zstd.ZstdCompressor(dict_data=zstd_dict, **kwargs)
        else:
            comp = zstd.ZstdCompressor(**kwargs)
        cache[key] = comp
    return comp


def compressed_size(data: bytes, dict_bytes: bytes | None = None, level: int = DEFAULT_LEVEL) -> int:
    if not data:
        return 0
    return len(_compressor(dict_bytes, level).compress(data))


def compression_ratio(data: bytes, dict_bytes: bytes | None = None, level: int = DEFAULT_LEVEL) -> float:
    """Compressed bytes per input byte. Lower is a better fit."""
    n = len(data)
    if n == 0:
        return 0.0
    return compressed_size(data, dict_bytes, level) / n


def normalized_compression_distance(
    x: bytes, y: bytes, dict_bytes: bytes | None = None, level: int = DEFAULT_LEVEL
) -> float:
    """NCD(x, y) = (C(xy) - min(C(x), C(y))) / max(C(x), C(y)).

    This is the Cilibrasi & Vitanyi formulation, computed with zstd.
    """
    if not x or not y:
        return 1.0
    cx = compressed_size(x, dict_bytes, level)
    cy = compressed_size(y, dict_bytes, level)
    cxy = compressed_size(x + b"\n" + y, dict_bytes, level)
    high = max(cx, cy)
    low = min(cx, cy)
    if high <= 0:
        return 1.0
    return max(0.0, min(1.5, (cxy - low) / high))


def train_dictionary(
    samples: list[bytes],
    size: int = DICT_SIZE_AUTHOR,
    fallback: bytes | None = None,
) -> tuple[bytes, dict]:
    """Train a zstd dictionary from samples, with a raw-content fallback.

    Returns ``(dict_bytes, metadata)``. zstd's trainer needs enough sample
    material; below that we fall back to a raw-content dictionary built from
    the (deduplicated, size-capped) sample corpus. Both are dictionaries in the
    zstd sense -- one is just not entropy-tuned.
    """
    size = max(1024, min(size, MAX_DICT_BYTES))
    samples = [s for s in samples if s]
    total = sum(len(s) for s in samples)
    meta: dict = {
        "method": "trained",
        "requested_size": size,
        "sample_count": len(samples),
        "sample_bytes": total,
        "dict_bytes": 0,
    }

    if len(samples) >= 8 and total >= max(8 * 1024, size // 2):
        try:
            trained = zstd.train_dictionary(size, samples, k=64, d=8, f=0, steps=4, threads=0)
            data = trained.as_bytes()
            meta["dict_bytes"] = len(data)
            return data, meta
        except zstd.ZstdError as exc:  # pragma: no cover - depends on data shape
            meta["trainer_error"] = str(exc)

    meta["method"] = "raw_content"
    corpus = fallback if fallback is not None else b"\n".join(samples)
    if not corpus:
        corpus = b"# PressPrint empty dictionary"
    data = corpus[-size:] if len(corpus) > size else corpus
    meta["dict_bytes"] = len(data)
    return data, meta


def sample_corpus(samples: list[bytes], max_bytes: int = 96 * 1024, per_sample: int = 8 * 1024) -> bytes:
    """Concatenate a bounded, deterministic sample corpus for NCD reference."""
    chunks: list[bytes] = []
    used = 0
    for s in samples:
        if not s:
            continue
        piece = s[:per_sample]
        if used + len(piece) > max_bytes:
            piece = piece[: max_bytes - used]
        if not piece:
            break
        chunks.append(piece)
        used += len(piece)
        if used >= max_bytes:
            break
    return b"\n".join(chunks)
