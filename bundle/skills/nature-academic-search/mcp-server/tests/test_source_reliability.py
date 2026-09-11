# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为 MCP PubMed/arXiv 可靠性修复新增 email 可选、CA、重试与单次编码 RED 测试)====================//
"""Regression tests for source availability and verified transport."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


def _pubmed_config(email: str = ""):
    cfg = MagicMock()
    cfg.pubmed_email = email
    cfg.pubmed_api_key = ""
    cfg.max_rows = 50
    return cfg


class SourceReliabilityTests(unittest.TestCase):
    def test_pubmed_search_works_without_email_configuration(self):
        esearch = MagicMock()
        esearch.content = b"""
        <eSearchResult><Count>1</Count><WebEnv>ENV</WebEnv><QueryKey>1</QueryKey>
          <IdList><Id>12345678</Id></IdList></eSearchResult>
        """
        efetch = MagicMock()
        efetch.content = b"""
        <PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345678</PMID>
          <Article><ArticleTitle>Reliable MRI Search</ArticleTitle>
            <Journal><Title>Radiology</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
          </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>
        """
        with patch("sources.pubmed.get_config", return_value=_pubmed_config("")):
            with patch("sources.pubmed._get", side_effect=[esearch, efetch]):
                from sources.pubmed import PubMedSource

                result = PubMedSource().search("MRI", rows=1)

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["pmid"], "12345678")

    def test_pubmed_retries_transient_http_and_passes_verified_ca(self):
        first = MagicMock(status_code=503)
        second = MagicMock(status_code=200)
        first.raise_for_status.side_effect = __import__("requests").HTTPError(response=first)
        with patch("sources.pubmed.get_config", return_value=_pubmed_config("")):
            with patch("sources.pubmed.requests.get", side_effect=[first, second]) as request:
                with patch("sources.pubmed.time.sleep"):
                    from sources.pubmed import _get

                    response = _get("esearch.fcgi", {"db": "pubmed"}, timeout=3)

        self.assertIs(response, second)
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args.kwargs["verify"])

    def test_arxiv_query_keeps_raw_connectors_for_single_url_encoding(self):
        from sources.arxiv import ArxivSource

        query = ArxivSource._build_query("GRE fat sat", ["q-bio.MN"])
        self.assertNotIn("+AND+", query)
        self.assertNotIn("+OR+", query)
        self.assertIn("GRE fat sat", query)
        self.assertIn("cat:q-bio.MN", query)

    def test_arxiv_request_uses_verified_transport_and_retries_at_transport_layer(self):
        from sources.arxiv import ArxivSource

        with patch("sources.arxiv.fetch_text", return_value="<feed />") as fetch:
            with patch.object(ArxivSource, "_enforce_rate_limit"):
                source = ArxivSource()
                source._request({"search_query": 'all:"GRE fat sat"'})

        self.assertEqual(fetch.call_count, 1)
        kwargs = fetch.call_args.kwargs
        self.assertEqual(kwargs["source"], "arxiv")
        self.assertGreaterEqual(kwargs["retries"], 2)

    def test_arxiv_search_falls_back_to_official_html_search(self):
        html = """
        <li class="arxiv-result">
          <p class="list-title"><a href="https://arxiv.org/abs/2401.01234v1">arXiv:2401.01234</a></p>
          <span class="tag is-small">physics.med-ph</span>
          <p class="title is-5 mathjax">GRE fat saturation in MRI</p>
          <p class="authors"><span>Authors:</span> Jane Doe</p>
          <p class="abstract mathjax"><span>Abstract:</span> Same-source HTML result.</p>
          <p class="is-size-7"><span>Submitted</span> 10 January, 2024;</p>
        </li>
        """
        from sources.arxiv import ArxivSource
        from utils.errors import DataSourceError

        with patch.object(ArxivSource, "_request", side_effect=DataSourceError("arxiv", "HTTP 429")):
            with patch("sources.arxiv.fetch_text", return_value=html):
                with patch.object(ArxivSource, "_enforce_rate_limit"):
                    result = ArxivSource().search("GRE fat sat", rows=1)

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["arxiv_id"], "2401.01234")
        self.assertEqual(result["results"][0]["source"], "arxiv")


if __name__ == "__main__":
    unittest.main()

# //================XJQ(本次修改：为 MCP PubMed/arXiv 可靠性修复新增 email 可选、CA、重试与单次编码 RED 测试 END===============//
