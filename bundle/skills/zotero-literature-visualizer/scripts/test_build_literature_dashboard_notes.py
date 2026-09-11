# ============XJQ(test reading-note sidecar integration in the standard dashboard builder)====================
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from build_literature_dashboard import main


def dashboard_payload(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    marker = "window.__SLR_DASHBOARD_DATA__"
    assignment = text.index("=", text.index(marker)) + 1
    # Original source:
    # payload, _ = json.JSONDecoder().raw_decode(text, assignment)
    # ============XJQ(skip assignment whitespace before decoding generated dashboard data)====================
    while assignment < len(text) and text[assignment].isspace():
        assignment += 1
    payload, _ = json.JSONDecoder().raw_decode(text, assignment)
    # ================XJQ(skip assignment whitespace before decoding generated dashboard data)END===============
    return payload


class BuildLiteratureDashboardNotesTests(unittest.TestCase):
    def setUp(self) -> None:
        injected_temp_root = os.environ.get("CODEX_TEST_TMPDIR") or None
        self.temp = tempfile.TemporaryDirectory(dir=injected_temp_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.metadata = self.root / "metadata"
        self.metadata.mkdir(parents=True)
        self.papers = self.metadata / "papers.json"
        self.spec = self.root / "dashboard-spec.json"
        self.spec.write_text(
            json.dumps({"title": "Notes integration", "layout": "review-dashboard"}),
            encoding="utf-8",
        )
        self.pdf = str((self.root / "文献 <seed>.pdf").resolve())
        self.paper = {
            "rank": 42,
            "doi": "HTTPS://DOI.ORG/10.1000/ABC.1",
            "title": "A Stable Paper",
            "authors": ["Ada Lovelace", "Grace Hopper"],
            "local_pdf_path": "C:/stale/location.pdf",
        }
        self.write_papers(self.paper)

    def write_papers(self, paper: dict | list[dict]) -> None:
        records = paper if isinstance(paper, list) else [paper]
        self.papers.write_text(json.dumps({"papers": records}), encoding="utf-8")

    def write_sidecar(self, payload: dict | None = None) -> None:
        if payload is None:
            payload = {
                "schema_version": 1,
                "papers": {
                    "doi:10.1000/abc.1": {
                        "reading_status": "read",
                        "local_pdf_path": self.pdf,
                        "note_blocks": [
                            {"id": "sha256:one", "created_at": "2026-09-10T09:00:00+08:00", "content": "First note"},
                            {"id": "", "created_at": "bad", "content": "ignored"},
                            "also ignored",
                        ],
                    }
                },
            }
        (self.metadata / "reading-notes.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )

    def build(self, mode: str, name: str = "literature-dashboard") -> tuple[Path, dict]:
        output = self.root / f"output-{mode}"
        args = [
            "build",
            "--papers",
            str(self.papers),
            "--spec",
            str(self.spec),
            "--output-dir",
            str(output),
            "--dashboard-name",
            name,
            "--no-snapshot",
        ]
        if mode == "inline":
            args.append("--inline")
        self.assertEqual(main(args), 0)
        dashboard = output / f"{name}.html"
        data_path = dashboard if mode == "inline" else output / f"{name}-data.js"
        return dashboard, dashboard_payload(data_path)

    def assert_seeded_payload(self, payload: dict, rank: str) -> None:
        self.assertEqual(payload["papers"][0]["rank"], rank)
        self.assertEqual(payload["papers"][0]["local_pdf_path"], self.pdf)
        self.assertEqual(
            payload["reading_notes"],
            {
                rank: {
                    "paper_key": "doi:10.1000/abc.1",
                    "s": "read",
                    "local_pdf_path": self.pdf,
                    "note_blocks": [
                        {
                            "id": "sha256:one",
                            "created_at": "2026-09-10T09:00:00+08:00",
                            "content": "First note",
                        }
                    ],
                }
            },
        )

    def test_sidecar_overlays_inline_and_external_payloads_and_template_behavior(self) -> None:
        self.write_sidecar()

        inline_html, inline_payload = self.build("inline", "inline-dashboard")
        external_html, external_payload = self.build("external", "external-dashboard")

        self.assert_seeded_payload(inline_payload, "42")
        self.assert_seeded_payload(external_payload, "42")
        for dashboard in (inline_html, external_html):
            html = dashboard.read_text(encoding="utf-8")
            self.assertIn("function initNotesWithSeeds", html)
            self.assertIn("noteBlockIds", html)
            self.assertIn("data.reading_notes || {}", html)
            self.assertIn('// const notes = S.initNotes(`slr-notes:${spec.title || "dashboard"}|${papers.length}`);', html)
            self.assertIn("note-pdf-path", html)
            self.assertIn('notePdfPath.textContent = `${B("本地文献", "Local paper")}', html)
            self.assertIn('notePdfPath.setAttribute("aria-label"', html)
            self.assertIn('notePdfPath.addEventListener("click", () => window.location.assign(pdfLauncherUrl(paper)))', html)
            self.assertIn('entry.s === "read" ? " is-read" : ""', html)
            self.assertIn('data-reading-status="${esc(entry.s || "unread")}"', html)
            self.assertIn("#ff8b8b", html.lower())
            self.assertIn("16%", html)
            self.assertIn("10%", html)
            read_rule = re.search(r"\.card\.is-read\s*\{([^}]*)\}", html)
            self.assertIsNotNone(read_rule)
            self.assertNotRegex(read_rule.group(1), r"(?<![-\w])color\s*:")

    def test_absent_sidecar_keeps_compatible_empty_reading_notes(self) -> None:
        _, payload = self.build("inline")

        self.assertEqual(payload["reading_notes"], {})
        self.assertEqual(payload["papers"][0]["local_pdf_path"], "C:/stale/location.pdf")

    def test_invalid_top_level_sidecar_schema_fails(self) -> None:
        invalid_payloads = [
            {"schema_version": 2, "papers": {}},
            {"schema_version": True, "papers": {}},
            {"schema_version": "1", "papers": {}},
            {"schema_version": 1, "papers": []},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.write_sidecar(payload)
                with self.assertRaisesRegex(ValueError, "reading-notes.json"):
                    self.build("inline")

    # ============XJQ(execute browser seed merge and preserve local state)====================
    def test_browser_seed_merge_preserves_star_and_local_note_without_duplication(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required for the browser-state merge test")
        self.write_sidecar()
        dashboard, payload = self.build("inline", "browser-merge-dashboard")
        html = dashboard.read_text(encoding="utf-8")
        implementation_marker = "// ============XJQ(store browser notes by stable paper identity"
        function_start = html.index("function initNotesWithSeeds", html.index(implementation_marker))
        function_end = html.index("const legacyNotesKey", function_start)
        function_source = html[function_start:function_end]
        script = self.root / "browser-merge-test.js"
        script.write_text(
            "\n".join(
                [
                    'const stores = {legacy: {"42": {s: "reading", star: true, note: "Browser note", custom: "keep"}}, stable: {}};',
                    "const S = {initNotes(storageKey) { const state = stores[storageKey]; return {",
                    '  get(key) { return state[String(key)] || {}; },',
                    '  set(key, patch) { key = String(key); state[key] = Object.assign({}, state[key], patch); }',
                    "}; }};",
                    function_source,
                    f"const seeds = {json.dumps(payload['reading_notes'], ensure_ascii=False)};",
                    f"const papers = {json.dumps(payload['papers'], ensure_ascii=False)};",
                    'initNotesWithSeeds("stable", "legacy", seeds, papers);',
                    'initNotesWithSeeds("stable", "legacy", seeds, papers);',
                    'process.stdout.write(JSON.stringify(stores.stable["doi:10.1000/abc.1"]));',
                ]
            ),
            encoding="utf-8",
        )
        completed = subprocess.run(
            [node, str(script)],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        merged = json.loads(completed.stdout)
        self.assertTrue(merged["star"])
        self.assertEqual(merged["custom"], "keep")
        self.assertEqual(merged["s"], "read")
        self.assertEqual(merged["note"], "Browser note\n\nFirst note")
        self.assertEqual(merged["noteBlockIds"], ["sha256:one"])

    def test_stable_browser_state_survives_two_paper_rerank_and_count_change(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required for the stable-state migration test")
        dashboard, _ = self.build("inline", "stable-state-dashboard")
        html = dashboard.read_text(encoding="utf-8")
        implementation_marker = "// ============XJQ(store browser notes by stable paper identity"
        function_start = html.index("function initNotesWithSeeds", html.index(implementation_marker))
        function_end = html.index("const legacyNotesKey", function_start)
        function_source = html[function_start:function_end]
        script = self.root / "stable-state-test.js"
        script.write_text(
            "\n".join(
                [
                    'const stores = {legacy2: {"1": {note: "A legacy", star: true}, "2": {note: "B legacy"}}, stable: {}};',
                    'const S = {initNotes(key) { const state = stores[key] || (stores[key] = {}); return {',
                    'get(k) { return state[String(k)] || {}; },',
                    'set(k, patch) { k = String(k); state[k] = Object.assign({}, state[k], patch); }',
                    '}; }};',
                    function_source,
                    'const before = [{rank: "1", paper_key: "doi:a"}, {rank: "2", paper_key: "doi:b"}];',
                    'initNotesWithSeeds("stable", "legacy2", {}, before);',
                    'const after = [{rank: "9", paper_key: "doi:b"}, {rank: "7", paper_key: "doi:a"}, {rank: "3", paper_key: "doi:c"}];',
                    'const notes = initNotesWithSeeds("stable", "legacy3", {}, after);',
                    'process.stdout.write(JSON.stringify({a: notes.get("7"), b: notes.get("9"), c: notes.get("3")}));',
                ]
            ),
            encoding="utf-8",
        )
        completed = subprocess.run([node, str(script)], check=False, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        state = json.loads(completed.stdout)
        self.assertEqual(state["a"]["note"], "A legacy")
        self.assertTrue(state["a"]["star"])
        self.assertEqual(state["b"]["note"], "B legacy")
        self.assertEqual(state["c"], {})
    # ================XJQ(execute browser seed merge and preserve local state)END===============

    # ============XJQ(reject ambiguous persistent paper identities)====================
    def test_duplicate_doi_referenced_by_sidecar_fails(self) -> None:
        self.write_sidecar()
        self.write_papers([self.paper, dict(self.paper, rank=84, title="Duplicate DOI")])
        with self.assertRaisesRegex(ValueError, "Ambiguous.*doi:10.1000/abc.1"):
            self.build("inline", "duplicate-doi-dashboard")

    def test_duplicate_title_author_referenced_by_sidecar_fails(self) -> None:
        paper = dict(self.paper, doi="", rank=4, title="No DOI Paper", authors="Ada Lovelace; Grace Hopper")
        duplicate = dict(paper, rank=5)
        self.write_papers([paper, duplicate])
        key = "title:no doi paper|author:lovelace"
        self.write_sidecar({
            "schema_version": 1,
            "papers": {key: {
                "reading_status": "read",
                "local_pdf_path": self.pdf,
                "note_blocks": [{"id": "sha256:title", "created_at": "2026-09-10", "content": "Private"}],
            }},
        })
        with self.assertRaisesRegex(ValueError, "Ambiguous.*title:no doi paper"):
            self.build("inline", "duplicate-title-dashboard")
    # ================XJQ(reject ambiguous persistent paper identities)END===============

    def test_same_doi_maps_to_changed_current_rank(self) -> None:
        self.write_sidecar()
        changed = dict(self.paper, rank=907)
        self.write_papers(changed)

        _, payload = self.build("external", "reranked-dashboard")

        self.assert_seeded_payload(payload, "907")
        self.assertNotIn("42", payload["reading_notes"])

    # ============XJQ(test generated localhost PDF opener artifacts and browser wiring)====================
    def test_build_generates_allowlisted_pdf_opener_and_one_click_launcher(self) -> None:
        # Original test fixture path intentionally exercised HTML escaping but is not a legal Windows filename.
        # ============XJQ(use a legal on-disk PDF fixture for opener allowlist generation)====================
        self.pdf = str((self.root / "seed-paper.pdf").resolve())
        Path(self.pdf).write_bytes(b"%PDF-1.6\n")
        # ================XJQ(use a legal on-disk PDF fixture for opener allowlist generation)END===============
        self.write_sidecar()

        dashboard, payload = self.build("external", "opener-dashboard")
        output = dashboard.parent
        manifest_path = output / "opener-dashboard-pdf-helper.json"
        start_path = output / "start-pdf-helper.cmd"
        launcher_path = output / "opener-dashboard-pdf-open.html"

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        paper_key = "doi:10.1000/abc.1"
        self.assertEqual(manifest["schema_version"], 1)
        self.assertRegex(manifest["token"], r"^[A-Za-z0-9_-]{32,}$")
        self.assertEqual(manifest["papers"], {paper_key: self.pdf})
        self.assertEqual(payload["pdf_opener"]["endpoint"], "http://127.0.0.1:8765")
        self.assertEqual(payload["pdf_opener"]["token"], manifest["token"])
        self.assertEqual(payload["pdf_opener"]["manifest"], manifest_path.name)

        start_text = start_path.read_text(encoding="utf-8")
        self.assertIn("pythonw.exe", start_text.lower())
        self.assertIn("pdf_open_helper.py", start_text)
        self.assertIn(str(manifest_path.resolve()), start_text)
        self.assertIn("--port 8765", start_text)

        launcher = launcher_path.read_text(encoding="utf-8")
        self.assertIn('fetch(`${opener.endpoint}/health`', launcher)
        self.assertIn('fetch(`${opener.endpoint}/open`', launcher)
        self.assertIn('method: "POST"', launcher)
        self.assertIn('paper_key: paper.paper_key', launcher)
        self.assertIn('用系统阅读器打开 / Open in system reader', launcher)
        self.assertIn('请先运行 start-pdf-helper.cmd', launcher)
        self.assertIn('复制文件路径 / Copy path', launcher)
        self.assertIn('下载 PDF / Download PDF', launcher)
        self.assertNotIn('path: paper.local_pdf_path', launcher)

    def test_manifest_excludes_missing_and_non_pdf_files(self) -> None:
        existing_pdf = self.root / "existing.pdf"
        existing_pdf.write_bytes(b"%PDF-1.6\n")
        existing_text = self.root / "not-pdf.txt"
        existing_text.write_text("not pdf", encoding="utf-8")
        papers = [
            dict(self.paper, rank=1, doi="10.1000/existing", local_pdf_path=str(existing_pdf)),
            dict(self.paper, rank=2, doi="10.1000/missing", local_pdf_path=str(self.root / "missing.pdf")),
            dict(self.paper, rank=3, doi="10.1000/text", local_pdf_path=str(existing_text)),
        ]
        self.write_papers(papers)

        dashboard, _ = self.build("inline", "filtered-opener")
        manifest = json.loads((dashboard.parent / "filtered-opener-pdf-helper.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["papers"], {"doi:10.1000/existing": str(existing_pdf.resolve())})
    # ================XJQ(test generated localhost PDF opener artifacts and browser wiring)END===============


if __name__ == "__main__":
    unittest.main()
# ================XJQ(test reading-note sidecar integration in the standard dashboard builder)END===============
