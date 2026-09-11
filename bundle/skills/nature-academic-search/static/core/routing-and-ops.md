# Source routing and operations

## Source routing

<!-- //============XJQ(本次修改：保留旧的 T1→T2→T3 固定优先级路由表但注释掉；用户指定来源必须平级独立执行)====================//
See [Source Tiers & Reliability](../../references/source-tiers.md) for the complete reliability classification and fallback routing rules. The T1→T2→T3 fallback chain is the standard execution order across all workflows.

Quick guide:

| User need | Primary (T1) | Secondary (T2) | Last Resort (T3) |
|-----------|-------------|-----------------|-------------------|
| Medical / clinical | PubMed | Semantic Scholar | Google Scholar |
| Cross-disciplinary | CrossRef | Semantic Scholar | Scopus |
| Preprints / CS / physics | arXiv | bioRxiv / medRxiv | — |
| Exhaustive review | PubMed + CrossRef + arXiv | Semantic Scholar + bioRxiv/medRxiv | WoS / Scopus |
| Citation count sensitive | Semantic Scholar | CrossRef | — |
| Chinese literature | — | — | CNKI / 万方 (manual) |
//================XJQ(本次修改：保留旧的 T1→T2→T3 固定优先级路由表 END===============// -->

See [Source Tiers & Reliability](../../references/source-tiers.md) for coverage and access notes. Reliability tiers annotate API structure, coverage, rate limits, and peer-review status; they do not define a source priority queue.

For a discovery request, PubMed, CrossRef, OpenAlex, and arXiv are equal-priority peer sources when selected. Execute each selected source independently, keep `searched`, `status`, `record_count`, `error`, and `ca_bundle` per source, then deduplicate and merge. A failed source may be retried or repaired through its own official endpoint/fallback, but it must not be silently replaced by another source.

Quick guide:

| User need | Run independently when selected | Record separately |
|-----------|----------------------------------|-------------------|
| Biomedical / MRI | PubMed + CrossRef + OpenAlex + arXiv | source status, query, record count, error |
| Cross-disciplinary | PubMed + CrossRef + OpenAlex + arXiv | coverage and identifier provenance |
| Preprints / methods | arXiv plus the other requested sources | preprint status and retrieval mode |
| Exhaustive review | all four public sources, plus explicitly requested paid/extended sources | per-source failures and deduplication provenance |

## Environment setup

### API keys (optional but recommended)

| Service | Env Var | Register At | Free Tier |
|---------|---------|-------------|-----------|
| Semantic Scholar | `SEMANTIC_SCHOLAR_API_KEY` | [api.semanticscholar.org](https://api.semanticscholar.org/) | 100 req/s with key (1/s without) |
| NCBI E-utilities | `NCBI_API_KEY` | [ncbi.nlm.nih.gov/account](https://www.ncbi.nlm.nih.gov/account/) | 10 req/s with key (3/s without) |
| Elsevier / Scopus / ScienceDirect | pybliometrics config | [dev.elsevier.com](https://dev.elsevier.com/) | Depends on API entitlement |

Set Semantic Scholar / NCBI keys via `export` or `.env` file. Elsevier keys are read from the local pybliometrics config, normally `~/.config/pybliometrics.cfg`; do not copy API keys into this plugin.

### Proxy (if behind firewall)

```bash
export http_proxy=http://127.0.0.1:7890
export https_proxy=http://127.0.0.1:7890
```

### Pre-flight check

```bash
python scripts/preflight.py
```

Run before batch operations to verify API endpoints are reachable.

### Format converter dependencies

The format converter (`scripts/format-converter.py`) uses Python stdlib only — no extra dependencies. Run `python scripts/format-converter.py --test` to verify the conversion pipeline.

<!-- //============XJQ(本次修改：保留旧的 OpenAlex-only no-MCP 说明但注释掉；它不能证明 PubMed/arXiv 已实际执行)====================//
### No-MCP fallback (standalone search)

When the MCP server is not mounted, use `scripts/academic_search.py` for the
OpenAlex author/query utility and `scripts/format-converter.py` for citation
conversion. The old OpenAlex-only discovery path did not constitute a
four-source search.
//================XJQ(本次修改：保留旧的 OpenAlex-only no-MCP 说明 END===============// -->

### No-MCP equal-source search (standalone)

When the MCP server is not mounted, call `scripts/multi_source_search.py`.
It directly executes PubMed, CrossRef, OpenAlex, and arXiv as peer sources;
the JSON envelope records each source's `searched`, `status`, `record_count`,
`error`, and selected `ca_bundle`. The arXiv adapter uses its Atom API with
verified TLS and, on API rate limiting/short outages, the official
`arxiv.org/search/` HTML route with `retrieval_mode=arxiv-html-search`.

```bash
# run all four sources independently; do not omit a source because another succeeds
python scripts/multi_source_search.py "GRE fat saturation MRI" --limit 20 --output results.json
# verify PubMed and arXiv each returned at least one record
python scripts/multi_source_search.py "fat saturation MRI" --sources pubmed,arxiv --limit 5 --smoke-test
# convert selected identifiers after review
python scripts/format-converter.py --doi 10.1103/physrevlett.120.143001 --format ris
```

Use `--ca-bundle <trusted.pem>` or `ACADEMIC_SEARCH_CA_BUNDLE` when the
runtime's default trust store is incomplete. Certificate verification is never
disabled. The MCP and no-MCP paths both keep PubMed/arXiv failures visible;
OpenAlex is not silently substituted for either source. `academic_search.py`
remains available for its author disambiguation and OpenAlex-only use cases.

### MCP server runtime

Use uv to start the MCP server in an isolated dependency environment:

```bash
uv run --no-project --directory <mcp-server> --with "mcp>=1.0.0,<2.0.0" --with "requests>=2.28.0,<3.0.0" --with "certifi>=2024.0.0,<2027.0.0" --with "toml>=0.10.2,<2.0.0" --with "lxml>=4.9.0,<6.0.0" --with "pybliometrics>=4.4.1,<5.0.0" python academic_search_server.py
```

`search_papers` defaults to the three MCP public sources CrossRef, PubMed, and
arXiv, with no source priority; every requested source is executed and its
failure is returned separately. The no-MCP script additionally includes
OpenAlex. Scopus / ScienceDirect are opt-in providers: include them in
`sources`, or call their dedicated tools. These calls use the local
pybliometrics config at `~/.config/pybliometrics.cfg` and may consume Elsevier
API quota. PubMed email is optional; set `PUBMED_EMAIL` only to identify the
NCBI polite-pool request.

## Error handling

- **MCP tool unavailable**: report the specific source failure, continue with every remaining requested source, and retain the failed source in the result envelope. If the whole MCP server is absent, switch to `scripts/multi_source_search.py` above; use `academic_search.py` only for its OpenAlex author/query utility.
- **No results**: broaden terms, try alternative sources, suggest user refine query.
- **Script failure (2x)**: fall back to manual generation from MCP-fetched metadata.

## Limitations

- Google Scholar and Semantic Scholar are scraped (not API-backed) — results may vary.
- Chinese literature (CNKI / 万方) not indexed by CrossRef or PubMed.
- Citation counts may be delayed (CrossRef updates monthly).
