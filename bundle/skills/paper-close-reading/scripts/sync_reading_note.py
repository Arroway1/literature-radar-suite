# ============XJQ(stable dashboard reading-note synchronization)====================
from __future__ import annotations

import argparse
import copy
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit


class PaperNotFoundError(ValueError):
    pass


class AmbiguousPaperError(ValueError):
    pass


DOI_PATTERN = re.compile(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)
STATUS_ORDER = {"reading": 0, "read": 1}

# ============XJQ(bound lock waits and subprocess diagnostics)====================
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.05
SUBPROCESS_OUTPUT_LIMIT = 4096
# ================XJQ(bound lock waits and subprocess diagnostics)END===============


def normalize_doi(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"^(?:doi\s*:\s*)", "", text)
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    # Original implementation:
    # return text.rstrip(". ,;\t\r\n")
    # ============XJQ(strip only unmatched DOI trailing closers)====================
    text = text.rstrip(". ,;\t\r\n")
    opener_for = {")": "(", "]": "[", "}": "{"}
    while text and text[-1] in opener_for:
        closer = text[-1]
        if text.count(closer) <= text.count(opener_for[closer]):
            break
        text = text[:-1]
    return text
    # ================XJQ(strip only unmatched DOI trailing closers)END===============


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join("".join(char if char.isalnum() else " " for char in text).split())


def _first_author_value(value: Any) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        family = value.get("family") or value.get("last") or value.get("last_name")
        given = value.get("given") or value.get("first") or value.get("first_name")
        value = " ".join(str(part) for part in (given, family) if part)
    return re.split(r"[;；]", str(value or ""), maxsplit=1)[0]


def first_author_token(value: Any) -> str:
    tokens = normalize_text(_first_author_value(value)).split()
    return tokens[-1] if tokens else ""


def _paper_pdf_path(paper: dict[str, Any]) -> str:
    return str(paper.get("local_pdf_path") or paper.get("local_pdf") or paper.get("pdf_path") or "")


def _resolved_path_key(value: Any) -> str:
    if not value:
        return ""
    return os.path.normcase(str(Path(str(value)).expanduser().resolve()))


def _unique_match(candidates: list[dict[str, Any]], method: str) -> dict[str, Any] | None:
    if len(candidates) > 1:
        raise AmbiguousPaperError(f"{method} matched {len(candidates)} dashboard records")
    return candidates[0] if candidates else None


def match_paper(
    papers: list[dict[str, Any]],
    *,
    doi: str = "",
    pdf_path: str = "",
    title: str = "",
    first_author: str = "",
) -> dict[str, Any]:
    norm_doi = normalize_doi(doi)
    if norm_doi:
        match = _unique_match(
            [paper for paper in papers if normalize_doi(paper.get("doi_url") or paper.get("doi")) == norm_doi],
            "DOI",
        )
        if match is not None:
            return match

    if pdf_path:
        wanted_path = _resolved_path_key(pdf_path)
        match = _unique_match(
            [paper for paper in papers if _resolved_path_key(_paper_pdf_path(paper)) == wanted_path],
            "PDF path",
        )
        if match is not None:
            return match

    wanted_title = normalize_text(title)
    wanted_author = first_author_token(first_author)
    if wanted_title and wanted_author:
        match = _unique_match(
            [
                paper
                for paper in papers
                if normalize_text(paper.get("title")) == wanted_title
                and first_author_token(paper.get("authors") or paper.get("first_author")) == wanted_author
            ],
            "title plus first author",
        )
        if match is not None:
            return match

    raise PaperNotFoundError("No dashboard paper matched DOI, PDF path, or title plus first author")


def normalized_note_content(content: str) -> str:
    text = unicodedata.normalize("NFC", content).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.strip().split("\n"))


