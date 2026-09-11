# ============XJQ(test dashboard reading-note synchronization)====================
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("sync_reading_note.py")

# ============XJQ(import functions for focused normalization tests)====================
sys.path.insert(0, str(SCRIPT.parent))
from sync_reading_note import normalize_doi  # noqa: E402
# ================XJQ(import functions for focused normalization tests)END===============


def normalized_note(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n"))


def note_digest(text: str) -> str:
    return hashlib.sha256(normalized_note(text).encode("utf-8")).hexdigest()


# ============XJQ(parse inline dashboard payload in concurrency assertions)====================
def inline_dashboard_payload(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    marker = "window.__SLR_DASHBOARD_DATA__"
    assignment = text.index("=", text.index(marker)) + 1
    while assignment < len(text) and text[assignment].isspace():
        assignment += 1
    payload, _ = json.JSONDecoder().raw_decode(text, assignment)
    return payload
# ================XJQ(parse inline dashboard payload in concurrency assertions)END===============


class SyncReadingNoteTests(unittest.TestCase):
    def setUp(self) -> None:
        injected_temp_root = os.environ.get("CODEX_TEST_TMPDIR") or None
        self.temp = tempfile.TemporaryDirectory(dir=injected_temp_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.review = self.root / "review"
        (self.review / "metadata").mkdir(parents=True)
        self.dashboard = self.review / "literature-dashboard.html"
        self.dashboard.write_text(
            '<html><script>window.__SLR_DASHBOARD_DATA__ = {"papers": []};</script></html>',
            encoding="utf-8",
        )
        self.pdf = (self.root / "paper.pdf").resolve()
        self.pdf.write_bytes(b"not-a-real-pdf")
        self.note = self.root / "note.md"
        self.note.write_text("Question\nAnswer\n", encoding="utf-8")
        self.spec = self.review / "dashboard-spec.json"
        self.spec.write_text(json.dumps({"title": "Review"}), encoding="utf-8")
        self.papers = self.review / "metadata" / "papers.json"
        self.paper = {
            "rank": 7,
            "doi": "https://doi.org/10.1000/ABC.1",
            "title": "A Test Paper: Methods",
            "authors": ["Ada Lovelace", "Grace Hopper"],
            "local_pdf_path": str(self.pdf),
        }
        self.write_papers([self.paper])
        self.builder = self.root / "fake_builder.py"
        self.write_builder(succeed=True)

    def write_papers(self, papers: list[dict]) -> None:
        self.papers.write_text(json.dumps({"papers": papers}), encoding="utf-8")

    def write_builder(
        self,
        *,
        succeed: bool,
        wrong_card: bool = False,
        noisy_failure: bool = False,
        external_src: str | None = None,
        race_rebuild: bool = False,
    ) -> None:
        if not succeed:
            if noisy_failure:
                source = (
                    "import sys\n"
                    "print('stdout-start-' + 'o' * 9000 + '-stdout-end')\n"
                    "print('stderr-start-' + 'e' * 9000 + '-stderr-end', file=sys.stderr)\n"
                    "raise SystemExit(3)\n"
                )
            else:
                source = "import sys\nraise SystemExit(3)\n"
        else:
            source = """
import argparse
import json
import re
import time
import unicodedata
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("command")
p.add_argument("--papers")
p.add_argument("--spec")
p.add_argument("--output-dir")
p.add_argument("--dashboard-name")
p.add_argument("--inline", action="store_true")
p.add_argument("--no-snapshot", action="store_true")
a = p.parse_args()
name = a.dashboard_name if a.dashboard_name.endswith(".html") else a.dashboard_name + ".html"
out = Path(a.output_dir) / name
sidecar = json.loads((Path(a.output_dir) / "metadata" / "reading-notes.json").read_text(encoding="utf-8"))
paper_key, entry = next(iter(sidecar["papers"].items()))
papers = json.loads(Path(a.papers).read_text(encoding="utf-8"))["papers"]

def doi_key(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"^doi\\s*:\\s*", "", text)
    text = re.sub(r"^https?://(?:dx\\.)?doi\\.org/", "", text)
    return "doi:" + text.rstrip(". ,;") if text else ""

def text_key(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join("".join(char if char.isalnum() else " " for char in text).split())

def stable_key(paper):
    doi = doi_key(paper.get("doi"))
    if doi:
        return doi
    authors = paper.get("authors") or []
    first_author = authors[0] if isinstance(authors, list) and authors else authors
    tokens = text_key(first_author).split()
    return f'title:{text_key(paper.get("title"))}|author:{tokens[-1] if tokens else ""}'

card = next(paper for paper in papers if stable_key(paper) == paper_key)
rank = str(card["rank"])
card["local_pdf_path"] = entry["local_pdf_path"]
resolved = {
    "paper_key": paper_key,
    "s": entry["reading_status"],
    "local_pdf_path": entry["local_pdf_path"],
    "note_blocks": entry["note_blocks"],
}
if __WRONG_CARD__:
    wrong_rank = str(int(card["rank"]) + 1)
    papers.append({
        "rank": int(wrong_rank),
        "doi": "10.1000/wrong-card",
        "title": "Wrong Card",
        "authors": ["Wrong Author"],
        "local_pdf_path": entry["local_pdf_path"],
    })
    reading_notes = {wrong_rank: resolved}
else:
    reading_notes = {rank: resolved}
payload = {"papers": papers, "reading_notes": reading_notes}
if __RACE_REBUILD__ and len(resolved["note_blocks"]) == 1:
    time.sleep(1.5)
assignment = "window.__SLR_DASHBOARD_DATA__ = " + json.dumps(payload, ensure_ascii=False) + ";"
if a.inline:
    data_markup = f"<script>{assignment}</script>"
else:
    data_name = Path(name).with_suffix("").name + "-data.js"
    (Path(a.output_dir) / data_name).write_text(assignment, encoding="utf-8")
    data_markup = f'<script src="{__EXTERNAL_SRC__ or data_name}"></script>'
out.write_text(
    f'<html>{data_markup}<style>.note-pdf-path{{color:#ff8b8b}} .is-read{{}}</style>'
    f'<section>{entry["note_blocks"][-1]["id"]}</section></html>',
    encoding="utf-8",
)
""".replace("__WRONG_CARD__", repr(wrong_card)).replace(
                "__EXTERNAL_SRC__", repr(external_src)
            ).replace("__RACE_REBUILD__", repr(race_rebuild))
        self.builder.write_text(source.strip() + "\n", encoding="utf-8")

    # ============XJQ(configure external-data dashboard fixtures)====================
    def use_external_dashboard(self, src: str = "literature-dashboard-data.js") -> None:
        self.dashboard.write_text(
            f'<html><script src="{src}"></script><style>.note-pdf-path{{color:#ff8b8b}} .is-read{{}}</style></html>',
            encoding="utf-8",
        )
    # ================XJQ(configure external-data dashboard fixtures)END===============

    def sync_arguments(self, *, note_file: Path | None = None) -> list[str]:
        return [
            "--dashboard",
            str(self.dashboard),
            "--pdf",
            str(self.pdf),
            "--note-file",
            str(note_file or self.note),
            "--builder",
            str(self.builder),
        ]

    def run_sync(self, *extra: str, note_file: Path | None = None) -> subprocess.CompletedProcess[str]:
        command = [
            sys.executable,
            "-X",
            "utf8",
            str(SCRIPT),
            *self.sync_arguments(note_file=note_file),
            *extra,
        ]
        return subprocess.run(
            command, text=True, encoding="utf-8", errors="replace", capture_output=True, check=False
        )

    def result_json(self, result: subprocess.CompletedProcess[str]) -> dict:
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def sidecar_json(self) -> dict:
        return json.loads((self.review / "metadata" / "reading-notes.json").read_text(encoding="utf-8"))

    def seed_existing_sidecar(self) -> tuple[Path, bytes]:
        sidecar = self.review / "metadata" / "reading-notes.json"
        sidecar.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "papers": {
                        "doi:10.1000/abc.1": {
                            "doi": "10.1000/abc.1",
                            "title": self.paper["title"],
                            "first_author": "lovelace",
                            "local_pdf_path": str(self.pdf),
                            "reading_status": "reading",
                            "note_blocks": [{"id": "sha256:old", "created_at": "old", "content": "Old"}],
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return sidecar, sidecar.read_bytes()

    def assert_sidecar_unchanged_without_backup(self, sidecar: Path, original: bytes) -> None:
        self.assertEqual(sidecar.read_bytes(), original)
        self.assertEqual(list(sidecar.parent.glob(f"{sidecar.name}.*.bak")), [])

    # ============XJQ(test DOI trailing-closer normalization)====================
    def test_normalize_doi_strips_only_unmatched_trailing_closers(self) -> None:
        self.assertEqual(normalize_doi("10.1000/abc(foo)"), "10.1000/abc(foo)")
        self.assertEqual(normalize_doi("10.1000/abc(foo))]}"), "10.1000/abc(foo)")
        self.assertEqual(normalize_doi("10.1000/abc[part]"), "10.1000/abc[part]")
    # ================XJQ(test DOI trailing-closer normalization)END===============

    def test_doi_match_is_independent_of_rank(self) -> None:
        other = dict(self.paper, rank=1, doi="10.1000/other", local_pdf_path="C:/other.pdf")
        target = dict(self.paper, rank=99, local_pdf_path="C:/not-the-cli-path.pdf")
        self.write_papers([other, target])

        payload = self.result_json(self.run_sync("--doi", "DOI:10.1000/abc.1"))

        self.assertIs(payload["matched"], True)
        self.assertEqual(payload["match_method"], "doi")
        self.assertEqual(payload["matched_title"], self.paper["title"])
        self.assertEqual(payload["paper_key"], "doi:10.1000/abc.1")

    def test_zero_doi_matches_fall_back_to_exact_resolved_pdf_path(self) -> None:
        payload = self.result_json(self.run_sync("--doi", "10.1000/not-in-dashboard"))

        self.assertIs(payload["matched"], True)
        self.assertEqual(payload["match_method"], "pdf_path")
        self.assertEqual(payload["paper_key"], "doi:10.1000/abc.1")

    def test_title_and_first_author_fallback(self) -> None:
        paper = dict(self.paper, doi="", local_pdf_path="C:/different.pdf")
        self.write_papers([paper])

        payload = self.result_json(
            self.run_sync("--title", "  A test paper METHODS ", "--first-author", "Ada Lovelace")
        )

        self.assertIs(payload["matched"], True)
        self.assertEqual(payload["match_method"], "title_first_author")
        self.assertEqual(payload["paper_key"], "title:a test paper methods|author:lovelace")

    def test_ambiguous_and_missing_matches_stop_before_mutation(self) -> None:
        duplicate = dict(self.paper, rank=8)
        self.write_papers([self.paper, duplicate])
        ambiguous = self.run_sync("--doi", "10.1000/abc.1")
        self.assertNotEqual(ambiguous.returncode, 0)
        self.assertFalse((self.review / "metadata" / "reading-notes.json").exists())

        self.write_papers([dict(self.paper, doi="", local_pdf_path="C:/different.pdf")])
        missing = self.run_sync("--doi", "10.1000/missing")
        self.assertNotEqual(missing.returncode, 0)
        self.assertFalse((self.review / "metadata" / "reading-notes.json").exists())

    def test_idempotent_append_leaves_duplicate_sidecar_byte_identical(self) -> None:
        first = self.result_json(self.run_sync())
        sidecar = self.review / "metadata" / "reading-notes.json"
        first_bytes = sidecar.read_bytes()

        second = self.result_json(self.run_sync())

        self.assertTrue(first["changed"])
        self.assertFalse(first["duplicate"])
        self.assertFalse(second["changed"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(sidecar.read_bytes(), first_bytes)

    def test_status_only_reading_to_read_updates_duplicate_block(self) -> None:
        digest = note_digest("Question\nAnswer\n")
        block_id = f"sha256:{digest}"
        sidecar = self.review / "metadata" / "reading-notes.json"
        sidecar.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "papers": {
                        "doi:10.1000/abc.1": {
                            "doi": "10.1000/abc.1",
                            "title": self.paper["title"],
                            "first_author": "lovelace",
                            "local_pdf_path": str(self.pdf),
                            "reading_status": "reading",
                            "updated_at": "old-update",
                            "note_blocks": [
                                {"id": block_id, "created_at": "old", "content": "Question\nAnswer"}
                            ],
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        before = self.sidecar_json()["papers"]["doi:10.1000/abc.1"]

        payload = self.result_json(self.run_sync("--status", "read"))
        after = self.sidecar_json()["papers"]["doi:10.1000/abc.1"]

        self.assertTrue(payload["changed"])
        self.assertTrue(payload["duplicate"])
        self.assertEqual(payload["status"], "read")
        self.assertEqual(len(after["note_blocks"]), 1)
        self.assertEqual(
            {key: value for key, value in after.items() if key not in {"reading_status", "updated_at"}},
            {key: value for key, value in before.items() if key not in {"reading_status", "updated_at"}},
        )

    def test_existing_blocks_are_preserved_and_existing_sidecar_is_backed_up(self) -> None:
        sidecar = self.review / "metadata" / "reading-notes.json"
        old_block = {"block_id": "reading-note-old", "sha256": "old", "content": "Old note"}
        sidecar.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "papers": {
                        "doi:10.1000/abc.1": {
                            "reading_status": "reading",
                            "local_pdf_path": str(self.pdf),
                            "note_blocks": [old_block],
                            "custom": "preserve-me",
                        }
                    },
                    "custom_root": "preserve-me-too",
                }
            ),
            encoding="utf-8",
        )

        payload = self.result_json(self.run_sync())
        updated = self.sidecar_json()

        self.assertEqual(updated["custom_root"], "preserve-me-too")
        self.assertEqual(updated["papers"]["doi:10.1000/abc.1"]["custom"], "preserve-me")
        self.assertEqual(updated["papers"]["doi:10.1000/abc.1"]["note_blocks"][0], old_block)
        self.assertEqual(len(updated["papers"]["doi:10.1000/abc.1"]["note_blocks"]), 2)
        self.assertTrue(Path(payload["backup"]).exists())

    def test_preflight_failure_creates_no_sidecar(self) -> None:
        self.spec.unlink()

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.review / "metadata" / "reading-notes.json").exists())

    def test_match_failure_preserves_existing_sidecar_and_creates_no_backup(self) -> None:
        sidecar, original = self.seed_existing_sidecar()
        self.write_papers([dict(self.paper, doi="", local_pdf_path="C:/different.pdf")])

        result = self.run_sync("--doi", "10.1000/missing")

        self.assertNotEqual(result.returncode, 0)
        self.assert_sidecar_unchanged_without_backup(sidecar, original)

    def test_unreadable_dashboard_preflight_preserves_existing_sidecar_and_creates_no_backup(self) -> None:
        sidecar, original = self.seed_existing_sidecar()
        self.dashboard.write_bytes(b"\xff\xfe\x00")

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assert_sidecar_unchanged_without_backup(sidecar, original)

    def test_malformed_spec_preflight_preserves_existing_sidecar_and_creates_no_backup(self) -> None:
        sidecar, original = self.seed_existing_sidecar()
        self.spec.write_text("{", encoding="utf-8")

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assert_sidecar_unchanged_without_backup(sidecar, original)

    def test_non_object_spec_preflight_preserves_existing_sidecar_and_creates_no_backup(self) -> None:
        sidecar, original = self.seed_existing_sidecar()
        self.spec.write_text("[]", encoding="utf-8")

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assert_sidecar_unchanged_without_backup(sidecar, original)

    def test_rebuild_failure_retains_valid_sidecar_and_reports_stale(self) -> None:
        self.write_builder(succeed=False)

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        sidecar = self.sidecar_json()
        self.assertEqual(sidecar["schema_version"], 1)
        self.assertIn("stale", (result.stdout + result.stderr).lower())

    # ============XJQ(test bounded structured builder diagnostics)====================
    def test_rebuild_failure_reports_bounded_subprocess_diagnostics(self) -> None:
        self.write_builder(succeed=False, noisy_failure=True)

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stderr[result.stderr.index("{") :])
        failure = payload["builder_error"]
        self.assertEqual(failure["returncode"], 3)
        self.assertIn("stdout-start-", failure["stdout"])
        self.assertIn("-stdout-end", failure["stdout"])
        self.assertIn("stderr-start-", failure["stderr"])
        self.assertIn("-stderr-end", failure["stderr"])
        self.assertLessEqual(len(failure["stdout"]), 4096)
        self.assertLessEqual(len(failure["stderr"]), 4096)
    # ================XJQ(test bounded structured builder diagnostics)END===============

    # ============XJQ(test exact-card structured dashboard verification)====================
    def test_scattered_tokens_on_wrong_card_fail_structured_verification(self) -> None:
        self.write_builder(succeed=True, wrong_card=True)

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale", result.stderr.lower())
        self.assertIn("reading_notes", result.stderr)
    # ================XJQ(test exact-card structured dashboard verification)END===============

    # ============XJQ(test concurrent sidecar writers)====================
    def test_concurrent_two_process_writers_preserve_both_unique_blocks(self) -> None:
        self.write_builder(succeed=True, race_rebuild=True)
        first_note = self.root / "first-note.md"
        second_note = self.root / "second-note.md"
        first_note.write_text("First unique note\n", encoding="utf-8")
        second_note.write_text("Second unique note\n", encoding="utf-8")
        helper = self.root / "delayed_writer.py"
        helper.write_text(
            """
import importlib.util
import sys
import time
from pathlib import Path

script = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("sync_reading_note_delayed", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
original_read_json = module.read_json

def delayed_read_json(path, default):
    value = original_read_json(path, default)
    if Path(path).name == "reading-notes.json":
        time.sleep(0.6)
    return value

module.read_json = delayed_read_json
raise SystemExit(module.main(sys.argv[2:]))
""".strip()
            + "\n",
            encoding="utf-8",
        )

        processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(helper),
                    str(SCRIPT),
                    *self.sync_arguments(note_file=note_file),
                ],
                text=True,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for note_file in (first_note, second_note)
        ]
        completed = [process.communicate(timeout=15) + (process.returncode,) for process in processes]

        for stdout, stderr, returncode in completed:
            self.assertEqual(returncode, 0, stderr or stdout)
        blocks = self.sidecar_json()["papers"]["doi:10.1000/abc.1"]["note_blocks"]
        self.assertEqual({block["content"] for block in blocks}, {"First unique note", "Second unique note"})
        dashboard_blocks = inline_dashboard_payload(self.dashboard)["reading_notes"]["7"]["note_blocks"]
        self.assertEqual(
            {block["content"] for block in dashboard_blocks},
            {"First unique note", "Second unique note"},
        )
        self.assertFalse((self.review / "metadata" / "reading-notes.json.lock").exists())
    # ================XJQ(test concurrent sidecar writers)END===============

    # ============XJQ(test OS lock crash recovery)====================
    def test_abrupt_holder_exit_does_not_block_next_sync(self) -> None:
        helper = self.root / "crash_lock_holder.py"
        ready = self.root / "holder-ready"
        helper.write_text(
            """
import importlib.util
import os
import sys
from pathlib import Path

script, dashboard, sidecar, ready = map(Path, sys.argv[1:])
spec = importlib.util.spec_from_file_location("sync_reading_note_crash", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with module.dashboard_lock(dashboard, sidecar, timeout_seconds=1.0):
    ready.write_text("locked", encoding="utf-8")
    os._exit(23)
""".strip()
            + "\n",
            encoding="utf-8",
        )
        sidecar = self.review / "metadata" / "reading-notes.json"
        holder = subprocess.Popen(
            [
                sys.executable,
                "-X",
                "utf8",
                str(helper),
                str(SCRIPT),
                str(self.dashboard),
                str(sidecar),
                str(ready),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        stdout, stderr = holder.communicate(timeout=5)

        self.assertEqual(holder.returncode, 23, stderr or stdout)
        self.assertEqual(ready.read_text(encoding="utf-8"), "locked")
        payload = self.result_json(self.run_sync())
        self.assertTrue(payload["verified"])
    # ================XJQ(test OS lock crash recovery)END===============

    def test_success_rebuilds_verifies_and_preserves_inline_mode(self) -> None:
        payload = self.result_json(self.run_sync())

        self.assertIs(payload["matched"], True)
        self.assertEqual(payload["match_method"], "pdf_path")
        self.assertEqual(payload["matched_title"], self.paper["title"])
        self.assertTrue(payload["rebuilt"])
        self.assertTrue(payload["verified"])
        self.assertEqual(payload["dashboard"], str(self.dashboard.resolve()))
        html = self.dashboard.read_text(encoding="utf-8")
        self.assertIn("window.__SLR_DASHBOARD_DATA__", html)
        self.assertIn(payload["block_id"], html)
        self.assertIn(json.dumps(str(self.pdf), ensure_ascii=False)[1:-1], html)
        self.assertIn("note-pdf-path", html)
        self.assertIn("is-read", html)
        self.assertIn("#ff8b8b", html)

    # ============XJQ(test external dashboard data verification)====================
    def test_external_data_dashboard_rebuilds_and_verifies(self) -> None:
        self.use_external_dashboard()
        self.write_builder(succeed=True, external_src="literature-dashboard-data.js?v=1")

        payload = self.result_json(self.run_sync())

        self.assertTrue(payload["rebuilt"])
        self.assertTrue(payload["verified"])
        html = self.dashboard.read_text(encoding="utf-8")
        self.assertNotIn("window.__SLR_DASHBOARD_DATA__", html)
        self.assertIn('src="literature-dashboard-data.js?v=1"', html)
        self.assertTrue((self.review / "literature-dashboard-data.js").is_file())

    def test_external_data_dashboard_rejects_traversal_script_source(self) -> None:
        self.use_external_dashboard()
        self.write_builder(succeed=True, external_src="assets/../literature-dashboard-data.js")

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("traversal", result.stderr.lower())
        self.assertIn("stale", result.stderr.lower())

    def test_external_data_dashboard_rejects_absolute_script_source(self) -> None:
        self.use_external_dashboard()
        self.write_builder(succeed=True, external_src=str((self.root / "outside-data.js").resolve()))

        result = self.run_sync()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("absolute", result.stderr.lower())
        self.assertIn("stale", result.stderr.lower())
    # ================XJQ(test external dashboard data verification)END===============


if __name__ == "__main__":
    unittest.main()
# ================XJQ(test dashboard reading-note synchronization)END===============
