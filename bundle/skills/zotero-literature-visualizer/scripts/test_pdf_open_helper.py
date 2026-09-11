# ============XJQ(test the loopback-only allowlisted PDF opener)====================
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from pdf_open_helper import RequestRejected, make_handler, open_allowlisted_pdf


class PdfOpenHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        injected_temp_root = os.environ.get("CODEX_TEST_TMPDIR") or None
        self.temp = tempfile.TemporaryDirectory(dir=injected_temp_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "paper.pdf"
        self.pdf.write_bytes(b"%PDF-1.6\n")
        self.non_pdf = self.root / "paper.txt"
        self.non_pdf.write_text("not a PDF", encoding="utf-8")
        self.token = "t" * 43
        self.paper_key = "doi:10.1002/mrm.26965"
        self.manifest = self.root / "dashboard-pdf-helper.json"

    def write_manifest(self, papers: dict[str, str] | None = None) -> Path:
        payload = {
            "schema_version": 1,
            "token": self.token,
            "papers": papers if papers is not None else {self.paper_key: str(self.pdf)},
        }
        self.manifest.write_text(json.dumps(payload), encoding="utf-8")
        return self.manifest

    def test_open_allowlisted_pdf_calls_windows_default_reader(self) -> None:
        manifest = self.write_manifest()
        with patch("os.startfile", create=True) as startfile:
            result = open_allowlisted_pdf(manifest, self.token, self.paper_key)
        startfile.assert_called_once_with(str(self.pdf.resolve()))
        self.assertEqual(result["paper_key"], self.paper_key)
        self.assertEqual(result["path"], str(self.pdf.resolve()))

    def test_rejects_untrusted_inputs_before_launch(self) -> None:
        cases = [
            ("wrong-token", self.paper_key, {self.paper_key: str(self.pdf)}, "Invalid opener token"),
            (self.token, "doi:unknown", {self.paper_key: str(self.pdf)}, "not allowlisted"),
            (self.token, self.paper_key, {self.paper_key: str(self.non_pdf)}, "not a PDF"),
            (self.token, self.paper_key, {self.paper_key: str(self.root / "missing.pdf")}, "does not exist"),
        ]
        for token, key, papers, message in cases:
            with self.subTest(message=message):
                manifest = self.write_manifest(papers)
                with patch("os.startfile", create=True) as startfile:
                    with self.assertRaisesRegex(RequestRejected, message):
                        open_allowlisted_pdf(manifest, token, key)
                startfile.assert_not_called()

    def test_http_health_open_and_cors_preflight(self) -> None:
        self.write_manifest()
        launched: list[str] = []
        server = __import__("http.server").server.ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.manifest, launched.append)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)

        connection.request("GET", "/health")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["status"], "ok")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "null")

        connection.request("OPTIONS", "/open")
        response = connection.getresponse()
        self.assertEqual(response.status, 204)
        response.read()

        body = json.dumps({"token": self.token, "paper_key": self.paper_key})
        connection.request("POST", "/open", body=body, headers={"Content-Type": "application/json", "Origin": "null"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["paper_key"], self.paper_key)
        self.assertEqual(launched, [str(self.pdf.resolve())])
        connection.close()

    def test_http_rejects_malformed_oversized_and_untrusted_requests(self) -> None:
        self.write_manifest()
        launched: list[str] = []
        server = __import__("http.server").server.ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.manifest, launched.append)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        cases = [
            (b"{", {}, 400),
            (b"x" * 8193, {}, 413),
            (json.dumps({"token": "wrong", "paper_key": self.paper_key}).encode(), {"Origin": "null"}, 403),
            (json.dumps({"token": self.token, "paper_key": "doi:unknown", "path": "C:/Windows/notepad.exe"}).encode(), {"Origin": "null"}, 403),
            # ============XJQ(reject requests originating from non-local web pages)====================
            (json.dumps({"token": self.token, "paper_key": self.paper_key}).encode(), {"Origin": "https://example.invalid"}, 403),
            # ================XJQ(reject requests originating from non-local web pages)END===============
        ]
        for body, extra_headers, expected in cases:
            with self.subTest(expected=expected, length=len(body)):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                headers = {"Content-Type": "application/json", **extra_headers}
                connection.request("POST", "/open", body=body, headers=headers)
                response = connection.getresponse()
                self.assertEqual(response.status, expected)
                response.read()
                connection.close()
        self.assertEqual(launched, [])


if __name__ == "__main__":
    unittest.main()
# ================XJQ(test the loopback-only allowlisted PDF opener)END===============