def note_block_id(content: str) -> str:
    normalized = normalized_note_content(content)
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def append_note_block(row: dict[str, Any], content: str, created_at: str) -> dict[str, Any]:
    normalized = normalized_note_content(content)
    if not normalized:
        raise ValueError("The consolidated note is empty")
    block_id = note_block_id(normalized)
    blocks = row.setdefault("note_blocks", [])
    if not isinstance(blocks, list):
        raise ValueError("note_blocks must be a list")
    if any(isinstance(block, dict) and block.get("id") == block_id for block in blocks):
        return {"changed": False, "block_id": block_id}
    blocks.append({"id": block_id, "created_at": created_at, "content": normalized})
    return {"changed": True, "block_id": block_id}


def read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return copy.deepcopy(default)
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp", newline="\n"
        ) as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            temp_path = Path(stream.name)
        json.loads(temp_path.read_text(encoding="utf-8"))
        os.replace(temp_path, path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


# Original exclusive-sentinel implementation:
# @contextmanager
# def sidecar_lock(sidecar: Path, timeout_seconds: float = LOCK_TIMEOUT_SECONDS):
#     lock_path = sidecar.with_name(f"{sidecar.name}.lock")
#     deadline = time.monotonic() + timeout_seconds
#     descriptor: int | None = None
#     while descriptor is None:
#         try:
#             descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
#         except FileExistsError:
#             remaining = deadline - time.monotonic()
#             if remaining <= 0:
#                 raise TimeoutError(f"Timed out waiting for sidecar lock: {lock_path}")
#             time.sleep(min(LOCK_POLL_SECONDS, remaining))
#     try:
#         os.write(descriptor, f"pid={os.getpid()}\n".encode("ascii"))
#         yield lock_path
#     finally:
#         if descriptor is not None:
#             os.close(descriptor)
#         try:
#             lock_path.unlink()
#         except FileNotFoundError:
#             pass


# ============XJQ(OS backed dashboard transaction lock)====================
def _dashboard_lock_path(dashboard: Path, sidecar: Path) -> Path:
    identity = f"{_resolved_path_key(dashboard)}\n{_resolved_path_key(sidecar)}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / "paper-close-reading-locks" / f"{digest}.lock"


def _try_os_lock(stream) -> bool:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK} or exc.winerror in {33, 36}:
                return False
            raise
        return True

    import fcntl

    try:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _release_os_lock(stream) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def dashboard_lock(
    dashboard: Path,
    sidecar: Path,
    timeout_seconds: float = LOCK_TIMEOUT_SECONDS,
):
    lock_path = _dashboard_lock_path(dashboard.resolve(), sidecar.resolve())
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_seconds
    with lock_path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        acquired = False
        while not acquired:
            acquired = _try_os_lock(stream)
            if acquired:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for dashboard lock: {lock_path}")
            time.sleep(min(LOCK_POLL_SECONDS, remaining))
        try:
            yield lock_path
        finally:
            _release_os_lock(stream)
# ================XJQ(OS backed dashboard transaction lock)END===============


def stable_paper_key(paper: dict[str, Any]) -> str:
    doi = normalize_doi(paper.get("doi_url") or paper.get("doi"))
    if doi:
        return f"doi:{doi}"
    title = normalize_text(paper.get("title"))
    author = first_author_token(paper.get("authors") or paper.get("first_author"))
    if not title or not author:
        raise ValueError("A DOI or title plus first author is required for persistent identity")
    return f"title:{title}|author:{author}"


def _prepare_reading_notes(
    *,
    data: dict[str, Any],
    paper: dict[str, Any],
    pdf_path: Path,
    content: str,
    status: str,
    created_at: str,
) -> dict[str, Any]:
    if status not in STATUS_ORDER:
        raise ValueError("status must be reading or read")
    if data.get("schema_version") != 1 or not isinstance(data.get("papers"), dict):
        raise ValueError("Unsupported reading-notes.json schema")
    key = stable_paper_key(paper)
    row = data["papers"].setdefault(key, {})
    if not isinstance(row, dict):
        raise ValueError(f"Invalid reading-note row for {key}")
    before = json.dumps(row, ensure_ascii=False, sort_keys=True)
    previous_status = row.get("reading_status") if row.get("reading_status") in STATUS_ORDER else "reading"
    final_status = status if STATUS_ORDER[status] >= STATUS_ORDER[previous_status] else previous_status
    row.update(
        {
            "doi": normalize_doi(paper.get("doi_url") or paper.get("doi")),
            "title": str(paper.get("title") or "").strip(),
            "first_author": first_author_token(paper.get("authors") or paper.get("first_author")),
            "local_pdf_path": str(pdf_path.resolve()),
            "reading_status": final_status,
        }
    )
    append_result = append_note_block(row, content, created_at)
    changed = before != json.dumps(row, ensure_ascii=False, sort_keys=True)
    if changed:
        row["updated_at"] = created_at
    return {
        "changed": changed,
        "duplicate": not append_result["changed"],
        "block_id": append_result["block_id"],
        "paper_key": key,
        "status": final_status,
    }


