# -*- coding: utf-8 -*-
# //============XJQ(本次修改：新增无 MCP 的 PubMed、Crossref、OpenAlex、arXiv 四源独立检索入口及来源级状态记录)====================//
"""Dependency-free, equal-priority search across four public literature APIs.

Every requested source is called independently.  A transport or parser failure
is kept in the returned ``sources`` envelope instead of silently replacing that
source with another index.  This makes the command useful both as a direct
search fallback and as a diagnostic for source availability.
"""

from __future__ import annotations

import argparse
import datetime as _datetime
import html
import json
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from html.parser import HTMLParser
from typing import Any

from source_transport import SourceRequestError, ca_bundle_label, fetch_bytes


DEFAULT_SOURCES = ("pubmed", "crossref", "openalex", "arxiv")
PUBMED_ESEARCH_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_EFETCH_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CROSSREF_API = "https://api.crossref.org/works"
OPENALEX_API = "https://api.openalex.org/works"
ARXIV_API_URLS = (
    "https://export.arxiv.org/api/query",
    "https://arxiv.org/api/query",
)
ARXIV_SEARCH_URL = "https://arxiv.org/search/"
DEFAULT_MAILTO = "nature-skills@users.noreply.github.com"
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _limit(value: int) -> int:
    return max(1, min(int(value), 100))


