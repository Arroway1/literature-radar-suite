# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为共享 TLS、CA 选择和重试契约新增 RED 回归测试）====================//
from __future__ import annotations

import os
import ssl
# //============XJQ(本次修改：测试不再依赖受限系统临时目录，改用现有文件验证 CA 路径优先级)====================//
# import tempfile
# //================XJQ(本次修改：测试不再依赖受限系统临时目录，改用现有文件验证 CA 路径优先级 END===============//
import unittest
from pathlib import Path
from unittest.mock import patch

from source_transport import (
    SourceRequestError,
    build_ssl_context,
    fetch_bytes,
    resolve_ca_bundle,
)


class _Response:
    status = 200

    def read(self):
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SourceTransportTests(unittest.TestCase):
    def test_explicit_ca_bundle_has_highest_precedence(self):
        # //============XJQ(本次修改：保留旧临时目录测试方案但注释掉，避免受限 ACL 造成假失败)====================//
        # with tempfile.TemporaryDirectory() as tmp:
        #     ...
        # //================XJQ(本次修改：保留旧临时目录测试方案但注释掉，避免受限 ACL 造成假失败 END===============//
        explicit = Path(ssl.get_default_verify_paths().cafile or __file__)
        if not explicit.is_file():
            explicit = Path(__file__)
        env_file = Path(__file__)
        with patch.dict(os.environ, {"ACADEMIC_SEARCH_CA_BUNDLE": str(env_file)}):
            self.assertEqual(resolve_ca_bundle(str(explicit)), explicit)

    def test_environment_ca_bundle_is_used_when_explicit_is_missing(self):
        # //============XJQ(本次修改：保留旧临时目录测试方案但注释掉，改用现有文件模拟环境变量)====================//
        # with tempfile.TemporaryDirectory() as tmp:
        #     ...
        # //================XJQ(本次修改：保留旧临时目录测试方案但注释掉，改用现有文件模拟环境变量 END===============//
        env_file = Path(__file__)
        with patch.dict(os.environ, {"ACADEMIC_SEARCH_CA_BUNDLE": str(env_file)}, clear=False):
            with patch.dict(os.environ, {"SSL_CERT_FILE": ""}, clear=False):
                self.assertEqual(resolve_ca_bundle(), env_file)

    def test_ssl_context_requires_certificate_verification(self):
        context = build_ssl_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_fetch_bytes_retries_transient_failure_then_returns_payload(self):
        calls = []

        def fake_open(request, timeout, context):
            calls.append((request.full_url, timeout, context.check_hostname))
            if len(calls) == 1:
                raise OSError("connection reset")
            return _Response()

        with patch("source_transport.urllib.request.urlopen", side_effect=fake_open):
            with patch("source_transport.time.sleep"):
                result = fetch_bytes("https://example.test/data", source="test", retries=2)

        self.assertEqual(result, b"ok")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[-1][2])

    def test_fetch_bytes_reports_source_after_retry_exhaustion(self):
        with patch(
            "source_transport.urllib.request.urlopen",
            side_effect=OSError("offline"),
        ):
            with patch("source_transport.time.sleep"):
                with self.assertRaisesRegex(SourceRequestError, r"\[test\].*offline"):
                    fetch_bytes("https://example.test/data", source="test", retries=2)


if __name__ == "__main__":
    unittest.main()
# //================XJQ(本次修改：为共享 TLS、CA 选择和重试契约新增 RED 回归测试 END===============//
