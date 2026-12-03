"""Interactive dashboard: static HTML export and a local live-scoring server.

The HTML is self-contained (no CDN, no tracking, no network calls) so it can be
opened from disk or hosted on any free static host. The optional live server
uses only the Python standard library.
"""

from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .baseline import Baseline
from .scoring import score_text

TEMPLATE = Path(__file__).parent / "templates" / "dashboard.html"
MAX_POST_BYTES = 2 * 1024 * 1024


def build_payload(
    baseline: Baseline,
    timeline: list[dict],
    details: dict[str, dict] | None = None,
    threshold: float = 2.5,
    timings: dict | None = None,
    static: bool = True,
) -> dict:
    stats = baseline.stats or {}
    return {
        "schema": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo": baseline.repo,
        "author": baseline.author,
        "language": baseline.language,
        "baseline_commits": baseline.commit_count,
        "baseline_created": baseline.created,
        "created": baseline.created,
        "threshold": threshold,
        "stats": {k: stats.get(k) for k in ("mean", "std", "count", "reliable")},
        "dict_meta": baseline.dict_meta,
        "timings": timings or {},
        "reference_label": "reference dictionary, illustrative",
        "timeline": timeline,
        "details": details or {},
        "static": static,
    }


def _embed_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c").replace("&", "\\u0026")


def render_html(payload: dict, live: bool = False) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    return template.replace("__PRESSPRINT_DATA__", _embed_json(payload)).replace(
        "__LIVE__", "true" if live else "false"
    )


def write_html(payload: dict, out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(payload, live=False), encoding="utf-8")
    return path


def serve(
    baseline: Baseline,
    payload: dict,
    host: str = "127.0.0.1",
    port: int = 8000,
    threshold: float = 2.5,
    quiet: bool = False,
) -> None:
    """Serve the dashboard plus a JSON scoring endpoint at ``/score``."""
    page = render_html(payload, live=True).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: D401 - stdlib signature
            if not quiet:
                super().log_message(fmt, *args)

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 - stdlib API
            if self.path in ("/", "/index.html"):
                self._send(200, page, "text/html; charset=utf-8")
            elif self.path == "/health":
                self._send(200, b'{"status":"ok"}', "application/json")
            elif self.path == "/data.json":
                self._send(200, json.dumps(payload).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def do_POST(self):  # noqa: N802 - stdlib API
            if self.path != "/score":
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_POST_BYTES:
                self._send(413, b'{"error":"payload too large or empty"}', "application/json")
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8", "replace"))
                text = str(body.get("text", ""))
            except (ValueError, OSError):
                self._send(400, b'{"error":"invalid JSON"}', "application/json")
                return
            result = score_text(baseline, text, threshold=threshold, label="pasted text")
            self._send(200, json.dumps(result).encode(), "application/json")

    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"PressPrint dashboard serving {baseline.author!r} at {url}")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