def update_reading_notes(
    *,
    path: Path,
    paper: dict[str, Any],
    pdf_path: Path,
    content: str,
    status: str,
    created_at: str,
) -> dict[str, Any]:
    existed = path.exists()
    data = read_json(path, {"schema_version": 1, "papers": {}})
    result = _prepare_reading_notes(
        data=data,
        paper=paper,
        pdf_path=pdf_path,
        content=content,
        status=status,
        created_at=created_at,
    )
    result["changed"] = bool(result["changed"] or not existed)
    if result["changed"]:
        atomic_write_json(path, data)
    return result


def load_papers(path: Path) -> list[dict[str, Any]]:
    payload = read_json(path, {})
    papers = payload.get("papers")
    if not isinstance(papers, list):
        raise ValueError(f"Missing papers list in {path}")
    return [paper for paper in papers if isinstance(paper, dict)]


def extract_pdf_doi(pdf_path: Path) -> str:
    try:
        from pypdf import PdfReader

        text = "\n".join((page.extract_text() or "") for page in PdfReader(str(pdf_path)).pages[:2])
    except Exception:
        return ""
    match = DOI_PATTERN.search(text)
    return normalize_doi(match.group(0)) if match else ""


def default_builder(script_path: Path) -> Path:
    return script_path.resolve().parents[2] / "zotero-literature-visualizer" / "scripts" / "build_literature_dashboard.py"


def rebuild_dashboard(builder: Path, review_dir: Path, dashboard: Path, papers: Path, spec: Path) -> list[str]:
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(builder),
        "build",
        "--papers",
        str(papers),
        "--spec",
        str(spec),
        "--output-dir",
        str(review_dir),
        "--dashboard-name",
        dashboard.name,
        "--no-snapshot",
    ]
    if "window.__SLR_DASHBOARD_DATA__" in dashboard.read_text(encoding="utf-8", errors="ignore"):
        command.append("--inline")
    # Original implementation:
    # subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    # ============XJQ(retain captured builder diagnostics on failure)====================
    subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    # ================XJQ(retain captured builder diagnostics on failure)END===============
    return command


# Original implementation:
# def verify_dashboard(dashboard: Path, block_id: str, pdf_path: Path) -> None:
#     text = dashboard.read_text(encoding="utf-8")
#     required = [block_id, str(pdf_path.resolve()).replace("\\", "\\\\"), "note-pdf-path", "is-read", "#ff8b8b"]
#     missing = [token for token in required if token not in text]
#     if missing:
#         raise RuntimeError(f"Dashboard verification missing: {missing}")


# ============XJQ(verify exact inline reading note card data)====================
def _inline_dashboard_data(text: str) -> dict[str, Any]:
    assignment = re.search(r"window\.__SLR_DASHBOARD_DATA__\s*=\s*", text)
    if assignment is None:
        raise RuntimeError("Dashboard verification missing inline window.__SLR_DASHBOARD_DATA__ assignment")
    try:
        payload, _ = json.JSONDecoder().raw_decode(text, assignment.end())
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Dashboard inline data is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Dashboard inline data must be a JSON object")
    return payload


# ============XJQ(load dashboard data from safe local script sources)====================
class _DashboardScriptParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "script":
            return
        attributes = {name.casefold(): value for name, value in attrs}
        source = attributes.get("src")
        if source:
            self.sources.append(source)