def _request_json(
    url: str,
    *,
    source: str,
    ca_bundle: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    payload = fetch_bytes(
        url,
        source=source,
        headers={"Accept": "application/json"},
        timeout=timeout,
        ca_bundle=ca_bundle,
    )
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise SourceRequestError(source, "service returned invalid JSON", url=url) from exc
    if not isinstance(data, dict):
        raise SourceRequestError(source, "service returned an unexpected JSON object", url=url)
    return data


def _url(base: str, params: Mapping[str, Any]) -> str:
    encoded = [(key, value) for key, value in params.items() if value not in (None, "")]
    return f"{base}?{urllib.parse.urlencode(encoded, doseq=True)}"


def _year_filter(year_from: int | None, year_to: int | None, field: str) -> str:
    if year_from is None and year_to is None:
        return ""
    lower = f"{int(year_from)}/01/01" if year_from is not None else "1900/01/01"
    upper = f"{int(year_to)}/12/31" if year_to is not None else "3000/12/31"
    return f'("{lower}"[{field}] : "{upper}"[{field}])'


def _append_pubmed_date_filter(query: str, year_from: int | None, year_to: int | None) -> str:
    date_filter = _year_filter(year_from, year_to, "Date - Publication")
    return f"({query}) AND {date_filter}" if date_filter else query


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return _SPACE_RE.sub(" ", " ".join(element.itertext())).strip()


def _first_text(element: ET.Element, paths: Iterable[str]) -> str:
    for path in paths:
        value = _element_text(element.find(path))
        if value:
            return value
    return ""


def _int_year(value: str) -> int | None:
    match = re.search(r"\b(19|20)\d{2}\b", value or "")
    return int(match.group(0)) if match else None


def _strip_markup(value: str) -> str:
    return _SPACE_RE.sub(" ", _TAG_RE.sub(" ", html.unescape(value or ""))).strip()


def _pubmed_row(article: ET.Element) -> dict[str, Any]:
    citation = article.find("MedlineCitation")
    citation = citation if citation is not None else article
    pmid = _element_text(citation.find("PMID"))
    article_node = citation.find("Article")
    article_node = article_node if article_node is not None else citation
    title = _element_text(article_node.find("ArticleTitle"))
    abstract_parts = []
    abstract_node = article_node.find("Abstract")
    if abstract_node is not None:
        for item in abstract_node.findall("AbstractText"):
            label = item.attrib.get("Label", "").strip()
            text = _element_text(item)
            abstract_parts.append(f"{label}: {text}" if label else text)

    authors: list[str] = []
    author_list = article_node.find("AuthorList")
    if author_list is not None:
        for author in author_list.findall("Author"):
            collective = _element_text(author.find("CollectiveName"))
            if collective:
                authors.append(collective)
                continue
            fore = _element_text(author.find("ForeName"))
            last = _element_text(author.find("LastName"))
            initials = _element_text(author.find("Initials"))
            name = " ".join(part for part in (fore, last) if part).strip()
            authors.append(name or initials)
    journal = _first_text(article_node, ("Journal/Title",))
    publication_date = _first_text(article_node, ("ArticleDate", "Journal/JournalIssue/PubDate"))
    year = _int_year(publication_date)
    doi = ""
    pubmed_data = article.find("PubmedData")
    if pubmed_data is not None:
        for article_id in pubmed_data.findall("ArticleIdList/ArticleId"):
            if article_id.attrib.get("IdType", "").lower() == "doi":
                doi = _element_text(article_id)
                break
    if not doi:
        for location in article_node.findall("ELocationID"):
            if location.attrib.get("EIdType", "").lower() == "doi":
                doi = _element_text(location)
                break
    return {
        "source": "pubmed",
        "source_id": pmid,
        "pmid": pmid,
        "doi": doi,
        "title": title,
        "authors": [name for name in authors if name][:20],
        "journal": journal,
        "year": year,
        "publication_date": publication_date,
        "abstract": " ".join(part for part in abstract_parts if part),
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
    }


def search_pubmed(
    query: str,
    *,
    limit: int = 10,
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> list[dict[str, Any]]:
    """Search PubMed without requiring an email or API key configuration."""

    params: dict[str, Any] = {
        "db": "pubmed",
        "term": _append_pubmed_date_filter(query.strip(), year_from, year_to),
        "retmode": "json",
        "retmax": _limit(limit),
        "sort": "relevance",
    }
    if mailto:
        params["email"] = mailto
    api_key = __import__("os").environ.get("PUBMED_API_KEY", "")
    if api_key:
        params["api_key"] = api_key
    search_url = _url(PUBMED_ESEARCH_API, params)
    search_data = _request_json(search_url, source="pubmed", ca_bundle=ca_bundle)
    ids = ((search_data.get("esearchresult") or {}).get("idlist") or [])
    ids = [str(value) for value in ids if str(value).strip()]
    if not ids:
        return []

    fetch_params: dict[str, Any] = {
        "db": "pubmed",
        "id": ",".join(ids),
        "rettype": "abstract",
        "retmode": "xml",
    }
    if mailto:
        fetch_params["email"] = mailto
    if api_key:
        fetch_params["api_key"] = api_key
    fetch_url = _url(PUBMED_EFETCH_API, fetch_params)
    payload = fetch_bytes(
        fetch_url,
        source="pubmed",
        headers={"Accept": "application/xml, text/xml"},
        timeout=30.0,
        ca_bundle=ca_bundle,
    )
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise SourceRequestError("pubmed", "service returned invalid XML", url=fetch_url) from exc
    return [_pubmed_row(article) for article in root.findall("PubmedArticle")]


def _crossref_date(item: Mapping[str, Any]) -> tuple[int | None, str]:
    for key in ("published-print", "published-online", "issued", "created"):
        date = item.get(key) or {}
        parts = date.get("date-parts") or []
        if parts and parts[0]:
            values = [str(part).zfill(2) for part in parts[0]]
            year = int(values[0]) if values[0].isdigit() else None
            return year, "-".join(values)
    return None, ""


def search_crossref(
    query: str,
    *,
    limit: int = 10,
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "query.bibliographic": query.strip(),
        "rows": _limit(limit),
        "select": "DOI,title,author,container-title,published-print,published-online,issued,created,abstract,URL,type",
    }
    contact = mailto or __import__("os").environ.get("CROSSREF_MAILTO", "")
    if contact:
        params["mailto"] = contact
    data = _request_json(_url(CROSSREF_API, params), source="crossref", ca_bundle=ca_bundle)
    message = data.get("message") or {}
    rows: list[dict[str, Any]] = []
    for item in message.get("items") or []:
        year, publication_date = _crossref_date(item)
        if year_from is not None and (year is None or year < year_from):
            continue
        if year_to is not None and (year is None or year > year_to):
            continue
        authors = []
        for author in item.get("author") or []:
            name = " ".join(part for part in (author.get("given", ""), author.get("family", "")) if part)
            if name:
                authors.append(name)
        doi = str(item.get("DOI") or "").strip()
        rows.append({
            "source": "crossref",
            "source_id": doi,
            "doi": doi,
            "title": (item.get("title") or [""])[0],
            "authors": authors[:20],
            "journal": (item.get("container-title") or [""])[0],
            "year": year,
            "publication_date": publication_date,
            "abstract": _strip_markup(str(item.get("abstract") or "")),
            "type": item.get("type", ""),
            "url": item.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
        })
    return rows[:_limit(limit)]


def _openalex_abstract(work: Mapping[str, Any]) -> str:
    inverted = work.get("abstract_inverted_index") or {}
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        for index in indexes or []:
            positions.append((int(index), str(word)))
    positions.sort()
    return " ".join(word for _, word in positions)[:2000]


def search_openalex(
    query: str,
    *,
    limit: int = 10,
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "search": query.strip(),
        "per-page": _limit(limit),
        "mailto": mailto or __import__("os").environ.get("OPENALEX_MAILTO") or DEFAULT_MAILTO,
    }
    filters = []
    if year_from is not None:
        filters.append(f"from_publication_date:{int(year_from)}-01-01")
    if year_to is not None:
        filters.append(f"to_publication_date:{int(year_to)}-12-31")
    if filters:
        params["filter"] = ",".join(filters)
    data = _request_json(_url(OPENALEX_API, params), source="openalex", ca_bundle=ca_bundle)
    rows: list[dict[str, Any]] = []
    for work in data.get("results") or []:
        doi = str(work.get("doi") or "")
        if doi.startswith("https://doi.org/"):
            doi = doi[len("https://doi.org/"):]
        authors = [
            ((authorship.get("author") or {}).get("display_name") or "")
            for authorship in work.get("authorships") or []
        ]
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        rows.append({
            "source": "openalex",
            "source_id": work.get("id", ""),
            "openalex_id": work.get("id", ""),
            "doi": doi,
            "title": work.get("title", ""),
            "authors": [name for name in authors if name][:20],
            "journal": source.get("display_name", ""),
            "year": work.get("publication_year"),
            "publication_date": work.get("publication_date", ""),
            "abstract": _openalex_abstract(work),
            "cited_by_count": work.get("cited_by_count", 0),
            "relevance_score": work.get("relevance_score"),
            "url": (work.get("primary_location") or {}).get("landing_page_url") or work.get("doi") or "",
        })
    return rows[:_limit(limit)]


def _arxiv_query(query: str, year_from: int | None, year_to: int | None) -> str:
    terms = _SPACE_RE.sub(" ", query.strip()).replace('"', "")
    if not terms:
        raise ValueError("arXiv query must not be empty")
    raw = f'all:"{terms}"'
    if year_from is not None or year_to is not None:
        lower = f"{int(year_from or 1900):04d}01010000"
        upper = f"{int(year_to or 3000):04d}12312359"
        raw += f" AND submittedDate:[{lower} TO {upper}]"
    return raw


def _arxiv_id(value: str) -> str:
    cleaned = value.strip().rsplit("/", 1)[-1]
    return re.sub(r"v\d+$", "", cleaned)


def _atom_text(entry: ET.Element, tag: str) -> str:
    node = entry.find(f"{{*}}{tag}")
    return _element_text(node)


def _arxiv_row(entry: ET.Element) -> dict[str, Any]:
    raw_id = _atom_text(entry, "id")
    arxiv_id = _arxiv_id(raw_id)
    authors = []
    for author in entry.findall("{*}author"):
        name = _atom_text(author, "name")
        if name:
            authors.append(name)
    published = _atom_text(entry, "published")
    return {
        "source": "arxiv",
        "source_id": arxiv_id,
        "arxiv_id": arxiv_id,
        "title": _atom_text(entry, "title"),
        "authors": authors[:20],
        "journal": _atom_text(entry, "journal_ref") or "arXiv",
        "year": _int_year(published),
        "publication_date": published[:10],
        "abstract": _atom_text(entry, "summary"),
        "categories": [node.attrib.get("term", "") for node in entry.findall("{*}category")],
        "url": raw_id.replace("http://", "https://", 1),
    }


# //============XJQ(本次修改：新增 arXiv 官方 HTML 搜索页解析器，作为 API 429/短时不可用时的同源透明备用路径)====================//
class _ArxivHTMLParser(HTMLParser):
    """Parse the stable result fields from arxiv.org/search HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self.capture: str | None = None
        self.capture_depth = 0
        self.buffer: list[str] = []

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        value = dict(attrs).get("class") or ""
        return set(value.split())

    def _start_capture(self, kind: str) -> None:
        self.capture = kind
        self.capture_depth = 1
        self.buffer = []

    def _finish_capture(self) -> None:
        if self.current is None or self.capture is None:
            return
        text = _SPACE_RE.sub(" ", " ".join(self.buffer)).strip()
        if self.capture == "title":
            self.current["title"] = text
        elif self.capture == "authors":
            text = re.sub(r"^Authors?\s*:\s*", "", text, flags=re.IGNORECASE)
            self.current["authors"] = [name.strip() for name in text.split(",") if name.strip()]
        elif self.capture == "abstract":
            text = re.sub(r"^Abstract\s*:\s*", "", text, flags=re.IGNORECASE)
            # //============XJQ(本次修改：保留原始摘要拼接但注释掉；搜索页同时含 short/full 两份摘要，优先保留 full 段并去除截断标记)====================//
            # self.current["abstract"] = re.sub(r"\s+(More|Less)$", "", text).strip()
            # //================XJQ(本次修改：保留原始摘要拼接但注释掉；搜索页同时含 short/full 两份摘要，优先保留 full 段并去除截断标记 END===============//
            if " More " in text and " Less" in text:
                text = text.split(" More ", 1)[1].rsplit(" Less", 1)[0]
            else:
                text = re.sub(r"\s+(More|Less)$", "", text)
            # //============XJQ(本次修改：保留原摘要清理规则但注释掉，补充 arXiv 搜索页截断三角符清理)====================//
            # self.current["abstract"] = text.replace("\ufffd", "").strip(" …")
            # //================XJQ(本次修改：保留原摘要清理规则但注释掉，补充 arXiv 搜索页截断三角符清理 END===============//
            self.current["abstract"] = text.replace("\ufffd", "").strip(" …\u25b3")
        elif self.capture == "date":
            if "Submitted" in text or not self.current.get("date"):
                self.current["date"] = text
        elif self.capture == "category":
            if text:
                self.current.setdefault("categories", []).append(text)
        self.capture = None
        self.capture_depth = 0
        self.buffer = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)
        if tag == "li" and "arxiv-result" in classes:
            if self.current is not None:
                self._finish_result()
            self.current = {"authors": [], "categories": []}
            return
        if self.current is None:
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            match = re.search(r"/abs/([^/?#]+)", href)
            if match:
                self.current["arxiv_id"] = _arxiv_id(match.group(1))
                self.current["url"] = href.replace("http://", "https://", 1)
        if self.capture is not None:
            self.capture_depth += 1
            return
        if tag == "p" and "title" in classes:
            self._start_capture("title")
        elif tag == "p" and "authors" in classes:
            self._start_capture("authors")
        elif tag == "p" and "abstract" in classes:
            self._start_capture("abstract")
        elif tag == "p" and "is-size-7" in classes:
            self._start_capture("date")
        elif tag == "span" and "tag" in classes:
            self._start_capture("category")

    def handle_endtag(self, tag: str) -> None:
        if self.capture is None:
            return
        self.capture_depth -= 1
        if self.capture_depth <= 0:
            self._finish_capture()

    def handle_data(self, data: str) -> None:
        if self.capture is not None:
            self.buffer.append(data)

    def _finish_result(self) -> None:
        if not self.current:
            return
        if self.current.get("arxiv_id") and self.current.get("title"):
            self.results.append(dict(self.current))
        self.current = None

    def close(self) -> None:
        super().close()
        self._finish_capture()
        self._finish_result()


def _search_arxiv_html(
    query: str,
    *,
    limit: int,
    year_from: int | None,
    year_to: int | None,
    ca_bundle: str | None,
) -> list[dict[str, Any]]:
    # //============XJQ(本次修改：保留原 HTML 参数草案但注释掉；arXiv 搜索页对 abstracts/order/size 组合会返回 400)====================//
    # params = {
    #     "query": query.strip(),
    #     "searchtype": "all",
    #     "abstracts": "show",
    #     "order": "-announced_date_first",
    #     "size": _limit(limit),
    # }
    # //================XJQ(本次修改：保留原 HTML 参数草案但注释掉；arXiv 搜索页对 abstracts/order/size 组合会返回 400 END===============//
    params = {"query": query.strip(), "searchtype": "all"}
    request_url = _url(ARXIV_SEARCH_URL, params)
    payload = fetch_bytes(
        request_url,
        source="arxiv",
        headers={"Accept": "text/html"},
        # //============XJQ(本次修改：HTML 备用请求使用短超时且只尝试一次，避免 arXiv 限流时整个多源检索长时间挂起)====================//
        timeout=8.0,
        retries=1,
        # //================XJQ(本次修改：HTML 备用请求使用短超时且只尝试一次，避免 arXiv 限流时整个多源检索长时间挂起 END===============//
        ca_bundle=ca_bundle,
    )
    parser = _ArxivHTMLParser()
    parser.feed(payload.decode("utf-8", errors="replace"))
    parser.close()
    rows: list[dict[str, Any]] = []
    for parsed in parser.results:
        year = _int_year(str(parsed.get("date") or ""))
        if year_from is not None and (year is None or year < year_from):
            continue
        if year_to is not None and (year is None or year > year_to):
            continue
        rows.append({
            "source": "arxiv",
            "source_id": parsed["arxiv_id"],
            "arxiv_id": parsed["arxiv_id"],
            "title": parsed.get("title", ""),
            "authors": parsed.get("authors", [])[:20],
            "journal": "arXiv",
            "year": year,
            "publication_date": str(parsed.get("date") or ""),
            "abstract": parsed.get("abstract", ""),
            "categories": parsed.get("categories", []),
            "url": parsed.get("url", ""),
            "retrieval_mode": "arxiv-html-search",
        })
    return rows[:_limit(limit)]
# //================XJQ(本次修改：新增 arXiv 官方 HTML 搜索页解析器，作为 API 429/短时不可用时的同源透明备用路径 END===============//


def _relaxed_arxiv_queries(query: str) -> list[str]:
    """Return one conservative relaxation for an over-constrained HTML query."""

    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]*", query)
    if len(tokens) < 3:
        return []
    candidates = [" ".join(tokens[-2:]), " ".join(tokens[:2])]
    return list(dict.fromkeys(candidate for candidate in candidates if candidate))


def search_arxiv(
    query: str,
    *,
    limit: int = 10,
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> list[dict[str, Any]]:
    """Search arXiv with verified TLS and an official endpoint fallback."""

    params = {
        "search_query": _arxiv_query(query, year_from, year_to),
        "start": 0,
        "max_results": _limit(limit),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    last_error: SourceRequestError | None = None
    api_empty = False
    for endpoint in ARXIV_API_URLS:
        request_url = _url(endpoint, params)
        try:
            payload = fetch_bytes(
                request_url,
                source="arxiv",
                headers={"Accept": "application/atom+xml, application/xml"},
                # //============XJQ(本次修改：arXiv API 请求采用有限两次尝试，保留重试同时控制限流场景总耗时)====================//
                timeout=5.0,
                retries=1,
                # //================XJQ(本次修改：arXiv API 请求采用有限两次尝试，保留重试同时控制限流场景总耗时 END===============//
                ca_bundle=ca_bundle,
            )
            try:
                root = ET.fromstring(payload)
            except ET.ParseError as exc:
                raise SourceRequestError("arxiv", "service returned invalid Atom XML", url=request_url) from exc
            api_rows = [_arxiv_row(entry) for entry in root.findall("{*}entry")]
            if api_rows:
                return api_rows
            api_empty = True
            break
        except SourceRequestError as exc:
            last_error = exc
            # //============XJQ(本次修改：保留双 API 端点逻辑但 429 不再立即访问第二端点，直接转同源 HTML 搜索以避免再次触发限流或挂起)====================//
            if "HTTP 429" in str(exc):
                break
            # //================XJQ(本次修改：保留双 API 端点逻辑但 429 不再立即访问第二端点，直接转同源 HTML 搜索以避免再次触发限流或挂起 END===============//

    # //============XJQ(本次修改：API 全部失败时使用 arxiv.org 官方搜索页作为透明同源备用，结果标记 retrieval_mode)====================//
    try:
        html_rows = _search_arxiv_html(
            query,
            limit=_limit(limit),
            year_from=year_from,
            year_to=year_to,
            ca_bundle=ca_bundle,
        )
        if html_rows:
            return html_rows
        for relaxed_query in _relaxed_arxiv_queries(query):
            html_rows = _search_arxiv_html(
                relaxed_query,
                limit=_limit(limit),
                year_from=year_from,
                year_to=year_to,
                ca_bundle=ca_bundle,
            )
            if html_rows:
                for row in html_rows:
                    row["retrieval_query"] = relaxed_query
                return html_rows
        return []
    except SourceRequestError as fallback_error:
        # //============XJQ(本次修改：保留原 API 空结果时静默返回逻辑但注释掉，避免备用路径失败被误报为成功)====================//
        # if api_empty:
        #     return []
        # //================XJQ(本次修改：保留原 API 空结果时静默返回逻辑但注释掉，避免备用路径失败被误报为成功 END===============//
        if last_error is not None:
            raise SourceRequestError(
                "arxiv",
                f"API unavailable ({last_error}); HTML search fallback unavailable ({fallback_error})",
            ) from fallback_error
        if api_empty:
            raise SourceRequestError(
                "arxiv",
                f"API returned no records; HTML search fallback unavailable ({fallback_error})",
            ) from fallback_error
        raise
    # //================XJQ(本次修改：API 全部失败时使用 arxiv.org 官方搜索页作为透明同源备用，结果标记 retrieval_mode END===============//


def search_source(
    source: str,
    query: str,
    *,
    limit: int = 10,
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> list[dict[str, Any]]:
    handlers = {
        "pubmed": search_pubmed,
        "crossref": search_crossref,
        "openalex": search_openalex,
        "arxiv": search_arxiv,
    }
    if source not in handlers:
        raise SourceRequestError(source, "unknown source; use pubmed, crossref, openalex, or arxiv")
    kwargs = {
        "limit": limit,
        "year_from": year_from,
        "year_to": year_to,
        "ca_bundle": ca_bundle,
    }
    if source in {"pubmed", "crossref", "openalex"}:
        kwargs["mailto"] = mailto
    return handlers[source](query, **kwargs)


def _normalise(value: str) -> str:
    return _SPACE_RE.sub(" ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def _doi_key(value: str) -> str:
    return re.sub(r"^https?://doi\.org/", "", (value or "").strip().lower()).rstrip(".")


def _dedup_key(row: Mapping[str, Any]) -> tuple[str, str] | None:
    doi = _doi_key(str(row.get("doi") or ""))
    if doi:
        return ("doi", doi)
    pmid = str(row.get("pmid") or "").strip()
    if pmid:
        return ("pmid", pmid)
    arxiv_id = _arxiv_id(str(row.get("arxiv_id") or "")) if row.get("arxiv_id") else ""
    if arxiv_id:
        return ("arxiv", arxiv_id.lower())
    title = _normalise(str(row.get("title") or ""))
    authors = row.get("authors") or []
    first_author = _normalise(str(authors[0])) if authors else ""
    if title and first_author:
        return ("title-author", f"{title}|{first_author}")
    if title:
        return ("title", title)
    return None


def _merge_rows(existing: dict[str, Any], incoming: Mapping[str, Any]) -> None:
    sources = list(existing.get("sources") or [existing.get("source")])
    if incoming.get("source") and incoming.get("source") not in sources:
        sources.append(incoming["source"])
    existing["sources"] = sources
    for key, value in incoming.items():
        if key in {"source", "sources"}:
            continue
        if not existing.get(key) and value:
            existing[key] = value


def _deduplicate(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    positions: dict[tuple[str, str], int] = {}
    for item in rows:
        row = dict(item)
        key = _dedup_key(row)
        if key is None or key not in positions:
            if key is not None:
                positions[key] = len(output)
            row.setdefault("sources", [row.get("source", "")])
            output.append(row)
            continue
        _merge_rows(output[positions[key]], row)
    return output


def _status(
    *,
    searched: bool,
    status: str,
    record_count: int,
    error: str | None,
    ca_bundle: str | None,
) -> dict[str, Any]:
    return {
        "searched": searched,
        "status": status,
        "record_count": record_count,
        "error": error,
        "ca_bundle": ca_bundle_label(ca_bundle),
    }


def search_all(
    query: str,
    *,
    sources: Sequence[str] = DEFAULT_SOURCES,
    limit: int = 10,
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    ca_bundle: str | None = None,
) -> dict[str, Any]:
    """Run each requested source independently and retain source-level errors."""

    selected = tuple(dict.fromkeys(str(source).strip().lower() for source in sources if str(source).strip()))
    source_results: dict[str, dict[str, Any]] = {}
    all_rows: list[Mapping[str, Any]] = []
    for source in selected:
        try:
            rows = search_source(
                source,
                query,
                limit=limit,
                mailto=mailto,
                year_from=year_from,
                year_to=year_to,
                ca_bundle=ca_bundle,
            )
            rows = list(rows or [])
            source_results[source] = _status(
                searched=True,
                status="ok",
                record_count=len(rows),
                error=None,
                ca_bundle=ca_bundle,
            )
            all_rows.extend(rows)
        except Exception as exc:  # each source must fail independently
            error = str(exc).strip() or type(exc).__name__
            source_results[source] = _status(
                searched=True,
                status="failed",
                record_count=0,
                error=error,
                ca_bundle=ca_bundle,
            )
    papers = _deduplicate(all_rows)
    return {
        "query": query,
        "sources_requested": list(selected),
        "sources": source_results,
        "result_count": len(papers),
        "papers": papers,
    }


def _parse_sources(value: str) -> tuple[str, ...]:
    parsed = tuple(part.strip().lower() for part in value.split(",") if part.strip())
    return parsed or DEFAULT_SOURCES


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Equal-priority multi-source academic search")
    parser.add_argument("query", help="Search terms")
    parser.add_argument("--sources", default=",".join(DEFAULT_SOURCES), help="Comma-separated sources")
    parser.add_argument("--limit", type=int, default=10, help="Maximum results per source")
    parser.add_argument("--year-from", type=int, default=None)
    parser.add_argument("--year-to", type=int, default=None)
    parser.add_argument("--mailto", default="", help="Optional contact email for public APIs")
    parser.add_argument("--ca-bundle", default=None, help="Trusted PEM CA bundle path")
    parser.add_argument("--output", default=None, help="Write the JSON envelope to this path")
    parser.add_argument("--smoke-test", action="store_true", help="Require successful PubMed and arXiv records")
    args = parser.parse_args(argv)

    result = search_all(
        args.query,
        sources=_parse_sources(args.sources),
        limit=args.limit,
        mailto=args.mailto,
        year_from=args.year_from,
        year_to=args.year_to,
        ca_bundle=args.ca_bundle,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        from pathlib import Path

        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)

    if args.smoke_test:
        required = ("pubmed", "arxiv")
        return 0 if all(
            result["sources"].get(source, {}).get("status") == "ok"
            and result["sources"].get(source, {}).get("record_count", 0) > 0
            for source in required
        ) else 2
    return 0 if any(item.get("status") == "ok" for item in result["sources"].values()) else 2


if __name__ == "__main__":
    sys.exit(main())

# //================XJQ(本次修改：新增无 MCP 的 PubMed、Crossref、OpenAlex、arXiv 四源独立检索入口及来源级状态记录 END===============//
