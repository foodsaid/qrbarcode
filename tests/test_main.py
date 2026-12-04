"""
Unit tests for the QR Code and Barcode generation service.
"""

import runpy
from pathlib import Path

import pytest
from flask import Response
from werkzeug.middleware.proxy_fix import ProxyFix

import codes
from main import (
    API_CSP,
    DOCS_CSP,
    OPENAPI_SPEC,
    __version__,
    add_security_headers,
    app,
    config,
    limiter,
)


@pytest.fixture
def client():
    """Create a test client for the Flask app."""
    app.config["TESTING"] = True
    limiter.reset()
    with app.test_client() as client:
        yield client


class TestHealthCheck:
    """Tests for the health check endpoint."""

    def test_health_endpoint(self, client):
        """Test that /health returns 200 OK."""
        response = client.get("/health")
        assert response.status_code == 200
        assert response.data == b"OK"


class TestValidateContent:
    """Tests for the content rules in codes.validate_content (shared by HTTP and MCP)."""

    @pytest.mark.parametrize(
        "content, kind",
        [
            ("Hello World", "qrcode"),
            ("ABC123", "barcode"),
            ("ORDER-2026@01#001", "barcode"),
            ("A" * 64, "barcode"),
            ("x" * 1000, "datamatrix"),
        ],
    )
    def test_valid(self, content, kind):
        """Test that valid content passes."""
        codes.validate_content(kind, content)

    @pytest.mark.parametrize(
        "content, kind, message",
        [
            ("", "qrcode", "Missing"),
            ("x" * 1001, "qrcode", "exceeds maximum length"),
            ("A" * 65, "barcode", "64"),
            ("Hello世界", "barcode", "ASCII"),
        ],
    )
    def test_invalid(self, content, kind, message):
        """Test that invalid content is rejected with a readable message."""
        with pytest.raises(codes.CodeError, match=message):
            codes.validate_content(kind, content)

    def test_invalid_type_lists_types_in_order(self, client):
        """Test that the invalid-type message lists the types in a stable order."""
        response = client.get("/generate?content=test&type=invalid_type")
        assert response.status_code == 400
        assert response.data.decode() == (
            "Invalid type. Must be one of: qrcode, barcode, datamatrix, ean13, gs1qr, gs1datamatrix"
        )


