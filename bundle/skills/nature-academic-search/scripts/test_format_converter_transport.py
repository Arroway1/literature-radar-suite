# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为 citation format-converter 共用可信 CA/重试传输新增 RED 回归测试)====================//
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


def _load_converter():
    path = Path(__file__).with_name("format-converter.py")
    spec = importlib.util.spec_from_file_location("format_converter_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FormatConverterTransportTests(unittest.TestCase):
    def test_pubmed_esearch_uses_shared_verified_transport(self):
        module = _load_converter()
        xml = b"<eSearchResult><IdList><Id>12345678</Id></IdList></eSearchResult>"
        with patch.object(module, "fetch_text", return_value=xml.decode("utf-8")) as fetch:
            result = module.esearch("MRI", max_results=1)

        self.assertEqual(result, ["12345678"])
        self.assertEqual(fetch.call_args.kwargs["source"], "pubmed")
        self.assertGreaterEqual(fetch.call_args.kwargs["retries"], 2)


if __name__ == "__main__":
    unittest.main()

# //================XJQ(本次修改：为 citation format-converter 共用可信 CA/重试传输新增 RED 回归测试 END===============//
