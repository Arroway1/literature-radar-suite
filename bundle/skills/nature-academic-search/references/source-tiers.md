# Source Tiers & Reliability

Every academic data source is classified by reliability tier to document API
structure, coverage, rate limits, and peer-review status. A tier is a
reliability annotation, not a source-priority queue.

## Tier Definitions

| Tier | Label | API Quality | Fallback Behavior |
|------|-------|-------------|-------------------|
<!-- //============XJQ(本次修改：保留旧的按层级升级执行说明但注释掉；层级只描述可靠性，不决定检索顺序)====================//
| **T1** | API-backed, structured | Official REST/XML API, stable schema | Use first. If fails → next T1 source. |
| **T2** | API-backed, limited | Official API but narrow coverage or low rate limits | Use when T1 exhausted or insufficient. |
| **T3** | Scraped, unstable | Web scraping, no contract on response format | Last resort. Always warn user: "results may be incomplete or stale". |
//================XJQ(本次修改：保留旧的按层级升级执行说明 END===============// -->

| **T1** | API-backed, structured | Official REST/XML API, stable schema | Run independently when requested; record status and provenance. |
| **T2** | API-backed, limited | Official API but narrow coverage or low rate limits | Run independently when requested; annotate coverage/rate limits. |
| **T3** | Scraped, unstable | Web scraping, no contract on response format | Run only when explicitly requested and warn that results may be incomplete or stale. |

## Source Classification

### T1 — API-backed, Structured

| Source | API | Rate Limit | Notes |
|--------|-----|------------|-------|
| PubMed | E-utilities (XML/JSON) | 3 req/s (10 with API key) | Biomedical + life sciences, MeSH indexing |
| CrossRef | REST API (JSON) | 50 req/s (no key needed) | Cross-disciplinary, citation counts |
| arXiv | OAI-PMH Atom XML | 1 req/3s | Preprints: physics, math, CS, biology |

### T2 — API-backed, Limited

| Source | API | Rate Limit | Notes |
|--------|-----|------------|-------|
| Semantic Scholar | REST API (JSON) | 1 req/s (100 with API key) | Citation graph, field-of-study filters |
| bioRxiv | API | Limited metadata | Biology preprints only |
| medRxiv | API | Limited metadata | Medical preprints only |

### T3 — Scraped, Unstable

| Source | Method | Risk |
|--------|--------|------|
| Google Scholar | HTML scrape | CAPTCHA blocks, IP bans |
| Web of Science | Institution proxy required | Access varies |
| Scopus | Institution proxy required | Access varies |
| CNKI / 万方 | No programmatic access | Chinese only, manual download |

## Fallback Routing Rules

For every literature search or citation verification:

<!-- //============XJQ(本次修改：保留旧的层级升级步骤但注释掉；所有用户指定来源改为平级检索)====================//
```
1. SELECT T1 sources matching the query domain
2. SEARCH all selected T1 sources in parallel
3. If (result found AND relevance > threshold) → ACCEPT
4. If T1 exhausted or insufficient → ESCALATE to T2
5. If T1+T2 exhausted → ESCALATE to T3 + WARN USER
6. If all exhausted → return partial results + suggest query refinement
```
//================XJQ(本次修改：保留旧的层级升级步骤但注释掉；所有用户指定来源改为平级检索 END===============// -->

```
1. EXPAND the user's selected source set without assigning priority
2. SEARCH every selected source independently
3. RECORD searched/status/record_count/error and retrieval mode per source
4. DEDUPLICATE and merge records only after source calls complete
5. If a source fails, repair/retry that source or use its own official route
6. Return partial results with the failed source visible; suggest refinement only when all selected sources are empty
```

### Domain coverage map

<!-- //============XJQ(本次修改：保留旧的 Domain → Tier 优先级表但注释掉，避免被解释为先后顺序)====================//
| Domain | T1 | T2 | T3 (if needed) |
|--------|-----|-----|-----------------|
| Medical / clinical | PubMed | Semantic Scholar | Google Scholar |
| Cross-disciplinary | CrossRef | Semantic Scholar | Scopus |
| Preprints / CS / physics | arXiv | bioRxiv / medRxiv | Google Scholar |
| Exhaustive review | PubMed + CrossRef + arXiv | Semantic Scholar + bioRxiv/medRxiv | WoS / Scopus |
| Citation verification | CrossRef (DOI) → PubMed (PMID) | Semantic Scholar | Google Scholar |
| Chinese literature | — | — | CNKI / 万方 (manual) |
//================XJQ(本次修改：保留旧的 Domain → Tier 优先级表 END===============// -->

| Domain | Equal-priority source set when requested | Coverage note |
|--------|------------------------------------------|---------------|
| Medical / MRI | PubMed + CrossRef + OpenAlex + arXiv | PubMed adds MeSH/biomedical coverage; arXiv adds preprints. |
| Cross-disciplinary | PubMed + CrossRef + OpenAlex + arXiv | Keep DOI and source provenance for merging. |
| Preprints / methods | arXiv plus every other requested source | Mark preprint/peer-review status explicitly. |
| Exhaustive review | All four public sources plus explicitly requested extended sources | Report every source outcome, including zero and failed results. |
| Chinese literature | Selected public sources plus manual CNKI / 万方 if requested | Public indexes do not guarantee Chinese-journal coverage. |