class TestSecurityHeaders:
    """Tests for security headers."""

    def test_security_headers_added(self):
        """Test that security headers are properly added."""
        with app.app_context():
            response = Response("test")
            response = add_security_headers(response)

            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["X-Frame-Options"] == "DENY"
            assert response.headers["X-XSS-Protection"] == "0"
            assert response.headers["Referrer-Policy"] == "no-referrer"
            assert response.headers["Content-Security-Policy"] == API_CSP

    def test_headers_on_every_response(self, client):
        """Test that docs, JSON, errors and images all carry the security headers."""
        for path in ("/docs", "/apispec.json", "/health", "/nope", "/generate?content=x"):
            response = client.get(path)
            assert response.headers["X-Content-Type-Options"] == "nosniff", path
            assert response.headers["X-Frame-Options"] == "DENY", path
            assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"], path
            response.close()

    def test_docs_csp_allows_only_same_origin_scripts(self, client):
        """Test that the docs page CSP allows same-origin scripts only, with no inline script."""
        csp = client.get("/docs").headers["Content-Security-Policy"]
        assert csp == DOCS_CSP
        assert "script-src 'self';" in csp
        assert "unsafe-eval" not in csp

    def test_client_gets_only_public_message(self, client, monkeypatch):
        """Test that a CodeError's own text (which could carry internals) never reaches clients."""

        class LeakyError(codes.CodeError):
            def __str__(self):
                return "internal detail /home/appuser/secret"

        def fail(*_args, **_kwargs):
            raise LeakyError("Readable message for the client")

        monkeypatch.setattr("codes.render", fail)
        response = client.get("/generate?content=x")
        assert response.status_code == 400
        assert response.data == b"Readable message for the client"
        monkeypatch.setattr("gs1.build", fail)
        response = client.get("/gs1/digital-link?gtin=1")
        assert response.get_json() == {"error": "Readable message for the client"}

    def test_generation_error_hides_exception_text(self, client, monkeypatch):
        """Test that a failing generator returns a generic message, not exception details."""

        def boom(*_args, **_kwargs):
            raise RuntimeError("internal path /home/appuser/secret")

        monkeypatch.setattr("codes.barcode.get", boom)
        response = client.get("/generate?content=ABC&type=barcode")
        assert response.status_code == 500
        assert response.data == b"Barcode generation error"

    def test_gs1qr_generation_error_names_qr_code(self, client, monkeypatch):
        """Test that a failing GS1 QR render reports a QR code error, not a barcode error."""

        def boom(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr("codes._render_qrcode", boom)
        response = client.get("/generate?type=gs1qr&gtin=9506000134352")
        assert response.status_code == 500
        assert response.data == b"QR code generation error"


class TestGenerateEndpoint:
    """Tests for the /generate endpoint."""

    def test_generate_missing_content(self, client):
        """Test /generate without content parameter."""
        response = client.get("/generate")
        assert response.status_code == 400
        assert b"Missing" in response.data

    def test_generate_qrcode_success(self, client):
        """Test successful QR code generation."""
        response = client.get("/generate?content=TestQR&type=qrcode")
        assert response.status_code == 200
        assert response.mimetype == "image/png"
        assert len(response.data) > 0

    @pytest.mark.parametrize(
        "query, mimetype",
        [
            ("content=LOT-42&type=datamatrix", "image/png"),
            ("content=590123412345&type=ean13", "image/png"),
            ("content=Hello&format=svg", "image/svg+xml"),
            ("content=LOT-42&type=datamatrix&format=svg&scale=4", "image/svg+xml"),
            ("content=Hello&size=300&ec=Q", "image/png"),
        ],
    )
    def test_generate_new_types_and_formats(self, client, query, mimetype):
        """Test the v0.2 types and options through HTTP, including the API CSP on SVG."""
        response = client.get(f"/generate?{query}")
        assert response.status_code == 200
        assert response.mimetype == mimetype
        assert (
            response.headers["Content-Security-Policy"]
            == "default-src 'none'; frame-ancestors 'none'"
        )

    @pytest.mark.parametrize(
        "query, message",
        [
            ("content=x&format=gif", b"Invalid format"),
            ("content=x&scale=99", b"between"),
            ("content=5901234123458&type=ean13", b"check digit"),
        ],
    )
    def test_generate_rejects_bad_options(self, client, query, message):
        """Test that invalid options are 400 with a readable message."""
        response = client.get(f"/generate?{query}")
        assert response.status_code == 400
        assert message in response.data

    def test_generate_barcode_success(self, client):
        """Test successful barcode generation."""
        response = client.get("/generate?content=123456&type=barcode")
        assert response.status_code == 200
        assert response.mimetype == "image/png"
        assert len(response.data) > 0

    def test_generate_default_type(self, client):
        """Test that default type is qrcode."""
        response = client.get("/generate?content=Test")
        assert response.status_code == 200
        assert response.mimetype == "image/png"

    def test_generate_invalid_type(self, client):
        """Test /generate with invalid type."""
        response = client.get("/generate?content=Test&type=invalid")
        assert response.status_code == 400
        assert b"Invalid type" in response.data

    def test_generate_content_too_long(self, client):
        """Test /generate with content exceeding max length."""
        long_content = "x" * 1001
        response = client.get(f"/generate?content={long_content}")
        assert response.status_code == 400
        assert b"exceeds maximum length" in response.data

    def test_generate_barcode_special_chars(self, client):
        """Test barcode generation with special characters (should succeed)."""
        response = client.get("/generate?content=ABC-123&type=barcode")
        assert response.status_code == 200
        assert response.mimetype == "image/png"

    def test_generate_barcode_too_long(self, client):
        """Test barcode generation exceeding 64 character limit."""
        long_barcode = "A" * 65
        response = client.get(f"/generate?content={long_barcode}&type=barcode")
        assert response.status_code == 400
        assert b"64" in response.data

    def test_generate_barcode_non_ascii(self, client):
        """Test barcode generation with non-ASCII characters."""
        response = client.get("/generate?content=Hello世界&type=barcode")
        assert response.status_code == 400
        assert b"ASCII" in response.data

    def test_cors_headers_present(self, client):
        """Test that CORS headers are present in response."""
        response = client.get("/generate?content=Test")
        assert "Access-Control-Allow-Origin" in response.headers
        assert "Access-Control-Allow-Methods" in response.headers

    def test_security_headers_on_generate(self, client):
        """Test that security headers are present on /generate endpoint."""
        response = client.get("/generate?content=Test")
        if response.status_code == 200:
            assert "X-Content-Type-Options" in response.headers
            assert "X-Frame-Options" in response.headers


class TestErrorHandlers:
    """Tests for error handlers."""

    def test_404_handler(self, client):
        """Test 404 error handler."""
        response = client.get("/nonexistent")
        assert response.status_code == 404
        assert b"not found" in response.data.lower()

    def test_gunicorn_access_log_escapes_control_characters(self):
        """Test that gunicorn's access log escapes CR/LF in request fields."""
        conf = runpy.run_path(str(Path(__file__).parent.parent / "gunicorn.conf.py"))
        assert conf["escape_controls"]("/nope\r\nforged") == "/nope\\x0d\\x0aforged"
        assert conf["logger_class"].__name__ == "SafeAccessLogger"
        assert conf["workers"] == 1 and conf["max_requests"] > 0

    def test_gunicorn_json_access_log_is_valid_json(self):
        """Test a hostile path still yields one valid JSON access line (after SafeAtoms)."""
        import json

        from gunicorn.glogging import SafeAtoms

        conf = runpy.run_path(str(Path(__file__).parent.parent / "gunicorn.conf.py"))
        path = '/a"b\\c\n{"x":1}\x00'
        atoms = SafeAtoms({"U": conf["escape_json"](path)})
        assert json.loads('{"path":"%(U)s"}' % atoms) == {"path": path}

    def test_404_path_cannot_forge_log_lines(self, client, caplog):
        """Test that CR/LF in a 404 path are escaped in the log (no injected lines)."""
        client.get("/nope%0a2026-12-04 - main - INFO - forged line")
        messages = [r.getMessage() for r in caplog.records if "404" in r.getMessage()]
        assert messages and all("\n" not in m for m in messages)
        assert "\\n" in messages[0]


class TestCaseSensitivity:
    """Tests for case sensitivity handling."""

    def test_type_case_insensitive(self, client):
        """Test that type parameter is case-insensitive."""
        response1 = client.get("/generate?content=Test&type=QRCODE")
        response2 = client.get("/generate?content=Test&type=QRCode")
        response3 = client.get("/generate?content=Test&type=qrcode")

        assert response1.status_code == 200
        assert response2.status_code == 200
        assert response3.status_code == 200


class TestWhitespaceHandling:
    """Tests for whitespace handling."""

    def test_content_whitespace_trimmed(self, client):
        """Test that content whitespace is trimmed."""
        response = client.get("/generate?content=  Test  ")
        assert response.status_code == 200

    def test_empty_after_trim(self, client):
        """Test that whitespace-only content is rejected."""
        response = client.get("/generate?content=   ")
        assert response.status_code == 400
        assert b"Missing" in response.data


class TestAPIDocs:
    """Tests for /docs and the OpenAPI spec at /apispec.json."""

    def test_docs_uses_vendored_assets(self, client):
        """Test that /docs loads the vendored Swagger UI and no jQuery or flasgger assets."""
        response = client.get("/docs")
        assert response.status_code == 200
        assert b"/static/vendor/swagger-ui-5.35.0/swagger-ui-bundle.js" in response.data
        assert b"/static/docs/init.js" in response.data
        assert b"jquery" not in response.data.lower()
        assert b"flasgger" not in response.data
        response.close()

    def test_vendored_assets_served(self, client):
        """Test that the docs page assets are served."""
        for path in (
            "/static/vendor/swagger-ui-5.35.0/swagger-ui-bundle.js",
            "/static/vendor/swagger-ui-5.35.0/swagger-ui.css",
            "/static/docs/init.js",
            "/static/docs/docs.css",
            "/static/docs/favicon.svg",
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            response.close()

    def test_spec_is_openapi3_with_version(self, client):
        """Test that /apispec.json is OpenAPI 3 and reports the service version."""
        spec = client.get("/apispec.json").get_json()
        assert spec["openapi"].startswith("3.")
        assert spec["info"]["version"] == __version__

    def test_spec_has_no_servers_by_default(self, client):
        """Test that without SWAGGER_HOST no servers are listed, whatever the request."""
        for base_url in ("http://127.0.0.1:8505", "https://qr.example.com"):
            spec = client.get("/apispec.json", base_url=base_url).get_json()
            assert "servers" not in spec, base_url

    def test_spec_servers_ignore_schemes_without_host(self, client, monkeypatch):
        """Test that SWAGGER_SCHEMES alone cannot advertise https on a plain-http port."""
        monkeypatch.setattr(config, "SWAGGER_SCHEMES", ["https", "http"])
        spec = client.get("/apispec.json", base_url="http://127.0.0.1:8505").get_json()
        assert all(not s["url"].startswith("https://") for s in spec.get("servers", []))

    def test_spec_servers_use_swagger_host(self, client, monkeypatch):
        """Test that SWAGGER_HOST and SWAGGER_SCHEMES override the servers list."""
        monkeypatch.setattr(config, "SWAGGER_HOST", "qr.example.com")
        spec = client.get("/apispec.json").get_json()
        assert spec["servers"] == [
            {"url": "https://qr.example.com"},
            {"url": "http://qr.example.com"},
        ]
        monkeypatch.setattr(config, "SWAGGER_SCHEMES", ["https"])
        spec = client.get("/apispec.json").get_json()
        assert spec["servers"] == [{"url": "https://qr.example.com"}]

    def test_root_redirects_to_docs(self, client):
        """Test that the bare domain sends visitors to /docs."""
        response = client.get("/")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/docs")

    def test_spec_matches_routes(self):
        """Test that every API route is documented and every documented path exists."""
        internal = {
            "/static/<path:filename>",
            "/",
            "/docs",
            "/docs/",
            "/apispec.json",
            "/metrics",
        }
        routes = {
            (rule.rule, method.lower())
            for rule in app.url_map.iter_rules()
            if rule.rule not in internal
            for method in rule.methods - {"HEAD", "OPTIONS"}
        }
        documented = {
            (path, method) for path, ops in OPENAPI_SPEC["paths"].items() for method in ops
        }
        assert routes == documented

    def test_spec_generate_params_match_validation(self):
        """Test that documented limits and types agree with the runtime config."""
        params = {p["name"]: p for p in OPENAPI_SPEC["paths"]["/generate"]["get"]["parameters"]}
        assert params["content"]["schema"]["maxLength"] == config.MAX_CONTENT_LENGTH
        assert params["type"]["schema"]["enum"] == list(config.ALLOWED_TYPES)
        for name, bounds in (
            ("scale", codes.SCALE_RANGE),
            ("size", codes.SIZE_RANGE),
            ("border", codes.BORDER_RANGE),
        ):
            schema = params[name]["schema"]
            assert (schema["minimum"], schema["maximum"]) == bounds, name


class TestRateLimit:
    """Tests for rate limiting on /generate."""

    def test_generate_rate_limited(self, client):
        """Test that /generate returns 429 once the per-IP limit is exceeded."""
        limit = int(config.GENERATE_RATE_LIMIT.split()[0])
        for _ in range(limit):
            assert client.get("/generate?content=A").status_code == 200
        response = client.get("/generate?content=A")
        assert response.status_code == 429
        assert b"Rate limit exceeded" in response.data
        assert int(response.headers["Retry-After"]) > 0

    def test_limit_counts_forwarded_client_ip_behind_proxy(self, client, monkeypatch):
        """Test that with PROXY_COUNT=1 each X-Forwarded-For client gets its own limit."""
        monkeypatch.setattr(app, "wsgi_app", ProxyFix(app.wsgi_app, x_for=1, x_proto=1))
        limit = int(config.GENERATE_RATE_LIMIT.split()[0])
        alice = {"X-Forwarded-For": "203.0.113.10"}
        for _ in range(limit):
            assert client.get("/generate?content=A", headers=alice).status_code == 200
        assert client.get("/generate?content=A", headers=alice).status_code == 429
        bob = {"X-Forwarded-For": "203.0.113.20"}
        assert client.get("/generate?content=A", headers=bob).status_code == 200

    def test_health_not_rate_limited(self, client):
        """Test that /health is exempt from rate limiting."""
        for _ in range(int(config.RATE_LIMIT.split()[0]) + 1):
            assert client.get("/health").status_code == 200


class TestMetrics:
    """Tests for the /metrics endpoint."""

    def test_metrics_prometheus_format(self, client):
        """Test the Prometheus text output: version, request counts and render timings."""
        client.get("/generate?content=A")
        client.get("/generate?content=A&type=ean13")
        response = client.get("/metrics")
        assert response.status_code == 200
        assert response.mimetype == "text/plain"
        text = response.get_data(as_text=True)
        assert f'qr_build_info{{version="{__version__}"' in text
        assert 'qr_http_requests_total{endpoint="/generate",status="200"}' in text
        assert 'qr_http_requests_total{endpoint="/generate",status="400"}' in text
        assert 'qr_render_seconds_count{type="qrcode"}' in text

    @pytest.mark.parametrize(
        "header",
        [
            {"Cf-Connecting-Ip": "203.0.113.9"},
            {"X-Forwarded-For": "203.0.113.9"},
            {"Forwarded": "for=203.0.113.9"},
        ],
    )
    def test_metrics_hidden_from_proxied_requests(self, client, header):
        """Test that requests through Cloudflare / a proxy cannot read /metrics."""
        assert client.get("/metrics", headers=header).status_code == 404

    def test_unmatched_paths_share_one_label(self, client):
        """Test that 404 paths do not create a metric series each."""
        client.get("/random-1")
        client.get("/random-2")
        text = client.get("/metrics").get_data(as_text=True)
        assert 'endpoint="unmatched",status="404"' in text and "random" not in text


class TestRequestId:
    """X-Request-ID on responses and in logs."""

    def test_generated_when_missing(self, client):
        """Test a fresh 32-hex ID is returned when the caller sends none."""
        rid = client.get("/health").headers["X-Request-ID"]
        assert len(rid) == 32 and int(rid, 16) >= 0

    def test_caller_id_and_cf_ray_are_reused(self, client):
        """Test a well-formed caller ID is echoed, else Cloudflare's Cf-Ray is used."""
        assert client.get("/health", headers={"X-Request-ID": "client-42"}).headers[
            "X-Request-ID"
        ] == ("client-42")
        ray = {"Cf-Ray": "8f1e2d3c4b5a6978-SIN"}
        assert client.get("/health", headers=ray).headers["X-Request-ID"] == ray["Cf-Ray"]

    def test_malformed_caller_id_is_replaced(self, client):
        """Test that an ID with spaces or newlines is not echoed or logged."""
        rid = client.get("/health", headers={"X-Request-ID": "a b"}).headers["X-Request-ID"]
        assert rid != "a b" and len(rid) == 32

    def test_request_id_in_log_records(self, client, caplog):
        """Test that log lines written during a request carry its ID."""
        caplog.set_level("INFO", logger="main")
        client.get("/generate?content=A", headers={"X-Request-ID": "trace-7"})
        assert any(getattr(r, "request_id", None) == "trace-7" for r in caplog.records)

    def test_json_formatter(self):
        """Test the JSON log line is one object with the request ID and escaped newlines."""
        import json
        import logging

        import observability

        record = logging.LogRecord("main", logging.WARNING, __file__, 1, "a\nb %s", ("x",), None)
        record.request_id = "r1"
        line = observability.JsonFormatter().format(record)
        assert "\n" not in line
        entry = json.loads(line)
        assert entry["msg"] == "a\nb x" and entry["request_id"] == "r1"
        assert entry["level"] == "WARNING"


class TestLogPrivacy:
    """Tests that request content never reaches the logs."""

    def test_content_not_logged(self, client, caplog):
        """Test that QR, barcode, invalid and 404 requests do not log their content."""
        secret = "CUSTOMER-SECRET-42"
        with caplog.at_level("INFO"):
            client.get(f"/generate?content={secret}")
            client.get(f"/generate?content={secret}&type=barcode")
            client.get(f"/generate?content={secret}&type=invalid")
            client.get(f"/missing?content={secret}")
        assert secret not in caplog.text