def _safe_dashboard_script_path(dashboard: Path, source: str) -> Path:
    parsed = urlsplit(source)
    decoded_path = unquote(parsed.path).replace("\\", "/")
    relative = PurePosixPath(decoded_path)
    if parsed.scheme or parsed.netloc or relative.is_absolute() or re.match(r"^[A-Za-z]:", decoded_path):
        raise RuntimeError(f"Dashboard script source must not be absolute: {source}")
    if ".." in relative.parts:
        raise RuntimeError(f"Dashboard script source must not contain traversal: {source}")
    if not relative.parts:
        raise RuntimeError(f"Dashboard script source has no local path: {source}")

    dashboard_root = dashboard.parent.resolve()
    candidate = dashboard_root.joinpath(*relative.parts).resolve()
    try:
        candidate.relative_to(dashboard_root)
    except ValueError as exc:
        raise RuntimeError(f"Dashboard script source escapes dashboard directory: {source}") from exc
    return candidate


def _dashboard_data(dashboard: Path, html: str) -> dict[str, Any]:
    if re.search(r"window\.__SLR_DASHBOARD_DATA__\s*=\s*", html):
        return _inline_dashboard_data(html)

    parser = _DashboardScriptParser()
    parser.feed(html)
    payloads: list[tuple[Path, dict[str, Any]]] = []
    for source in parser.sources:
        script_path = _safe_dashboard_script_path(dashboard, source)
        if not script_path.is_file():
            continue
        script_text = script_path.read_text(encoding="utf-8")
        if re.search(r"window\.__SLR_DASHBOARD_DATA__\s*=\s*", script_text):
            payloads.append((script_path, _inline_dashboard_data(script_text)))
    if len(payloads) != 1:
        raise RuntimeError(
            f"Dashboard verification expected one local dashboard data script; found {len(payloads)}"
        )
    return payloads[0][1]
# ================XJQ(load dashboard data from safe local script sources)END===============


def verify_dashboard(
    dashboard: Path,
    *,
    paper_key: str,
    rank: Any,
    block_id: str,
    content: str,
    pdf_path: Path,
    status: str,
) -> None:
    text = dashboard.read_text(encoding="utf-8")
    missing_hooks = [token for token in ("note-pdf-path", "is-read", "#ff8b8b") if token not in text]
    if missing_hooks:
        raise RuntimeError(f"Dashboard verification missing UI hooks/styles: {missing_hooks}")

    # Original implementation:
    # payload = _inline_dashboard_data(text)
    # ============XJQ(verify inline or external dashboard data)====================
    payload = _dashboard_data(dashboard, text)
    # ================XJQ(verify inline or external dashboard data)END===============
    papers = payload.get("papers")
    reading_notes = payload.get("reading_notes")
    if not isinstance(papers, list) or not isinstance(reading_notes, dict):
        raise RuntimeError("Dashboard inline data must contain papers and reading_notes")

    rank_key = str(rank)
    matching_cards = [
        card
        for card in papers
        if isinstance(card, dict)
        and str(card.get("rank")) == rank_key
        and stable_paper_key(card) == paper_key
    ]
    if len(matching_cards) != 1:
        raise RuntimeError(
            f"Dashboard verification expected one matching card for rank {rank_key} and {paper_key}; "
            f"found {len(matching_cards)}"
        )

    resolved = reading_notes.get(rank_key)
    if not isinstance(resolved, dict):
        raise RuntimeError(f"Dashboard reading_notes missing matched rank {rank_key}")
    if resolved.get("paper_key") != paper_key:
        raise RuntimeError("Dashboard reading_notes paper_key does not match the selected card")
    if resolved.get("s") != status:
        raise RuntimeError("Dashboard reading_notes status does not match the final status")

    expected_pdf = pdf_path.resolve()
    resolved_pdf_value = resolved.get("local_pdf_path")
    if not resolved_pdf_value or not Path(str(resolved_pdf_value)).expanduser().is_absolute():
        raise RuntimeError("Dashboard reading_notes local_pdf_path is not absolute")
    if _resolved_path_key(resolved_pdf_value) != _resolved_path_key(expected_pdf):
        raise RuntimeError("Dashboard reading_notes local_pdf_path does not match the resolved PDF")
    if _resolved_path_key(_paper_pdf_path(matching_cards[0])) != _resolved_path_key(expected_pdf):
        raise RuntimeError("Dashboard card local_pdf_path does not match its reading_notes entry")

    blocks = resolved.get("note_blocks")
    if not isinstance(blocks, list):
        raise RuntimeError("Dashboard reading_notes note_blocks must be a list")
    matching_blocks = [block for block in blocks if isinstance(block, dict) and block.get("id") == block_id]
    if len(matching_blocks) != 1:
        raise RuntimeError(f"Dashboard reading_notes expected one block {block_id}; found {len(matching_blocks)}")
    if normalized_note_content(str(matching_blocks[0].get("content") or "")) != normalized_note_content(content):
        raise RuntimeError("Dashboard reading_notes block content does not match the full normalized note")
