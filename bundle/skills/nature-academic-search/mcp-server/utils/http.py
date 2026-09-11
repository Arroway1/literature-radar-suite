# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为 MCP 来源提供统一可信 TLS、CA 发现、requests 校验路径和有限重试)====================//
"""Small verified-transport helpers used by MCP source adapters."""

from __future__ import annotations

import importlib
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Mapping


CA_ENV = "ACADEMIC_SEARCH_CA_BUNDLE"
TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


class SourceHTTPError(RuntimeError):
    """A safe, source-labelled transport error."""

    def __init__(self, source: str, message: str):
        self.source = source
        super().__init__(f"[{source}] {message}")


def _existing_file(value: str | os.PathLike[str] | None) -> Path | None:
    if not value:
        return None
    try:
        candidate = Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def _runtime_candidates() -> list[Path]:
    prefixes: list[Path] = []
    for raw in (sys.prefix, getattr(sys, "base_prefix", "")):
        if raw:
            prefix = Path(raw)
            if prefix not in prefixes:
                prefixes.append(prefix)
    candidates: list[Path] = []
    for prefix in prefixes:
        candidates.extend([
            prefix / "Lib" / "site-packages" / "certifi" / "cacert.pem",
            prefix / "Lib" / "site-packages" / "pip" / "_vendor" / "certifi" / "cacert.pem",
            prefix / "lib" / "python" / "site-packages" / "certifi" / "cacert.pem",
            prefix / "etc" / "ssl" / "cert.pem",
        ])
    try:
        executable = Path(sys.executable).resolve()
        for parent in executable.parents:
            candidates.extend([
                parent / "mingw64" / "etc" / "ssl" / "certs" / "ca-bundle.crt",
                parent / "mingw64" / "etc" / "ssl" / "cert.pem",
            ])
    except (OSError, RuntimeError):
        pass
    try:
        default = ssl.get_default_verify_paths().cafile
        if default:
            candidates.append(Path(default))
    except (AttributeError, OSError):
        pass
    return candidates


def resolve_ca_bundle(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """Resolve a readable PEM bundle without ever disabling verification."""

    for value in (
        explicit,
        os.environ.get(CA_ENV),
        os.environ.get("SSL_CERT_FILE"),
        os.environ.get("REQUESTS_CA_BUNDLE"),
    ):
        found = _existing_file(value)
        if found:
            return found
    try:
        certifi = importlib.import_module("certifi")
        found = _existing_file(certifi.where())
        if found:
            return found
    except (ImportError, AttributeError, OSError):
        pass
    for candidate in _runtime_candidates():
        found = _existing_file(candidate)
        if found:
            return found
    return None


def ca_bundle_label(explicit: str | os.PathLike[str] | None = None) -> str:
    found = resolve_ca_bundle(explicit)
    return str(found) if found else "default-verified-context"


def requests_verify(explicit: str | os.PathLike[str] | None = None) -> str | bool:
    """Return a requests-compatible verified CA value."""

    found = resolve_ca_bundle(explicit)
    return str(found) if found else True


def build_ssl_context(explicit: str | os.PathLike[str] | None = None) -> ssl.SSLContext:
    found = resolve_ca_bundle(explicit)
    try:
        context = ssl.create_default_context(cafile=str(found)) if found else ssl.create_default_context()
    except (OSError, ssl.SSLError) as exc:
        raise SourceHTTPError(
            "transport",
            f"Unable to build verified TLS context: {exc}. Set {CA_ENV} to a trusted PEM bundle",
        ) from exc
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def _is_certificate_error(error: BaseException) -> bool:
    text = repr(error).lower()
    return isinstance(error, ssl.SSLCertVerificationError) or "certificate_verify_failed" in text or "certificate verify failed" in text


def _error_text(error: BaseException) -> str:
    if _is_certificate_error(error):
        return f"TLS certificate verification failed. Set {CA_ENV} to a trusted PEM bundle"
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    reason = getattr(error, "reason", None)
    return str(reason or error).strip() or type(error).__name__


def _retry_delay(error: BaseException, attempt: int) -> float:
    if isinstance(error, urllib.error.HTTPError) and error.headers:
        try:
            return min(8.0, max(0.0, float(error.headers.get("Retry-After", ""))))
        except (TypeError, ValueError):
            pass
    return min(8.0, 0.5 * (2 ** max(0, attempt - 1)))


def fetch_text(
    url: str,
    *,
    source: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
    retries: int = 3,
    ca_bundle: str | os.PathLike[str] | None = None,
) -> str:
    """GET text with hostname verification and bounded transient retries."""

    context = build_ssl_context(ca_bundle)
    request_headers = {"User-Agent": "literature-radar/2.1", "Accept": "*/*"}
    if headers:
        request_headers.update(dict(headers))
    attempts = max(1, int(retries))
    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in TRANSIENT_HTTP or attempt >= attempts:
                raise SourceHTTPError(source, _error_text(exc)) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            last_error = exc
            if _is_certificate_error(exc) or attempt >= attempts:
                raise SourceHTTPError(source, _error_text(exc)) from exc
        time.sleep(_retry_delay(last_error or RuntimeError("request failed"), attempt))
    raise SourceHTTPError(source, _error_text(last_error or RuntimeError("request failed")))


# //================XJQ(本次修改：为 MCP 来源提供统一可信 TLS、CA 发现、requests 校验路径和有限重试 END===============//
