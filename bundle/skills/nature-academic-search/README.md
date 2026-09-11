# `nature-academic-search` 技能

`nature-academic-search` 是面向 Claude Code / Codex 工作流的学术检索技能包，集成 CrossRef、PubMed、arXiv、Scopus 和 ScienceDirect 文献数据源。

## 功能

- **多源并发搜索**：MCP 默认独立查询 CrossRef、PubMed、arXiv；无 MCP 时通过统一入口独立查询 PubMed、CrossRef、OpenAlex、arXiv，并保留来源状态。
- **按 ID 获取详情**：支持 DOI、PMID、arXiv ID 自动识别。
- **格式化引用**：支持 APA、Nature、IEEE、Vancouver 等风格。
- **MeSH 词表查询**：辅助构建精准 PubMed 检索式。
- **文献管理脚本**：支持 `.nbib`、`.ris`、`.bib`、`.enw` 格式互转。
- **Scopus / ScienceDirect**：支持论文、作者、机构、期刊、引用概览、PlumX 指标和 ScienceDirect 元数据检索。

## MCP 运行

插件默认通过 `uv` 启动隔离运行环境：

```bash
uv run --no-project --directory <mcp-server> --with "mcp>=1.0.0,<2.0.0" --with "requests>=2.28.0,<3.0.0" --with "certifi>=2024.0.0,<2027.0.0" --with "toml>=0.10.2,<2.0.0" --with "lxml>=4.9.0,<6.0.0" --with "pybliometrics>=4.4.1,<5.0.0" python academic_search_server.py
```

PubMed email 是可选的礼貌池标识，不配置也会执行检索。若遇到 TLS 证书链不完整，可设置 `ACADEMIC_SEARCH_CA_BUNDLE` 指向可信 PEM；验证不会被关闭。Scopus / ScienceDirect 是可选 provider，复用本机 `pybliometrics` 配置，默认读取 `~/.config/pybliometrics.cfg`；不要把 Elsevier API key 写入插件文件。

`search_papers` 只有在 `sources` 显式包含 `scopus` / `sciencedirect` 时才会调用 Elsevier-backed provider，以避免无意消耗 Elsevier API 配额。

## 无 MCP 四源检索

```bash
python scripts/multi_source_search.py "GRE fat saturation MRI" --limit 20 --output results.json
python scripts/multi_source_search.py "fat saturation MRI" --sources pubmed,arxiv --limit 5 --smoke-test
```

PubMed、CrossRef、OpenAlex、arXiv 是平级来源；每个来源都会独立执行，JSON 中保留 `searched`、`status`、`record_count`、`error`、`ca_bundle`。arXiv API 限流时会透明地尝试官方搜索页，并标注 `retrieval_mode`；不会把 OpenAlex 静默当作 PubMed/arXiv 的替代。

## MCP 工具

| 工具 | 说明 |
|------|------|
| `search_papers` | 默认三源并发搜索；可显式添加 Scopus / ScienceDirect |
| `get_paper_by_id` | 按 DOI、PMID 或 arXiv ID 获取详情 |
| `get_citation` | 生成格式化引用 |
| `lookup_mesh` | 查询 MeSH 词表 |
| `search_scopus` | Scopus 高级检索 |
| `get_scopus_abstract` | Scopus 摘要与详情元数据 |
| `get_scopus_citation_overview` | Scopus 引用概览 |
| `search_scopus_authors` / `get_scopus_author` | 作者检索与详情 |
| `search_scopus_affiliations` / `get_scopus_affiliation` | 机构检索与详情 |
| `search_scopus_serial_titles` / `get_scopus_serial_title` | 期刊与连续出版物检索和详情 |
| `get_scopus_plumx_metrics` | PlumX 指标 |
| `search_sciencedirect` | ScienceDirect 检索 |
| `get_sciencedirect_article_metadata` | ScienceDirect 文章元数据 |
