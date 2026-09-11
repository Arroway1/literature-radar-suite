# Workflow 1: Multi-Source Literature Search

**Purpose:** Search multiple academic databases in parallel, deduplicate, merge, and rank results.

**Prerequisites:** MCP tools or the no-MCP `scripts/multi_source_search.py` entry point. The public-source set is PubMed, CrossRef, OpenAlex, and arXiv when the user requests broad discovery.

**Uses:** [Dedup Engine](../dedup-engine.md) — deduplication and merge preference logic.

## Procedure

1. **Analyze topic** — identify domain, consult [source routing](../search-strategy.md#source-selection).
<!-- //============XJQ(本次修改：保留旧的按 tier 先后升级步骤但注释掉；多源检索改为来源平级执行)====================//
2. **Select sources by tier** — follow [Source Tiers](../source-tiers.md). Always try T1 first; escalate to T2 only if T1 insufficient; use T3 as last resort with explicit user warning.
3. **Search in parallel** — call all relevant MCP search tools simultaneously:
//================XJQ(本次修改：保留旧的按 tier 先后升级步骤 END===============// -->
2. **Select the source set** — use [Source Tiers](../source-tiers.md) only for coverage, API, rate-limit, and peer-review annotations. Do not create a priority queue.
3. **Search every selected source independently** — call all relevant MCP tools simultaneously, or use the no-MCP entry point:
   - Biomedical → `pubmed_search_articles`
   - Cross-disciplinary → `search_crossref`
   - Preprints → `search_arxiv` / `search_biorxiv` / `search_medrxiv`
   - Broad public discovery → PubMed + CrossRef + OpenAlex + arXiv via `scripts/multi_source_search.py`
   - Exhaustive → add explicitly requested `search_semantic_scholar` / `search_webofscience` / `search_scopus`
4. **Record source status** — keep `searched`, `status`, `record_count`, `error`, and retrieval mode for every selected source, including zero-result and failed sources.
5. **Deduplicate** — apply [Dedup Engine](../dedup-engine.md) to merged result list.
6. **Merge and rank** — sort by relevance, date, or citation count per user preference. See [Result Ranking](../search-strategy.md#result-ranking).
7. **Present results** — unified table with source labels, metadata, abstract snippets, and per-source access limitations.

## Output Format

```
**Title**: [Paper Title]
**Authors**: [Author list]
**Journal**: [Journal name]
**Year**: [Year]  |  **DOI**: [DOI]  |  **PMID**: [PMID]
**Citations**: [count if available]
**Abstract**: [First 200 characters...]
```

## Error Modes

- **MCP tool unavailable:** report specific failure, continue with remaining tools.
- **No results:** broaden terms per [Query Construction](../search-strategy.md#query-construction), try alternative sources, suggest user refine query.
- **All sources empty:** suggest MeSH strategy (Workflow 3) or manual query refinement.
