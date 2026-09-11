<!-- ============XJQ(deterministic dashboard note synchronization workflow)==================== -->
# Dashboard Note Synchronization

Use this workflow only after an explicit request to consolidate the preceding close-reading notes into the current paper's dashboard. Consolidate the full session, including material annotation questions and answers—not merely the final conclusions.

1. Reopen the source PDF and collect the complete delivered reading plus material annotation Q&A. Preserve claim, interpretation, critique, and transfer labels, with exact source locations where available.
2. Resolve exactly one named or current dashboard and verify its source files: `metadata/papers.json`, `dashboard-spec.json`, and the generated HTML. Do not operate on any other dashboard.
3. Match by normalized DOI, then the existing exact resolved PDF path, then normalized title plus first author. Never match by rank alone. Stop before mutation on zero or multiple matches.
4. Write the complete consolidated note as UTF-8 to a temporary file outside the review directory.
5. Before mutation, report the exact dashboard HTML, absolute PDF, `metadata/reading-notes.json` sidecar, planned timestamped backup when the sidecar exists, builder, and generated HTML paths.
6. Run:

```powershell
& '<bundled-python>' -X utf8 '<paper-close-reading>/scripts/sync_reading_note.py' `
  --dashboard '<review>/mri-literature-dashboard.html' `
  --pdf '<absolute-paper.pdf>' `
  --note-file '<temporary-note.md>' `
  --doi '<normalized-doi>' `
  --status read
```

7. Require a zero exit code plus the structured result fields `rebuilt: true` and `verified: true`. A valid sidecar with a failed rebuild or verification means the generated dashboard is stale, not complete.
8. Open or refresh the exact dashboard, open the matched card, and verify the complete note, clickable local PDF path, read state, pink read-card contrast, and persistence after reload.
9. Tell the user whether the visible page updated live; otherwise provide the refreshed dashboard path or link.

Existing note blocks are appended and never discarded. A duplicate SHA256 block ID is a no-op, while `reading` may advance to `read` and `read` must never regress. Do not rerun literature discovery, modify other cards or dashboards, commit, publish, or alter the source PDF. Do not claim completion when only the sidecar changed.
<!-- ================XJQ(deterministic dashboard note synchronization workflow)END=============== -->
