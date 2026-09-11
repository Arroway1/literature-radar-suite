# -*- coding: utf-8 -*-
"""
Pre-flight checker for the four equal-priority public literature sources.

The check uses the same verified transport as the no-MCP search path and keeps
each source's status independently. arXiv API rate limits may be reported as
an API warning while its official HTML search path is still usable.
"""

import argparse
import sys
import time

from source_transport import SourceRequestError, ca_bundle_label, fetch_bytes

ENDPOINTS = [
    {
        "name": "PubMed E-utilities",
        "source": "pubmed",
        "url": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=magnetic+resonance+imaging&retmax=1&retmode=json",
        "timeout": 12,
        "affected": "PubMed search and citation conversion",
    },
    {
        "name": "CrossRef REST",
        "source": "crossref",
        "url": "https://api.crossref.org/works?query.bibliographic=magnetic+resonance+imaging&rows=1",
        "timeout": 12,
        "affected": "CrossRef search and DOI conversion",
    },
    {
        "name": "OpenAlex REST",
        "source": "openalex",
        "url": "https://api.openalex.org/works?search=magnetic+resonance+imaging&per-page=1",
        "timeout": 12,
        "affected": "OpenAlex no-MCP search utility",
    },
    {
        "name": "arXiv API",
        "source": "arxiv",
        "url": "https://export.arxiv.org/api/query?id_list=1706.03762&max_results=1",
        "timeout": 8,
        "fallback": "https://arxiv.org/search/?query=fat+saturation&searchtype=all",
        "affected": "arXiv search and citation conversion",
    },
]


# //============XJQ(本次修改：保留原始单端点 urlopen 预检实现但注释掉，统一改用四源共享可信传输并保留来源级状态)====================//
# def check_single(name, url, timeout, expect_status=None):
#     """Check a single endpoint. Returns (ok, elapsed, error_message_or_None)."""
#     start = time.perf_counter()
#     try:
#         with urlopen(url, timeout=timeout) as resp:
#             status = resp.status
#             _ = resp.read()
#         elapsed = time.perf_counter() - start
#         if expect_status is not None and status != expect_status:
#             return False, elapsed, f"unexpected HTTP {status} (expected {expect_status})"
#         return True, elapsed, None
#     except Exception as e:
#         elapsed = time.perf_counter() - start
#         error_str = str(e)
#         if "time" in error_str.lower() and "out" in error_str.lower():
#             error_str = "timeout after {}s".format(timeout)
#         elif hasattr(e, "reason") and e.reason is not None:
#             error_str = str(e.reason)
#         elif hasattr(e, "code"):
#             error_str = "HTTP {}".format(e.code)
#         return False, elapsed, error_str
# //================XJQ(本次修改：保留原始单端点 urlopen 预检实现但注释掉，统一改用四源共享可信传输并保留来源级状态 END===============//

# //============XJQ(本次修改：预检四个平级来源，arXiv API 失败时检查同源 HTML 搜索页，不把 OpenAlex 静默当作替代)====================//
def check_single(
    name,
    url,
    timeout,
    expect_status=None,
    *,
    source=None,
    fallback=None,
    ca_bundle=None,
):
    """Check one source and return a source-level diagnostic dictionary."""
    del expect_status  # fetch_bytes validates HTTP status and raises on failure.
    source = source or name.lower().replace(" ", "-")
    start = time.perf_counter()
    base = {
        "searched": True,
        "status": "failed",
        "record_count": 0,
        "error": None,
        "ca_bundle": ca_bundle_label(ca_bundle),
        "retrieval_mode": "api",
    }
    try:
        payload = fetch_bytes(
            url,
            source=source,
            timeout=timeout,
            retries=1,
            ca_bundle=ca_bundle,
        )
        if not payload:
            raise SourceRequestError(source, "empty response")
        base.update({"ok": True, "status": "ok", "record_count": 1})
        return {**base, "time": time.perf_counter() - start}
    except SourceRequestError as api_error:
        base["api_error"] = str(api_error)
        if fallback:
            try:
                payload = fetch_bytes(
                    fallback,
                    source=source,
                    timeout=min(timeout, 8),
                    retries=1,
                    ca_bundle=ca_bundle,
                )
                if payload:
                    base.update({
                        "ok": True,
                        "status": "ok",
                        "record_count": 1,
                        "error": None,
                        "retrieval_mode": "same-source-html-fallback",
                    })
                    return {**base, "time": time.perf_counter() - start}
            except SourceRequestError as fallback_error:
                base["error"] = f"API: {api_error}; HTML fallback: {fallback_error}"
        base["error"] = base["error"] or str(api_error)
        base["ok"] = False
        base["time"] = time.perf_counter() - start
        return base


def check_endpoints(ca_bundle=None):
    """Check all configured sources independently."""
    results = {}
    for ep in ENDPOINTS:
        results[ep["name"]] = check_single(
            ep["name"],
            ep["url"],
            ep["timeout"],
            ep.get("expect_status"),
            source=ep["source"],
            fallback=ep.get("fallback"),
            ca_bundle=ca_bundle,
        )
    return results


def print_report(results):
    """Print a human-readable source-level pre-flight report."""
    ok_count = sum(1 for value in results.values() if value["status"] == "ok")
    total = len(results)

    print("PRE-FLIGHT REPORT")
    for name, info in results.items():
        status = "OK" if info["status"] == "ok" else "FAIL"
        mode = f" [{info.get('retrieval_mode')}]" if info.get("retrieval_mode") != "api" else ""
        extra = "" if status == "OK" else f" ({info.get('error')})"
        print(f"  {name:20s}: {status} ({info['time']:.1f}s){mode}{extra}")

    print(f"  {ok_count}/{total} sources reachable.")
    if ok_count < total:
        print("  Affected:")
        for ep in ENDPOINTS:
            info = results[ep["name"]]
            if info["status"] != "ok":
                print(f"    - {ep['name']}: {ep['affected']}")
    return ok_count == total


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check academic source connectivity")
    parser.add_argument("--ca-bundle", default=None, help="Trusted PEM CA bundle path")
    args = parser.parse_args(argv)
    results = check_endpoints(ca_bundle=args.ca_bundle)
    all_ok = print_report(results)
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
