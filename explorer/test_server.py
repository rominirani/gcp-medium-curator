#!/usr/bin/env python3
"""Automated verification and security tests for Google Cloud Medium Explorer."""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402


def request(port: int, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


def run_tests() -> None:
    # Ensure tests run predictably against local archive on 127.0.0.1 ephemeral port 0
    saved_key = os.environ.pop("GEMINI_API_KEY", None)
    srv = server.create_server(host="127.0.0.1", port=0, use_local_only=True, ask_limit=15, general_limit=120)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        # 1. Static UI & security headers
        for path in ("/", "/static/styles.css", "/static/app.js"):
            status, hdrs, _ = request(port, "GET", path)
            assert status == 200, f"{path} returned {status}"
            lower_hdrs = {k.lower(): v for k, v in hdrs.items()}
            assert "default-src 'self'" in lower_hdrs.get("content-security-policy", "")
            assert lower_hdrs.get("x-content-type-options") == "nosniff"
            assert lower_hdrs.get("x-frame-options") == "DENY"
        print("1. Static routes and security headers PASSED")

        # 2. Health and articles endpoints + track filter
        status, hdrs, body = request(port, "GET", "/api/health")
        assert status == 200
        health = json.loads(body.decode("utf-8"))
        assert health["status"] == "ok" and health["article_count"] >= 10
        assert {k.lower(): v for k, v in hdrs.items()}.get("cache-control") == "no-store"

        status, hdrs, body = request(port, "GET", "/api/articles")
        assert status == 200
        assert {k.lower(): v for k, v in hdrs.items()}.get("cache-control") == "no-store"
        articles_payload = json.loads(body.decode("utf-8"))
        assert articles_payload["total"] >= 10

        status, _, body = request(port, "GET", "/api/articles?track=Security+%26+FinOps")
        assert status == 200
        filtered = json.loads(body.decode("utf-8"))
        assert filtered["total"] >= 1 and all(a["track"] == "Security & FinOps" for a in filtered["articles"])
        print("2. Health, articles, and track filter PASSED")

        # 3. /api/ask keyword fallback + input validation
        status, _, body = request(
            port,
            "POST",
            "/api/ask",
            body=json.dumps({"query": "stop runaway GCP billing"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert status == 200
        ask_payload = json.loads(body.decode("utf-8"))
        assert ask_payload["mode"] == "keyword"
        assert len(ask_payload["results"]) >= 1
        assert any("Defuse" in r["title"] for r in ask_payload["results"])
        assert "Defuse" in ask_payload["results"][0]["title"]
        assert "\u2014" not in body.decode("utf-8")

        for bad_body in [b'{"query": ""}', b'{"query": "' + (b"a" * 300) + b'"}']:
            status, _, _ = request(port, "POST", "/api/ask", body=bad_body, headers={"Content-Type": "application/json"})
            assert status == 400, f"Expected 400 for bad ask body, got {status}"
        print("3. /api/ask search and input validation PASSED")

        # 4. /go/<article_id> redirect + open-redirect rejection
        status, hdrs, _ = request(port, "GET", "/go/2c91927a676b?src=linkedin&fmt=daily_pick")
        assert status == 302, f"Expected 302, got {status}"
        loc = {k.lower(): v for k, v in hdrs.items()}.get("location", "")
        assert loc == "https://medium.com/google-cloud/google-cloud-budgets-dont-stop-spending-defuse-does-2c91927a676b"

        status, _, _ = request(port, "GET", "/go/unknown-id-999")
        assert status == 404, f"Expected 404 for unknown id, got {status}"
        print("4. /go click redirector and open-redirect rejection PASSED")

        # 5. Method allow-list & path traversal rejection
        status, _, _ = request(port, "PUT", "/api/articles")
        assert status == 405, f"Expected 405 for PUT, got {status}"

        status, _, _ = request(port, "GET", "/static/../server.py")
        assert status == 404, f"Expected 404 for traversal, got {status}"
        print("5. Method allow-list and static traversal rejection PASSED")

        # 6. Rate limiter test (unit + HTTP 429)
        limiter = server.RateLimiter(max_requests=2, window_seconds=60)
        assert limiter.allow("1.2.3.4") is True
        assert limiter.allow("1.2.3.4") is True
        assert limiter.allow("1.2.3.4") is False

        srv_rl = server.create_server(host="127.0.0.1", port=0, use_local_only=True, ask_limit=1, general_limit=50)
        port_rl = srv_rl.server_address[1]
        t_rl = threading.Thread(target=srv_rl.serve_forever, daemon=True)
        t_rl.start()
        try:
            b = json.dumps({"query": "bigquery cost"}).encode("utf-8")
            s1, _, _ = request(port_rl, "POST", "/api/ask", body=b, headers={"Content-Type": "application/json"})
            s2, _, _ = request(port_rl, "POST", "/api/ask", body=b, headers={"Content-Type": "application/json"})
            assert s1 == 200 and s2 == 429, f"Expected (200, 429), got ({s1}, {s2})"
        finally:
            srv_rl.shutdown()
            srv_rl.server_close()
        print("6. Rate limiter 429 enforcement PASSED")

        # 7. Static security and zero em-dash audit
        explorer_dir = Path(__file__).resolve().parent
        app_js = (explorer_dir / "static" / "app.js").read_text(encoding="utf-8")
        for unsafe_dom in ("innerHTML", "outerHTML", "document.write", "insertAdjacentHTML"):
            assert unsafe_dom not in app_js, f"Unsafe DOM sink {unsafe_dom} found in app.js"

        index_html = (explorer_dir / "static" / "index.html").read_text(encoding="utf-8")
        assert "style=" not in index_html.lower()
        assert "<style" not in index_html.lower()
        assert index_html.lower().count("<script") == 1 and 'src="/static/app.js"' in index_html

        for f in explorer_dir.rglob("*"):
            if f.is_file() and "__pycache__" not in f.parts:
                assert "\u2014" not in f.read_text(encoding="utf-8"), f"Em dash found in {f}"
        print("7. Static DOM safety and zero em-dash audit PASSED")
    finally:
        srv.shutdown()
        srv.server_close()
        if saved_key is not None:
            os.environ["GEMINI_API_KEY"] = saved_key


if __name__ == "__main__":
    run_tests()