# ================XJQ(verify exact inline reading note card data)END===============


# ============XJQ(bound subprocess output in stale dashboard errors)====================
def _bounded_output(value: Any, limit: int = SUBPROCESS_OUTPUT_LIMIT) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    marker = "\n...[truncated]...\n"
    remaining = limit - len(marker)
    head = remaining // 2
    return text[:head] + marker + text[-(remaining - head) :]
# ================XJQ(bound subprocess output in stale dashboard errors)END===============


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persist a close-reading note into a literature dashboard")
    parser.add_argument("--dashboard", required=True)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--note-file", required=True)
    parser.add_argument("--status", choices=("reading", "read"), default="read")
    parser.add_argument("--doi", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--first-author", default="")
    parser.add_argument("--builder", default="")
    return parser


def _require_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Missing {label}: {path}")


def _match_method(paper: dict[str, Any], *, doi: str, pdf_path: Path, title: str, first_author: str) -> str:
    if doi and normalize_doi(paper.get("doi_url") or paper.get("doi")) == normalize_doi(doi):
        return "doi"
    if _resolved_path_key(_paper_pdf_path(paper)) == _resolved_path_key(pdf_path):
        return "pdf_path"
    if normalize_text(paper.get("title")) == normalize_text(title) and first_author_token(
        paper.get("authors") or paper.get("first_author")
    ) == first_author_token(first_author):
        return "title_first_author"
    raise RuntimeError("Matched paper has no stable match method")


def _backup_path(sidecar: Path, created_at: datetime) -> Path:
    stamp = created_at.strftime("%Y%m%dT%H%M%S%f%z")
    return sidecar.with_name(f"{sidecar.name}.{stamp}.bak")


def run(args: argparse.Namespace) -> dict[str, Any]:
    dashboard = Path(args.dashboard).expanduser().resolve()
    pdf_path = Path(args.pdf).expanduser().resolve()
    note_file = Path(args.note_file).expanduser().resolve()
    review_dir = dashboard.parent
    papers_path = review_dir / "metadata" / "papers.json"
    spec_path = review_dir / "dashboard-spec.json"
    sidecar = review_dir / "metadata" / "reading-notes.json"
    builder = Path(args.builder).expanduser().resolve() if args.builder else default_builder(Path(__file__))

    for path, label in (
        (dashboard, "dashboard HTML"),
        (pdf_path, "PDF"),
        (note_file, "UTF-8 note file"),
        (papers_path, "metadata/papers.json"),
        (spec_path, "dashboard-spec.json"),
        (builder, "dashboard builder"),
    ):
        _require_file(path, label)

    dashboard_text = dashboard.read_text(encoding="utf-8")
    if not dashboard_text.strip():
        raise ValueError(f"Dashboard HTML is empty: {dashboard}")
    read_json(spec_path, {})
    content = note_file.read_text(encoding="utf-8")
    if not normalized_note_content(content):
        raise ValueError("The consolidated note is empty")
    papers = load_papers(papers_path)
    resolved_doi = normalize_doi(args.doi) or extract_pdf_doi(pdf_path)
    paper = match_paper(
        papers,
        doi=resolved_doi,
        pdf_path=str(pdf_path),
        title=args.title,
        first_author=args.first_author,
    )
    matched_method = _match_method(
        paper,
        doi=resolved_doi,
        pdf_path=pdf_path,
        title=args.title,
        first_author=args.first_author,
    )

    now = datetime.now().astimezone()
    created_at = now.isoformat(timespec="seconds")
    # Original unlocked implementation:
    # existed = sidecar.exists()
    # data = read_json(sidecar, {"schema_version": 1, "papers": {}})
    # update = _prepare_reading_notes(
    #     data=data,
    #     paper=paper,
    #     pdf_path=pdf_path,
    #     content=content,
    #     status=args.status,
    #     created_at=created_at,
    # )
    # update["changed"] = bool(update["changed"] or not existed)
    # backup: Path | None = None
    # if update["changed"]:
    #     if existed:
    #         backup = _backup_path(sidecar, now)
    #         shutil.copy2(sidecar, backup)
    #     atomic_write_json(sidecar, data)
    # Original transaction scope:
    # with sidecar_lock(sidecar):
    #     sidecar read/update/backup/write
    # dashboard rebuild and verification then ran after the lock was released.
    # ============XJQ(serialize full dashboard update transaction)====================
    backup: Path | None = None
    with dashboard_lock(dashboard, sidecar):
        existed = sidecar.exists()
        data = read_json(sidecar, {"schema_version": 1, "papers": {}})
        update = _prepare_reading_notes(
            data=data,
            paper=paper,
            pdf_path=pdf_path,
            content=content,
            status=args.status,
            created_at=created_at,
        )
        update["changed"] = bool(update["changed"] or not existed)
        if update["changed"]:
            if existed:
                backup = _backup_path(sidecar, now)
                shutil.copy2(sidecar, backup)
            atomic_write_json(sidecar, data)

        base_result = {
            # Original implementation:
            # "matched": {"method": matched_method, "title": str(paper.get("title") or "")},
            # ============XJQ(normalize successful match fields)====================
            "matched": True,
            "match_method": matched_method,
            "matched_title": str(paper.get("title") or ""),
            # ================XJQ(normalize successful match fields)END===============
            "paper_key": update["paper_key"],
            "changed": update["changed"],
            "duplicate": update["duplicate"],
            "status": update["status"],
            "rebuilt": False,
            "verified": False,
            "dashboard": str(dashboard),
            "sidecar": str(sidecar),
            "backup": str(backup) if backup else None,
            "block_id": update["block_id"],
        }
        try:
            rebuild_dashboard(builder, review_dir, dashboard, papers_path, spec_path)
            base_result["rebuilt"] = True
            # Original implementation:
            # verify_dashboard(dashboard, update["block_id"], pdf_path)
            # ============XJQ(verify matched card structured inline data)====================
            verify_dashboard(
                dashboard,
                paper_key=update["paper_key"],
                rank=paper.get("rank"),
                block_id=update["block_id"],
                content=content,
                pdf_path=pdf_path,
                status=update["status"],
            )
            # ================XJQ(verify matched card structured inline data)END===============
            base_result["verified"] = True
        # ============XJQ(report structured builder process failures)====================
        except subprocess.CalledProcessError as exc:
            base_result["builder_error"] = {
                "returncode": exc.returncode,
                "stdout": _bounded_output(exc.stdout),
                "stderr": _bounded_output(exc.stderr),
            }
            base_result["error"] = f"{type(exc).__name__}: dashboard builder exited with {exc.returncode}"
            base_result["generated_dashboard_stale"] = True
            raise RuntimeError(json.dumps(base_result, ensure_ascii=False)) from exc
        # ================XJQ(report structured builder process failures)END===============
        except Exception as exc:
            base_result["error"] = f"{type(exc).__name__}: {exc}"
            base_result["generated_dashboard_stale"] = True
            raise RuntimeError(json.dumps(base_result, ensure_ascii=False)) from exc
        return base_result
    # ================XJQ(serialize full dashboard update transaction)END===============


def main(argv: list[str] | None = None) -> int:
    try:
        result = run(build_parser().parse_args(argv))
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# ================XJQ(stable dashboard reading-note synchronization)END===============
