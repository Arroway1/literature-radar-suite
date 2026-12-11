# Visualizer mode / 可视化模式

## Routing

- Keyword/date/source request: use `nature-academic-search` multi-source
  discovery, then `zotero-literature-visualizer` for normalization, semantic
  details, review files, and dashboard rendering.
<!-- //============XJQ(明确下载与全文核读的依赖条件：原文供审计)====================//
- Local Zotero request: use the Zotero-import route from
  `zotero-literature-visualizer`; include only local-PDF-backed items by
  default, and never edit `zotero.sqlite` directly.
//================XJQ(明确下载与全文核读的依赖条件：原文供审计)END===============// -->

<!-- //============XJQ(明确下载与全文核读的依赖条件)====================// -->
- Local Zotero request: use the Visualizer Zotero-import path. Require local PDF availability only for an explicitly scoped full-text cohort. For other dashboards retain the selected records and disclose pending PDF links.
<!-- //================XJQ(明确下载与全文核读的依赖条件)END===============// -->
- A source MCP failure is not a reason to stop the whole run. Record the
  provider, status/error, fallback source, and reused snapshot if any.

<!-- //============XJQ(本次修改：补充 Visualizer 模式的依赖预检与 ScienceDirect 可选降级)====================// -->

## Dependency check and full-text route

Run the hub dependency preflight before discovery. `nature-academic-search` and
`zotero-literature-visualizer` are required for this mode. `paper-vault` is
optional and is not needed to build the dashboard. The
`sciencedirect-live-session-fetcher` is also optional and is **not installed in
the current environment**; do not invoke it as if it were available.

If a user explicitly requests ScienceDirect/Elsevier full text and authorizes a
visible browser session, ask whether the missing helper may be installed. If
the user declines or installation is unavailable, use the bundled
`zotero-literature-visualizer/scripts/browser_pdf_downloader.py` workflow. The
fallback is limited to visible, user-authorized browser actions; never use
hidden sessions, stored cookies, unattended login, or paywall bypass.

<!-- //================XJQ(本次修改：补充 Visualizer 模式的依赖预检与 ScienceDirect 可选降级 END===============// -->

## MRI source registry

For MRI/magnetic-resonance scope, the requested Crossref journal routes are:

| Normalized journal | ISSN / publisher |
|---|---|
| Magnetic Resonance in Medicine (MRM) | 1522-2594 / Wiley |
| NeuroImage | 1053-8119 or linking 1095-9572 / Elsevier |
| IEEE Transactions on Medical Imaging (TMI) | 0278-0062 / IEEE |
| Medical Image Analysis (MIA) | 1361-8415 / Elsevier |
| Radiology | 0033-8419 or 1527-1315 / RSNA |
| Medical Physics | 0094-2405 or 2473-4209 / Wiley |
| npj Digital Medicine | 2398-6352 / Nature Portfolio |

Normalize the user phrase “magnetic medicine” to MRM; do not invent a separate
journal. These are discovery routes, not Impact Factor evidence. Keep official
journal links and source IDs in the metadata.

## Cap and Chinese evidence gate

Apply the cap only after date/MRI-context filtering and deduplication:

~~~powershell
& '<python>' '<zotero-literature-visualizer>/scripts/cap_journal_papers.py' `
  --input '<run>/metadata/all-candidates.json' `
  --output '<run>/metadata/papers.json' `
  --summary '<run>/metadata/journal-cap-summary.json' `
  --max-per-journal 10
~~~

The helper retains the existing rank order, writes per-journal before/after
counts, and renumbers the final set. If a dashboard already exists, remap
`details` and `paper_assignments` by DOI; without DOI use normalized title plus
first author. Never attach a translated note to a different paper because its
rank changed.

Translate after semantic details are present:

~~~powershell
& '<python>' '<zotero-literature-visualizer>/scripts/translate_dashboard_zh.py' `
  --papers '<run>/metadata/papers.json' `
  --spec '<run>/dashboard-spec.json' `
  --cache '<run>/metadata/zh-translation-cache.json'
~~~

Assert for every retained paper and each of `topic`, `method`, `data`,
`findings`, `limits`, and `relevance`:

- `zh` contains CJK text and is not the English title/abstract verbatim.
- `en` preserves the original evidence.
- No-abstract records explicitly say title-only and that methods/results were
  not inferred.

## Dashboard outputs

Render with the installed dashboard builder:

~~~powershell
& '<python>' '<zotero-literature-visualizer>/scripts/build_literature_dashboard.py' build `
  --papers '<run>/metadata/papers.json' `
  --spec '<run>/dashboard-spec.json' `
  --output-dir '<run>' `
  --dashboard-name mri-literature-dashboard
~~~

Expected files include `review-cn.md`, `review-bilingual.md`,
`relationship-map.md`, `metadata/papers.json`, `dashboard-spec.json`,
`mri-literature-dashboard.html`, and the data/details JavaScript files. Verify
that paper count, rank continuity, journal cap, CJK ZH fields, DOI links, and
local PDF paths match the retained metadata.

<!-- //============XJQ(检查看板必交证据和依赖文件)====================// -->

### Mandatory citation and journal evidence

- Deliver an in-collection citation network and paper-level citation counts for every dashboard. Record provider, snapshot date, matched/total DOI records, reference coverage and verified edge count. If OpenAlex fails, query an independent documented source such as Crossref by DOI. Verify directed edges from reference evidence. Preserve unknown counts as unknown and report partial coverage in the dashboard.
- Check official JIF and CAS partition for every included journal. Publish a journal evidence table with the value, citation year or CAS edition, category for CAS, source, date and verification status. If evidence remains inaccessible, show the exact gap and reason. Do not substitute CiteScore, JCR quartile or an unofficial proxy. Apply a metric inclusion threshold only if it is part of the run's scope.
- Before delivery, open the final dashboard. Verify both evidence sections are visible, citation and JIF sorts use the verified data, and displayed counts agree with the evidence files. Declare unresolved mandatory evidence explicitly in the dashboard and handoff. A source failure does not make a mandatory item optional.
- Match available local PDFs by DOI or title. PDF and Zotero links may remain pending while files or identifiers are unavailable. Report linked and pending counts. A PDF link does not upgrade an abstract-only card until substantive full-text inspection.

<!-- //================XJQ(检查看板必交证据和依赖文件)END===============// -->

<!-- //============XJQ(新增文献检索确认、共享账本与图谱证据同步)====================// -->

## Incremental library search and add

1. **Detect a local miss.** On an explicit search submission (Enter or a search
   button), match title/DOI against the whole library, including prior additions.
   If filters hide an existing match, offer to clear the affected filters.
   If there is no local match, show “检索并加入” and “取消”. Cancel closes the
   prompt without a network request or a library write.
2. **Resolve identity.** After acceptance, use the configured search sources
   through the academic-search workflow and record each source status. Show
   title, authors, date, and DOI. A confirmed unique match may proceed under
   the original acceptance. For ambiguity, ask the user to choose a candidate.
   For no result or an outage, show the source status and leave the library
   intact. Deduplicate on write by normalized DOI or the hub's title-and-author
   rule, including concurrent requests.
   <!-- //============XJQ(防止唯一命中时检索忙碌状态阻止自动入库)====================// -->
   For a unique exact DOI match, release the search handler's busy flag
   immediately before calling the add handler, with no asynchronous gap.
   The add handler acquires its own busy state and keeps controls disabled
   while enrichment and saving run. Show enrichment progress and handle
   failure by showing the error and restoring the available actions.
   Apply the same handoff to unique exact title matches.
   <!-- //================XJQ(防止唯一命中时检索忙碌状态阻止自动入库)END===============// -->
3. **Classify and verify before marking an addition complete.** Reuse the
   dashboard taxonomy for a primary theme and method, citing the article
   abstract or publisher evidence. If evidence is insufficient, show what is
   missing. Check journal JIF via the publisher, Clarivate JCR, or an official
   affiliated society page that reports the value and indicator year. Record
   the value, year, source URL, verification date, and status. Apply the CAS
   evidence requirement above and record unresolved gaps. Label field-level
   gaps explicitly when saving a partial record.
4. **Update the citation network.** Match references by DOI against the full
   current library. Check both the new paper's references and existing works
   that cite it wherever indexed data are available. On OpenAlex failure
   (including HTTP 429), use Crossref's DOI record or the publisher's reference
   list. Record each verified in-collection edge as citing paper → cited paper,
   with a source URL, date and reference number when available. Deduplicate
   edges and refresh node totals, in-set counts, and citation details while
   retaining the provenance of earlier snapshots. Report DOI match/reference
   coverage and source failures. A global cited-by count is a separate metric
   with its own provider and date. Missing counts stay unknown. When there is
   no verified in-collection edge, still show the added paper as a node.
5. **Persist and refresh.** For a directory-backed library, serve the dashboard
   with a loopback-only local service and write to a shared ledger in the
   approved dashboard directory, using an atomic update. Merge ledger records
   with the original collection on every load. Retain the base selection and
   track explicit additions separately when the initial selection had a cap.
   Reload after successful save, drop stale filters that would hide the new
   record, and expose IF, classification, citation evidence, and unresolved
   fields in the card, dashboard counts, and corresponding evidence tables.
   Provide a local launcher and URL. If the URL stops responding, check that
   the files exist and whether the dashboard service is listening, then verify
   the served URL after recovery.
6. **Delivery check.** On the actual local page, verify the initial collection
   still appears, Enter/search opens the prompt on a miss, cancel makes no
   change, accepting a match persists it across refresh and a second browser
   session, repeat adds return the existing record, and the card, evidence
   table, and graph agree. Exercise a source failure and confirm that partial
   results and evidence gaps are visible. Treat browser-only storage as
   unsuitable when the user selected a shared directory-backed library.
   <!-- //============XJQ(用 DOI 实际检索并加入验证精确命中分支)====================// -->
   Include a DOI-only regression check using a paper outside the current
   library. Click “检索并加入” and confirm that a unique match advances from
   searching to enrichment and save without a second candidate click.
   Verify one saved record, its IF source and year, theme and method, and the
   expected cited-paper edge and provenance in the rendered graph and details.
   <!-- //================XJQ(用 DOI 实际检索并加入验证精确命中分支)END===============// -->

<!-- //================XJQ(新增文献检索确认、共享账本与图谱证据同步)END===============// -->
