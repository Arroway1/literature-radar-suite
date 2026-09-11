# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为四源独立检索、PubMed 无 email 阻断和 arXiv 单次编码新增 RED 回归测试）====================//
"""Contract tests for the dependency-free multi-source search entry point."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from multi_source_search import DEFAULT_SOURCES, search_all, search_arxiv, search_pubmed
from source_transport import SourceRequestError


PUBMED_SEARCH = json.dumps({"esearchresult": {"idlist": ["123456"]}}).encode()
PUBMED_FETCH = b"""
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>123456</PMID>
      <Article>
        <ArticleTitle>GRE fat saturation in MRI</ArticleTitle>
        <Abstract><AbstractText>Fat saturation was evaluated.</AbstractText></Abstract>
        <Journal><Title>Magnetic Resonance in Medicine</Title></Journal>
        <JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue>
        <AuthorList><Author><ForeName>Jane</ForeName><LastName>Doe</LastName></Author></AuthorList>
      </Article>
    </MedlineCitation>
    <PubmedData><ArticleIdList><ArticleId IdType="doi">10.1000/example</ArticleId></ArticleIdList></PubmedData>
  </PubmedArticle>
</PubmedArticleSet>
"""


ARXIV_FEED = b"""
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <title>GRE fat saturation in MRI</title>
    <summary>A preprint abstract.</summary>
    <published>2024-01-10T00:00:00Z</published>
    <author><name>Jane Doe</name></author>
    <journal_ref>arXiv</journal_ref>
  </entry>
</feed>
"""

ARXIV_SEARCH_HTML = b"""
<ol>
  <li class="arxiv-result">
    <p class="list-title"><a href="https://arxiv.org/abs/2401.01234v2">arXiv:2401.01234</a></p>
    <span class="tag is-small is-link">physics.med-ph</span>
    <p class="title is-5 mathjax">GRE fat saturation in MRI</p>
    <p class="authors"><span>Authors:</span> Jane Doe, John Smith</p>
    <p class="abstract mathjax"><span>Abstract:</span> A browser-search fallback abstract.</p>
    <p class="is-size-7"><span>Submitted</span> 10 January, 2024;</p>
  </li>
</ol>
"""


class MultiSourceSearchTests(unittest.TestCase):
    def test_pubmed_search_does_not_require_email_and_parses_records(self):
        with patch("multi_source_search.fetch_bytes", side_effect=[PUBMED_SEARCH, PUBMED_FETCH]) as fetch:
            rows = search_pubmed("GRE fat sat", limit=5, mailto="")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pmid"], "123456")
        self.assertEqual(rows[0]["doi"], "10.1000/example")
        self.assertEqual(rows[0]["title"], "GRE fat saturation in MRI")
        self.assertEqual(fetch.call_count, 2)

    def test_arxiv_query_is_encoded_once_and_returns_identifier(self):
        captured = {}

        def fake_fetch(url, **kwargs):
            captured["url"] = url
            return ARXIV_FEED

        with patch("multi_source_search.fetch_bytes", side_effect=fake_fetch):
            rows = search_arxiv("GRE fat sat", limit=1)

        self.assertEqual(rows[0]["arxiv_id"], "2401.01234")
        self.assertIn("search_query=", captured["url"])
        self.assertNotIn("%2520", captured["url"])
        self.assertNotIn("+AND+", captured["url"])

    def test_arxiv_search_page_fallback_keeps_arxiv_source_after_api_rate_limit(self):
        # //============XJQ(本次修改：保留原先模拟两个 API 端点均 429 的方案但注释掉；429 现在直接走同源 HTML 备用)====================//
        # failures = [
        #     SourceRequestError("arxiv", "HTTP 429"),
        #     SourceRequestError("arxiv", "HTTP 429"),
        # ]
        # //================XJQ(本次修改：保留原先模拟两个 API 端点均 429 的方案但注释掉；429 现在直接走同源 HTML 备用 END===============//
        failures = [SourceRequestError("arxiv", "HTTP 429")]

        with patch("multi_source_search.fetch_bytes", side_effect=failures + [ARXIV_SEARCH_HTML]):
            rows = search_arxiv("GRE fat sat", limit=1)

        self.assertEqual(rows[0]["source"], "arxiv")
        self.assertEqual(rows[0]["arxiv_id"], "2401.01234")
        self.assertIn("browser-search fallback", rows[0]["abstract"])

    # //============XJQ(本次修改：新增回归测试，防止 arXiv API 空结果后 HTML 备用失败被误报为成功无结果)====================//
    def test_arxiv_empty_api_with_unavailable_html_is_reported_as_failure(self):
        empty_feed = b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        html_failure = SourceRequestError("arxiv", "timeout")

        with patch("multi_source_search.fetch_bytes", side_effect=[empty_feed, html_failure]):
            with self.assertRaises(SourceRequestError) as raised:
                search_arxiv("GRE fat sat", limit=1)

        self.assertIn("HTML search fallback unavailable", str(raised.exception))
    # //================XJQ(本次修改：新增回归测试，防止 arXiv API 空结果后 HTML 备用失败被误报为成功无结果 END===============//

    def test_search_all_runs_every_requested_source_and_keeps_failure(self):
        calls = []

        def fake_source(source, query, **kwargs):
            calls.append(source)
            if source == "pubmed":
                raise SourceRequestError("pubmed", "TLS certificate verification failed")
            if source == "crossref":
                return [{"source": "crossref", "doi": "10.1000/shared", "title": "Shared"}]
            if source == "openalex":
                return [{"source": "openalex", "doi": "10.1000/shared", "title": "Shared"}]
            return [{"source": "arxiv", "arxiv_id": "2401.01234", "title": "Preprint"}]

        with patch("multi_source_search.search_source", side_effect=fake_source):
            result = search_all("MRI", sources=DEFAULT_SOURCES, limit=3)

        self.assertEqual(calls, list(DEFAULT_SOURCES))
        self.assertEqual(result["sources"]["pubmed"]["status"], "failed")
        self.assertTrue(result["sources"]["pubmed"]["searched"])
        self.assertEqual(result["sources"]["crossref"]["record_count"], 1)
        self.assertEqual(result["result_count"], 2)


if __name__ == "__main__":
    unittest.main()

# //================XJQ(本次修改：为四源独立检索、PubMed 无 email 阻断和 arXiv 单次编码新增 RED 回归测试 END===============//
