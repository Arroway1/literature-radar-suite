# -*- coding: utf-8 -*-
# //============XJQ(本次修改：为 PubMed、Crossref、OpenAlex 和 arXiv 提供统一的可信 TLS、CA 发现与有限重试传输层）====================//
"""Small, dependency-free HTTP transport for public academic APIs.

The fallback search scripts run in environments where ``requests`` and the
academic-search MCP server may not be installed.  This module therefore uses
the standard library only, while still choosing an explicit CA bundle when a
runtime's default OpenSSL trust path is incomplete.
"""

from __future__ import annotations

import importlib
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Mapping


CA_ENV = "ACADEMIC_SEARCH_CA_BUNDLE"
TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}
DEFAULT_USER_AGENT = "literature-radar/2.1"


class SourceRequestError(RuntimeError):
    """A sanitized request failure tied to one source provider."""

    def __init__(self, source: str, message: str, *, url: str = "") -> None:
        self.source = source
        self.url = url
        super().__init__(f"[{source}] {message}")


def _existing_file(value: str | os.PathLike[str] | None) -> Path | None:
    if not value:
        return None
    try:
        candidate = Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def _runtime_ca_candidates() -> list[Path]:
    prefixes = []
    for raw in (sys.prefix, getattr(sys, "base_prefix", "")):
        if raw:
            prefix = Path(raw)
            if prefix not in prefixes:
                prefixes.append(prefix)

    candidates: list[Path] = []
    for prefix in prefixes:
        candidates.extend(
            [
                prefix / "Lib" / "site-packages" / "certifi" / "cacert.pem",
                prefix / "Lib" / "site-packages" / "pip" / "_vendor" / "certifi" / "cacert.pem",
                prefix / "lib" / "python" / "site-packages" / "certifi" / "cacert.pem",
                prefix / "etc" / "ssl" / "cert.pem",
            ]
        )

    executable = Path(sys.executable).resolve()
    for parent in executable.parents:
        candidates.extend(
            [
                parent / "mingw64" / "etc" / "ssl" / "certs" / "ca-bundle.crt",
                parent / "mingw64" / "etc" / "ssl" / "cert.pem",
            ]
        )
    return candidates


def resolve_ca_bundle(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """Return the first usable CA bundle from explicit, env, or runtime paths.

    A missing bundle is not treated as permission to disable verification.  The
    caller receives ``None`` only when no explicit/runtime bundle can be found;
    ``build_ssl_context`` still returns a certificate-verifying default context.
    """

    values: list[str | os.PathLike[str] | None] = [
        explicit,
        os.environ.get(CA_ENV),
        os.environ.get("SSL_CERT_FILE"),
        os.environ.get("REQUESTS_CA_BUNDLE"),
    ]
    for value in values:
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

    for candidate in _runtime_ca_candidates():
        found = _existing_file(candidate)
        if found:
            return found
    return None


def build_ssl_context(ca_bundle: str | os.PathLike[str] | None = None) -> ssl.SSLContext:
    """Build a hostname-checking, CERT_REQUIRED SSL context."""

    resolved = resolve_ca_bundle(ca_bundle)
    try:
        context = (
            ssl.create_default_context(cafile=str(resolved))
            if resolved
            else ssl.create_default_context()
        )
    except (OSError, ssl.SSLError) as exc:
        hint = f"Set {CA_ENV} to a readable PEM CA bundle."
        raise ValueError(f"Unable to build a verified SSL context: {exc}. {hint}") from exc
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def ca_bundle_label(ca_bundle: str | os.PathLike[str] | None = None) -> str:
    """Return a non-secret diagnostic label for the selected trust source."""

    resolved = resolve_ca_bundle(ca_bundle)
    return str(resolved) if resolved else "default-verified-context"


def _safe_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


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
    if isinstance(error, urllib.error.HTTPError):
        header = error.headers.get("Retry-After", "") if error.headers else ""
        try:
            return min(8.0, max(0.0, float(header)))
        except (TypeError, ValueError):
            pass
    return min(8.0, 0.5 * (2 ** max(0, attempt - 1)))


def fetch_bytes(
    url: str,
    *,
    source: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
    retries: int = 3,
    ca_bundle: str | os.PathLike[str] | None = None,
) -> bytes:
    """Fetch bytes with verified TLS and bounded retry for transient failures."""

    attempts = max(1, int(retries))
    request_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "*/*"}
    if headers:
        request_headers.update(dict(headers))
    safe_url = _safe_url(url)
    try:
        context = build_ssl_context(ca_bundle)
    except ValueError as exc:
        raise SourceRequestError(source, str(exc), url=safe_url) from exc

    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in TRANSIENT_HTTP or attempt >= attempts:
                raise SourceRequestError(source, _error_text(exc), url=safe_url) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            last_error = exc
            if _is_certificate_error(exc) or attempt >= attempts:
                raise SourceRequestError(source, _error_text(exc), url=safe_url) from exc

        if last_error is not None:
            time.sleep(_retry_delay(last_error, attempt))

    raise SourceRequestError(source, _error_text(last_error or RuntimeError("request failed")), url=safe_url)


def fetch_text(
    url: str,
    *,
    source: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
    retries: int = 3,
    ca_bundle: str | os.PathLike[str] | None = None,
    encoding: str = "utf-8",
) -> str:
    """Fetch and decode text while retaining the transport error contract."""

    return fetch_bytes(
        url,
        source=source,
        headers=headers,
        timeout=timeout,
        retries=retries,
        ca_bundle=ca_bundle,
    ).decode(encoding, errors="replace")


# //================XJQ(本次修改：为 PubMed、Crossref、OpenAlex 和 arXiv 提供统一的可信 TLS、CA 发现与有限重试传输层 END===============//
