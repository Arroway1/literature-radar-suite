# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为四来源实际端点预检、可信 CA 状态和 arXiv 同源备用新增 RED 回归测试)====================//
from __future__ import annotations

import unittest
from unittest.mock import patch

from preflight import check_endpoints


class PreflightTests(unittest.TestCase):
    def test_preflight_checks_all_equal_priority_sources_with_shared_transport(self):
        calls = []

        def fake_fetch(url, **kwargs):
            calls.append((url, kwargs["source"]))
            return b"ok"

        with patch("preflight.fetch_bytes", side_effect=fake_fetch):
            result = check_endpoints()

        self.assertEqual(set(result), {"PubMed E-utilities", "CrossRef REST", "OpenAlex REST", "arXiv API"})
        self.assertEqual({source for _, source in calls}, {"pubmed", "crossref", "openalex", "arxiv"})
        for info in result.values():
            self.assertTrue(info["searched"])
            self.assertEqual(info["status"], "ok")
            self.assertIn("ca_bundle", info)


if __name__ == "__main__":
    unittest.main()

# //================XJQ(本次修改：为四来源实际端点预检、可信 CA 状态和 arXiv 同源备用新增 RED 回归测试 END===============//
