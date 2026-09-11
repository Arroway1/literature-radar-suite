"""arXiv data source via REST API (Atom XML feed)."""

import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser

from utils.config import get_config
from utils.errors import DataSourceError
from utils.http import SourceHTTPError, fetch_text
from utils.logging import setup_logging

ARXIV_API_URL = "https://export.arxiv.org/api/query"
# //============XJQ(本次修改：保留原单端点常量并增加官方 arxiv.org 备用端点)====================//
ARXIV_API_URLS = (
    ARXIV_API_URL,
    "https://arxiv.org/api/query",
)
ARXIV_SEARCH_URL = "https://arxiv.org/search/"
# //================XJQ(本次修改：保留原单端点常量并增加官方 arxiv.org 备用端点 END===============//

ARXIV_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}

_MIN_REQUEST_INTERVAL = 3.0  # seconds between requests
_SOURCE_NAME = "arxiv"

logger = setup_logging("INFO")


# //============XJQ(本次修改：新增 arXiv 官方搜索页 HTML 结果解析，作为 API 限流或短时不可用时的同源备用)====================//
class _SearchPageParser(HTMLParser):
    """Extract stable metadata fields from arxiv.org/search result cards."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self.current: dict | None = None
        self.capture: str | None = None
        self.depth = 0
        self.buffer: list[str] = []

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        return set((dict(attrs).get("class") or "").split())

    def _begin(self, kind: str) -> None:
        self.capture = kind
        self.depth = 1
        self.buffer = []

    def _end(self) -> None:
        if self.current is None or self.capture is None:
            return
        text = re.sub(r"\s+", " ", " ".join(self.buffer)).strip()
        if self.capture == "title":
            self.current["title"] = text
        elif self.capture == "authors":
            text = re.sub(r"^Authors?\s*:\s*", "", text, flags=re.IGNORECASE)
            self.current["authors"] = [part.strip() for part in text.split(",") if part.strip()]
        elif self.capture == "abstract":
            text = re.sub(r"^Abstract\s*:\s*", "", text, flags=re.IGNORECASE)
            if " More " in text and " Less" in text:
                text = text.split(" More ", 1)[1].rsplit(" Less", 1)[0]
            # //============XJQ(本次修改：保留原摘要清理规则但注释掉，补充 arXiv 搜索页截断三角符清理)====================//
            # self.current["abstract"] = text.replace("\ufffd", "").strip(" …")
            # //================XJQ(本次修改：保留原摘要清理规则但注释掉，补充 arXiv 搜索页截断三角符清理 END===============//
            self.current["abstract"] = text.replace("\ufffd", "").strip(" …\u25b3")
        elif self.capture == "date":
            if "Submitted" in text or not self.current.get("submitted"):
                self.current["submitted"] = text
        elif self.capture == "category" and text:
            self.current.setdefault("categories", []).append(text)
        self.capture = None
        self.depth = 0
        self.buffer = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)
        if tag == "li" and "arxiv-result" in classes:
            self._finish_result()
            self.current = {"authors": [], "categories": []}
            return
        if self.current is None:
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            match = re.search(r"/abs/([^/?#]+)", href)
            if match:
                self.current["arxiv_id"] = ArxivSource._normalize_id(match.group(1))
                self.current["url"] = href.replace("http://", "https://", 1)
        if self.capture is not None:
            self.depth += 1
            return
        if tag == "p" and "title" in classes:
            self._begin("title")
        elif tag == "p" and "authors" in classes:
            self._begin("authors")
        elif tag == "p" and "abstract" in classes:
            self._begin("abstract")
        elif tag == "p" and "is-size-7" in classes:
            self._begin("date")
        elif tag == "span" and "tag" in classes:
            self._begin("category")

    def handle_endtag(self, tag: str) -> None:
        if self.capture is None:
            return
        self.depth -= 1
        if self.depth <= 0:
            self._end()

    def handle_data(self, data: str) -> None:
        if self.capture is not None:
            self.buffer.append(data)

    def _finish_result(self) -> None:
        if self.current and self.current.get("arxiv_id") and self.current.get("title"):
            self.results.append(dict(self.current))
        self.current = None

    def close(self) -> None:
        super().close()
        self._end()
        self._finish_result()
# //================XJQ(本次修改：新增 arXiv 官方搜索页 HTML 结果解析，作为 API 限流或短时不可用时的同源备用 END===============//


class ArxivSource:
    """arXiv search and retrieval via the Atom API."""

    def __init__(self):
        self._last_request_time: float = 0.0
        self._timeout: int | None = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        rows: int = 5,
        categories: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict:
        """Search arXiv.

        Parameters
        ----------
        query : str
            Free-text search query.
        rows : int
            Max number of results to return.
        categories : list[str] | None
            arXiv categories to restrict to (e.g. ["cs.AI", "cs.LG"]).
        date_from : str | None
            Start date in YYYY-MM-DD format.
        date_to : str | None
            End date in YYYY-MM-DD format.

        Returns
        -------
        dict
            {"results": [...], "total": int, "source": "arxiv"}
        """
        search_query = self._build_query(query, categories)
        date_filter = self._build_date_filter(date_from, date_to)

        params = {
            "search_query": search_query,
            "start": 0,
            "max_results": rows,
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
        if date_filter:
            # //============XJQ(本次修改：保留预编码连接符但注释掉，避免 urlencode 二次编码)====================//
            # params["search_query"] = f"{search_query}+AND+{date_filter}"
            # //================XJQ(本次修改：保留预编码连接符但注释掉，避免 urlencode 二次编码 END===============//
            params["search_query"] = f"{search_query} AND {date_filter}"

        # //============XJQ(本次修改：保留 API-only 读取路径但注释掉；API 限流时改用同一 arXiv 官方搜索页)====================//
        # raw = self._request(params)
        # results = self._parse_feed(raw)
        # //================XJQ(本次修改：保留 API-only 读取路径但注释掉；API 限流时改用同一 arXiv 官方搜索页 END===============//
        try:
            raw = self._request(params)
            results = self._parse_feed(raw)
        except DataSourceError as api_error:
            logger.warning("arXiv API unavailable; trying official HTML search: %s", api_error)
            try:
                results = self._search_html(query, rows, date_from=date_from, date_to=date_to)
            except DataSourceError:
                raise api_error
        return {
            "results": results,
            "total": len(results),
            "source": _SOURCE_NAME,
        }

    # //============XJQ(本次修改：新增同源 HTML 搜索页请求和字段归一化，保持 MCP 结果形状不变)====================//
    def _search_html(
        self,
        query: str,
        rows: int,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict]:
        """Use arxiv.org/search when the Atom API is rate-limited."""
        self._enforce_rate_limit()
        params = {"query": query.strip(), "searchtype": "all"}
        url = f"{ARXIV_SEARCH_URL}?{urllib.parse.urlencode(params)}"
        try:
            raw = fetch_text(
                url,
                source=_SOURCE_NAME,
                headers={"User-Agent": "literature-radar/2.1", "Accept": "text/html"},
                timeout=min(self._get_timeout(), 8),
                retries=1,
            )
        except SourceHTTPError as exc:
            raise DataSourceError(_SOURCE_NAME, str(exc), original_error=exc) from exc

        parser = _SearchPageParser()
        parser.feed(raw)
        parser.close()
        results = []
        for item in parser.results:
            submitted = item.get("submitted", "")
            year = _extract_year(submitted)
            if date_from and (year is None or year < int(date_from[:4])):
                continue
            if date_to and (year is None or year > int(date_to[:4])):
                continue
            results.append({
                "title": item.get("title", ""),
                "authors": item.get("authors", [])[:20],
                "year": year,
                "arxiv_id": item["arxiv_id"],
                "categories": item.get("categories", []),
                "abstract": item.get("abstract", ""),
                "pdf_url": f"https://arxiv.org/pdf/{item['arxiv_id']}",
                "source": _SOURCE_NAME,
                "retrieval_mode": "arxiv-html-search",
            })
        return results[: max(1, min(rows, 50))]
    # //================XJQ(本次修改：新增同源 HTML 搜索页请求和字段归一化，保持 MCP 结果形状不变 END===============//

    def get_by_id(self, arxiv_id: str) -> dict:
        """Retrieve a single paper by arXiv ID.

        Parameters
        ----------
        arxiv_id : str
            arXiv identifier, e.g. "2401.12345" or "2401.12345v1".

        Returns
        -------
        dict
            Paper record in unified format.
        """
        clean_id = self._normalize_id(arxiv_id)
        params = {
            "id_list": clean_id,
            "max_results": 1,
        }
        raw = self._request(params)
        results = self._parse_feed(raw)
        if not results:
            raise DataSourceError(
                _SOURCE_NAME,
                f"Paper not found: {arxiv_id}",
            )
        return results[0]

    # ------------------------------------------------------------------
    # Query construction
    # ------------------------------------------------------------------

    @staticmethod
    def _build_query(user_query: str, categories: list[str] | None = None) -> str:
        """Build the search_query parameter.

        Combines user query with optional category restrictions.
        Returns a raw arXiv expression; URL encoding is applied exactly once
        by ``_request``.
        """
        # //============XJQ(本次修改：保留原始 +AND+/+OR+ 预编码逻辑但注释掉，修复 arXiv 参数双重编码)====================//
        # parts: list[str] = []
        # parts.append(f"({user_query})")
        # if categories:
        #     cat_expr = " OR ".join(f"cat:{cat}" for cat in categories)
        #     parts.append(f"({cat_expr})")
        # combined = " AND ".join(parts)
        # combined = (
        #     combined.replace(" AND ", "+AND+")
        #     .replace(" OR ", "+OR+")
        #     .replace(" ", "+")
        # )
        # return combined
        # //================XJQ(本次修改：保留原始 +AND+/+OR+ 预编码逻辑但注释掉，修复 arXiv 参数双重编码 END===============//
        parts: list[str] = [f"({user_query.strip()})"]
        if categories:
            cat_expr = " OR ".join(f"cat:{cat}" for cat in categories)
            parts.append(f"({cat_expr})")
        return " AND ".join(parts)

    @staticmethod
    def _build_date_filter(
        date_from: str | None, date_to: str | None
    ) -> str:
        """Build submittedDate filter expression.

        The arXiv API requires the literal +TO+ syntax and 14-digit
        timestamps in the format YYYYMMDDHHMM.

        Returns a raw expression when bounds are given; ``_request`` encodes
        the complete query once.
        """
        if not date_from and not date_to:
            return ""

        # Default boundaries
        start_ts = "000000000000"
        end_ts = "999912312359"

        if date_from:
            start_ts = _date_to_ts(date_from)
        if date_to:
            end_ts = _date_to_ts(date_to, end_of_day=True)

        # //============XJQ(本次修改：保留原始 +TO+ 日期表达式但注释掉，避免 urllib.parse.urlencode 二次编码)====================//
        # return f"submittedDate:[{start_ts}+TO+{end_ts}]"
        # //================XJQ(本次修改：保留原始 +TO+ 日期表达式但注释掉，避免 urllib.parse.urlencode 二次编码 END===============//
        return f"submittedDate:[{start_ts} TO {end_ts}]"

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    # //============XJQ(本次修改：保留 arXiv 原始 urllib 单端点请求实现，改为共享可信 TLS、重试和官方备用端点)====================//
    # def _request(self, params: dict) -> str:
    #     """Execute an HTTP GET to the arXiv API with rate limiting."""
    #     self._enforce_rate_limit()
    #     url = f"{ARXIV_API_URL}?{urllib.parse.urlencode(params)}"
    #     timeout = self._get_timeout()
    #     logger.debug("arXiv request: %s", url)
    #     try:
    #         req = urllib.request.Request(url)
    #         req.add_header("User-Agent", "academic-search/1.0")
    #         with urllib.request.urlopen(req, timeout=timeout) as resp:
    #             return resp.read().decode("utf-8")
    #     except urllib.error.HTTPError as exc:
    #         if exc.code in (429, 503):
    #             raise DataSourceError(_SOURCE_NAME, f"Rate limited or unavailable (HTTP {exc.code})", original_error=exc) from exc
    #         raise DataSourceError(_SOURCE_NAME, f"HTTP error {exc.code}: {exc.reason}", original_error=exc) from exc
    #     except urllib.error.URLError as exc:
    #         raise DataSourceError(_SOURCE_NAME, f"Network error: {exc.reason}", original_error=exc) from exc
    #     except TimeoutError as exc:
    #         raise DataSourceError(_SOURCE_NAME, f"Request timed out after {timeout}s", original_error=exc) from exc
    # //================XJQ(本次修改：保留 arXiv 原始 urllib 单端点请求实现，改为共享可信 TLS、重试和官方备用端点 END===============//

    # //============XJQ(本次修改：arXiv 使用原始查询值单次 urlencode，并在传输失败时尝试第二个官方 API 端点)====================//
    def _request(self, params: dict) -> str:
        """Execute a verified, bounded-retry request to an official arXiv API."""
        self._enforce_rate_limit()
        timeout = self._get_timeout()
        last_error: SourceHTTPError | None = None
        for endpoint in ARXIV_API_URLS:
            url = f"{endpoint}?{urllib.parse.urlencode(params)}"
            logger.debug("arXiv request: %s", url)
            try:
                return fetch_text(
                    url,
                    source=_SOURCE_NAME,
                    headers={"User-Agent": "literature-radar/2.1 (mailto:nature-skills@users.noreply.github.com)", "Accept": "application/atom+xml, application/xml"},
                    # //============XJQ(本次修改：保留原配置超时/三次重试但注释掉；缩短 API 单次等待并保持两次有限重试)====================//
                    # timeout=timeout,
                    # retries=3,
                    # //================XJQ(本次修改：保留原配置超时/三次重试但注释掉；缩短 API 单次等待并保持两次有限重试 END===============//
                    timeout=min(timeout, 8),
                    retries=2,
                )
            except SourceHTTPError as exc:
                last_error = exc
                logger.warning("arXiv endpoint failed; trying next official endpoint: %s", exc)
                if "HTTP 429" in str(exc):
                    break
        if last_error is not None:
            raise DataSourceError(_SOURCE_NAME, str(last_error), original_error=last_error) from last_error
        raise DataSourceError(_SOURCE_NAME, "No official arXiv API endpoint available")
    # //================XJQ(本次修改：arXiv 使用原始查询值单次 urlencode，并在传输失败时尝试第二个官方 API 端点 END===============//

    def _enforce_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request_time
        if elapsed < _MIN_REQUEST_INTERVAL:
            time.sleep(_MIN_REQUEST_INTERVAL - elapsed)
        self._last_request_time = time.monotonic()

    def _get_timeout(self) -> int:
        if self._timeout is None:
            self._timeout = get_config().arxiv_timeout
        return self._timeout

    # ------------------------------------------------------------------
    # XML parsing
    # ------------------------------------------------------------------

    def _parse_feed(self, xml_text: str) -> list[dict]:
        """Parse arXiv Atom XML into a list of unified result dicts."""
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise DataSourceError(
                _SOURCE_NAME,
                f"Malformed XML response: {exc}",
                original_error=exc,
            ) from exc

        entries: list[dict] = []
        for entry in root.findall("atom:entry", ARXIV_NS):
            parsed = self._parse_entry(entry)
            if parsed:
                entries.append(parsed)
        return entries

    def _parse_entry(self, entry: ET.Element) -> dict | None:
        """Extract a single paper record from an Atom <entry>."""
        arxiv_id_raw = _text(entry, "atom:id", ARXIV_NS)
        if not arxiv_id_raw:
            return None

        title = _text(entry, "atom:title", ARXIV_NS) or ""
        title = re.sub(r"\s+", " ", title).strip()

        summary = _text(entry, "atom:summary", ARXIV_NS) or ""
        summary = re.sub(r"\s+", " ", summary).strip()

        authors = [
            name
            for name in (
                _text(author, "atom:name", ARXIV_NS)
                for author in entry.findall("atom:author", ARXIV_NS)
            )
            if name
        ]

        primary_cat = entry.find("arxiv:primary_category", ARXIV_NS)
        categories = []
        if primary_cat is not None:
            term = primary_cat.get("term")
            if term:
                categories.append(term)
        # Also collect secondary categories from atom:category elements
        for cat in entry.findall("atom:category", ARXIV_NS):
            scheme = cat.get("scheme", "")
            term = cat.get("term", "")
            if term and "arxiv" in scheme.lower() and term not in categories:
                categories.append(term)

        published = _text(entry, "atom:published", ARXIV_NS) or ""
        year = _extract_year(published)

        pdf_url = ""
        for link in entry.findall("atom:link", ARXIV_NS):
            if link.get("title") == "pdf":
                pdf_url = link.get("href", "")
                break

        arxiv_id = self._normalize_id(arxiv_id_raw)

        return {
            "title": title,
            "authors": authors,
            "year": year,
            "arxiv_id": arxiv_id,
            "categories": categories,
            "abstract": summary,
            "pdf_url": pdf_url,
            "source": _SOURCE_NAME,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_id(raw: str) -> str:
        """Strip URL prefix and version suffix from an arXiv ID.

        http://arxiv.org/abs/2401.12345v1 -> 2401.12345
        """
        arxiv_id = raw.strip()
        # Remove URL prefix
        match = re.search(r"(\d{4}\.\d{4,5})(v\d+)?$", arxiv_id)
        if match:
            return match.group(1)
        # Fallback: strip known prefixes
        for prefix in ("https://arxiv.org/abs/", "http://arxiv.org/abs/"):
            if arxiv_id.startswith(prefix):
                arxiv_id = arxiv_id[len(prefix):]
                break
        # Strip version
        arxiv_id = re.sub(r"v\d+$", "", arxiv_id)
        return arxiv_id


# ------------------------------------------------------------------
# Module-level helpers
# ------------------------------------------------------------------


def _text(parent: ET.Element, xpath: str, ns: dict) -> str | None:
    """Return stripped text of a sub-element, or None."""
    el = parent.find(xpath, ns)
    if el is not None and el.text:
        return el.text.strip()
    return None


def _date_to_ts(date_str: str, end_of_day: bool = False) -> str:
    """Convert YYYY-MM-DD to YYYYMMDDHHMM (14-digit timestamp).

    Parameters
    ----------
    date_str : str
        Date in YYYY-MM-DD format.
    end_of_day : bool
        If True, use 2359 as HHMM; otherwise 0000.
    """
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    suffix = "2359" if end_of_day else "0000"
    return dt.strftime("%Y%m%d") + suffix


def _extract_year(published: str) -> int | None:
    """Extract year from ISO datetime string (e.g. 2024-01-15T...)."""
    try:
        return int(published[:4])
    except (ValueError, IndexError):
        return None
