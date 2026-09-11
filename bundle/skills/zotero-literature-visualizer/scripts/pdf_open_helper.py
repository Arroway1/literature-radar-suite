# ============XJQ(provide a loopback-only allowlisted Windows PDF opener)====================
from __future__ import annotations

import argparse
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable


MAX_BODY_BYTES = 8192
Launcher = Callable[[str], Any]


class RequestRejected(ValueError):
    """Raised when a request cannot safely resolve to an allowlisted PDF."""


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RequestRejected(f"Invalid opener manifest: {exc}") from exc
    if (
        not isinstance(raw, dict)
        or isinstance(raw.get("schema_version"), bool)
        or raw.get("schema_version") != 1
        or not isinstance(raw.get("token"), str)
        or len(raw["token"]) < 32
        or not isinstance(raw.get("papers"), dict)
    ):
        raise RequestRejected("Invalid opener manifest")
    if not all(isinstance(key, str) and key and isinstance(value, str) and value for key, value in raw["papers"].items()):
        raise RequestRejected("Invalid opener manifest paper map")
    return raw


def _windows_startfile(path: str) -> None:
    startfile = getattr(os, "startfile", None)
    if startfile is None:
        raise OSError("Windows default-application launch is unavailable")
    startfile(path)


def open_allowlisted_pdf(
    manifest_path: Path,
    token: str,
    paper_key: str,
    launcher: Launcher | None = None,
) -> dict[str, str]:
    manifest = load_manifest(Path(manifest_path))
    expected_token = manifest["token"]
    if not isinstance(token, str) or not hmac.compare_digest(token, expected_token):
        raise RequestRejected("Invalid opener token")
    raw_path = manifest["papers"].get(paper_key) if isinstance(paper_key, str) else None
    if not isinstance(raw_path, str):
        raise RequestRejected("Paper is not allowlisted")
    candidate = Path(raw_path)
    if candidate.suffix.lower() != ".pdf":
        raise RequestRejected("Allowlisted file is not a PDF")
    try:
        pdf = candidate.resolve(strict=True)
    except OSError as exc:
        raise RequestRejected("Allowlisted PDF does not exist") from exc
    if not pdf.is_file():
        raise RequestRejected("Allowlisted PDF does not exist")
    try:
        with pdf.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise RequestRejected("Allowlisted file is not a PDF")
    except OSError as exc:
        raise RequestRejected("Allowlisted PDF cannot be read") from exc
    (launcher or _windows_startfile)(str(pdf))
    return {"paper_key": paper_key, "path": str(pdf)}


def make_handler(manifest_path: Path, launcher: Launcher | None = None) -> type[BaseHTTPRequestHandler]:
    manifest_path = Path(manifest_path).resolve()

    class PdfOpenRequestHandler(BaseHTTPRequestHandler):
        server_version = "LiteraturePdfOpener/1"

        def log_message(self, _format: str, *_args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/open":
                self._send_json(404, {"error": "Not found"})
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/health":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                manifest = load_manifest(manifest_path)
            except RequestRejected as exc:
                self._send_json(500, {"error": str(exc)})
                return
            self._send_json(200, {"status": "ok", "manifest": manifest_path.name, "papers": len(manifest["papers"])})

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/open":
                self._send_json(404, {"error": "Not found"})
                return
            # Original source proceeded directly from the path check to Content-Length validation.
            # ============XJQ(reject non-file browser origins before any launch can occur)====================
            origin = self.headers.get("Origin")
            if origin not in (None, "null"):
                self._send_json(403, {"error": "Only a local file dashboard may request PDF opening"})
                return
            # ================XJQ(reject non-file browser origins before any launch can occur)END===============
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return
            if length > MAX_BODY_BYTES:
                self._send_json(413, {"error": "Request body is too large"})
                return
            if length <= 0:
                self._send_json(400, {"error": "Request body is required"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"error": "Malformed JSON"})
                return
            if not isinstance(payload, dict) or set(payload) - {"token", "paper_key"}:
                self._send_json(403, {"error": "Only token and paper_key are accepted"})
                return
            try:
                result = open_allowlisted_pdf(
                    manifest_path,
                    payload.get("token"),
                    payload.get("paper_key"),
                    launcher,
                )
            except RequestRejected as exc:
                self._send_json(403, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(500, {"error": f"Windows could not open the PDF: {exc}"})
                return
            self._send_json(200, result)

    return PdfOpenRequestHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open allowlisted dashboard PDFs in the Windows default reader.")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(Path(args.manifest)))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# ================XJQ(provide a loopback-only allowlisted Windows PDF opener)END===============
