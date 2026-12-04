# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- Signing allowlist: `SIGNING_ALLOWED_HOSTS` limits which hosts `/sign` signs and which `/verify` (and the MCP tool) accept as valid (`host not allowed` otherwise), so a leaked API key cannot vouch for a phishing domain; a warning is logged while it is unset
- **Breaking:** `/sign` callers are configured in `SIGNING_CALLERS` as `label:scrypt$salt$hash` entries (one token per calling system, created by `scripts/gen_api_key.py`; the label is logged on `/sign`). Tokens are stored as scrypt hashes instead of SHA-256; `SIGNING_API_KEY_HASHES` is no longer accepted and stops startup, so every caller needs a new token
- `SIGN_INTERNAL_ONLY=true` makes `/sign` answer 404 to requests that came through a proxy, so signing can be kept to the Docker network / localhost
- `docker-compose.yml` publishes the port on `127.0.0.1:8505` by default (was all interfaces); `docker-compose.internal.yml` (`QR_PUBLISH_PORT=false`) publishes none
- `/metrics` is internal only (404 through Cloudflare / a proxy) and no longer lists configuration as JSON
- MCP `verify_signed_code`: JWKS URLs are cached for 5 minutes and redirects are refused (no https → http downgrade)
- CI publishes the image to GHCR (`.github/workflows/image.yml`) with an SBOM and SLSA provenance, scans the pushed digest with Trivy and signs it with cosign; `scripts/deploy_local.sh pull <ref@sha256:...>` (`make docker-pull`) deploys only a signed digest, so the scanned image is the one that runs
- Memory exhaustion under concurrent requests (16 parallel `ean13&scale=40` requests took the workers from 108 MB to 592 MB, past the 256 MB container limit): output images are now checked before rendering and limited to 4096 px per side and 8 megapixels (400 with a clear message); `scale` is limited to 1–20 (was 1–40)
- gunicorn runs 1 worker (was 2; rendering is CPU-bound and the container has half a CPU), recycles it every ~500 requests, and the image sets `MALLOC_ARENA_MAX=2`. The same load now peaks at about 130 MB
- Content rules (non-empty, length limits, ASCII-only Code 128) moved from `main.py` into `codes.render`, so the MCP `generate_code` tool enforces them too; it previously accepted 500-character Code 128 and empty QR content, and non-ASCII Code 128 raised a library error
- Log injection: CR/LF in a request path are escaped in both the app's 404 log line and gunicorn's access log, so a crafted URL cannot forge log lines
- `DEBUG=true` (`make run-dev`) binds `127.0.0.1` only, so the Werkzeug debugger is never reachable from the network
- GS1 `domain` must have a numeric port (if any) and a path of plain segments (letters, digits, `. _ ~ -`); `https://evil.example:abc/p q` and similar no longer produce invalid Digital Links
- Reviewed DOMPurify advisories GHSA-hrxw-jjj6-2g2j and GHSA-qm7q-q8h9-jg8q (published 2026-12-03, `SAFE_FOR_TEMPLATES` bypasses) in the vendored Swagger UI: not reachable, since Swagger UI never enables `SAFE_FOR_TEMPLATES`; allowlisted until a Swagger UI release bundles DOMPurify 3.5.0+
- CI, `make` and pre-commit now run flake8, black, isort, mypy and bandit on every module and `scripts/`, not only `main.py`

### Changed
- `/metrics` returns Prometheus text format: `qr_http_requests_total{endpoint,status}`, `qr_render_seconds{type}`, `qr_build_info`, and is no longer in the public OpenAPI spec
- Request IDs: every response has `X-Request-ID` (the caller's if well-formed, else Cloudflare's `Cf-Ray`, else a new one) and every app and access log line carries it
- `LOG_FORMAT=json` writes app and gunicorn access logs as one JSON object per line (compose default); `text` stays the default outside compose
- Docker image runs on Python 3.14 (`python:3.14-slim`, pinned by digest) instead of 3.15, until 3.15 has matured; Dependabot no longer proposes Python minor/major bumps for the image. CI still tests 3.12–3.15
- `docs/deployment-security.md`: Cloudflare Tunnel ingress that exposes only the public paths, Cloudflare rate limiting rule, internal signing, deploying by digest, offline `docker save` / `load`
- `429` responses carry `Retry-After` (and `X-RateLimit-*` headers on every rate-limited endpoint) so clients such as n8n back off correctly
- Error messages and `/metrics` list the types in a fixed order
- `/generate` reports `QR code generation error` (not `Barcode ...`) when a `gs1qr` render fails
- `/sign` ignores JSON booleans instead of turning `true` into the text `"True"`
- README and `run_local.sh`: `docker run` uses the same hardening flags as compose and publishes on `127.0.0.1`; the README states the image's Python version (3.15)

### Fixed
- Code 128 at 1 px per module (`type=barcode&scale=1`, or a `size` that resolves to it) returned 500 because python-barcode drew a zero-width rectangle; it now renders and scans (other scales are byte-identical)
- Docker builds (CI and `scripts/deploy_local.sh`) no longer reuse a cached `apt-get upgrade` layer: the runtime stage is rebuilt uncached (`--no-cache-filter runtime`), so Debian security fixes released after the last build are applied (e.g. CVE-2026-124851 in `libzstd1`, which the Trivy scan caught while the cached image still had the old package)

## [0.2.2] - 2026-11-18

### Security
- Upgraded the vendored Swagger UI from 5.34.0 to 5.35.0 (`static/vendor/swagger-ui-5.35.0/`, byte-identical to the npm release). It bundles DOMPurify 3.4.17 instead of 3.4.16, which fixes GHSA-cg2g-xh64-v4q7, GHSA-mrv2-3pqr-j5jr and GHSA-c6gr-qvv4-5v3f; the reviewed-advisory allowlist for vendored code is now empty

## [0.2.1] - 2026-11-18

### Security
- Upgraded the vendored Swagger UI from 5.33.1 to 5.34.0 (`static/vendor/swagger-ui-5.34.0/`, byte-identical to the npm release). It bundles DOMPurify 3.4.16 instead of 3.4.13, which removes GHSA-6688-9rhm-gjv2 and GHSA-p98j-92pf-mc4p from the reviewed-advisory allowlist; GHSA-cg2g-xh64-v4q7, GHSA-mrv2-3pqr-j5jr and GHSA-c6gr-qvv4-5v3f remain until a release bundles DOMPurify 3.4.17

### Changed
- Docker image runs on Python 3.15 (`python:3.15-slim`, pinned by digest); all runtime dependencies install from wheels on 3.15
- The image build applies pending Debian security updates (`apt-get upgrade`) so base-image CVEs fixed upstream are not shipped; builds are therefore not byte-for-byte reproducible
- CI tests Python 3.12, 3.13, 3.14 and 3.15 (3.15 is what the image runs)
- `make lock`: no security exceptions remain (every pinned release is now past the 14-day cooldown); the dev lock again pins `pip` (needed by pip-audit), which a Dependabot update had dropped, so strict hash-checked installs such as `uv pip install --require-hashes` work

### Fixed
- Docs page: "Try it out" on `/generate` no longer pre-fills `gtin` with an example or sends the default `domain`, so plain QR / barcode requests carry only the parameters that apply (the example and default are still stated in the parameter descriptions)

---

## [0.2.0] - 2026-10-25

### Added
- `type=datamatrix` and `type=ean13` (EAN-13 adds or verifies the GS1 check digit), via zxing-cpp
- `format=svg` for every type; `scale`, `size`, `border`, `ec` (QR error correction) and `text` options
- `codes.py`: rendering independent of Flask, shared by the API and the upcoming MCP server
- Tests decode every generated image with zxing-cpp; `docs/v0.2-plan.md` describes the v0.2 roadmap
- GS1 Digital Link: `GET /gs1/digital-link` validates GTIN (check digit), batch/serial (CSET 82) and dates (`YYMMDD` or `YYYY-MM-DD`), and returns the URI, element string and AIs; `type=gs1qr` and `type=gs1datamatrix` (true GS1 `]d2` with FNC1) in `/generate`; custom resolver via `domain`
- `gs1.py` (pure, no dependencies) with Digital Link parsing, and shared GS1 test vectors in `tests/gs1_vectors.json`
- Signed anti-counterfeit codes (Ed25519): `POST /sign` (Bearer API key, hashed) for URLs or GS1 fields, `GET /verify`, `GET /.well-known/qr-signing-keys.json` (JWKS); key rotation via `SIGNING_PUBLIC_KEY_FILES`; `scripts/gen_signing_key.py`; `docker-compose.signing.yml` mounts the key as a Docker secret
- Request bodies are limited to 64 KB (was 16 MB)
- MCP server `qr_mcp.py` (stdio, official `mcp` SDK 2.3.0 `MCPServer`): read-only tools `generate_code`, `generate_gs1_code`, `build_gs1_digital_link`, `verify_signed_code`; PNG as image content, SVG as text, structured results, validation errors returned to the model; own lock `requirements-mcp.txt`, audited in CI, not in the Docker image
- `KeyRing.from_jwks()` to verify with a published JWKS (`QR_SIGNING_JWKS` path or https URL)

### Fixed (since phase 1)
- EAN-13 validation errors were wrapped twice ("Cannot encode content: …")

### Fixed
- QR content beyond capacity returned 500 (qrcode 8 raises `ValueError`, not `DataOverflowError`); now a 400 with a clear message

---

## [0.1.5] - 2026-10-25

### Security
- Security headers on every response (was `/generate` only): CSP (`default-src 'none'` for the API; same-origin scripts only for `/docs`), `X-Frame-Options: DENY` / `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`; `X-XSS-Protection` set to `0` as browsers no longer support the auditor
- Generation errors no longer echo exception text to clients
- gunicorn uses threaded workers (`gthread`, 2×4) so idle connections can no longer tie up every worker until the 30 s timeout; the gunicorn 26 control socket is disabled
- Docker Compose runs the container with a read-only root filesystem, `cap_drop: ALL`, `no-new-privileges` and a PID limit
- Swagger UI `queryConfigEnabled: false` is now explicit, so `?url=` cannot load a foreign spec
- New CI check of the vendored Swagger UI and its bundled DOMPurify against OSV, with reviewed advisories in `scripts/vendored_vuln_allowlist.json`; CI also runs weekly
- `SECURITY.md` documents the protections, known and accepted risks, and a deployment checklist

### Fixed
- `scripts/deploy_local.sh` and `run_local.sh` are executable again (`make docker-deploy` failed with "Permission denied")

---

## [0.1.4] - 2026-10-25

### Added
- GitHub Releases: pushing a `vX.Y.Z` tag publishes a release whose notes are the matching CHANGELOG section (`.github/workflows/release.yml`, `scripts/release_notes.py`); the tag must match `main.__version__` and be on `main`
- `THIRD_PARTY_NOTICES.md` listing vendored and runtime third-party licenses, the bundled DejaVu font, and trademarks (QR Code, Swagger, OpenAPI); shipped in the Docker image
- Swagger UI `NOTICE` and `swagger-ui-bundle.js.LICENSE.txt` (required by Apache-2.0 and referenced by the bundle) vendored next to the bundle
- CI: copyleft license check inside the runtime image, Trivy scan of the built image (base OS packages included), hadolint, real smoke test of `/generate` and `/apispec.json`, and a check that the current version has a CHANGELOG section

### Changed
- `LICENSE` copyright holder is now foodsaid
- Docs page footer states the license, Swagger UI attribution and the QR Code trademark
- Docker image runs as numeric `USER 1000:1000`

### Security
- Removed pip and ensurepip from the runtime image: their vendored urllib3, msgpack and setuptools were the only HIGH findings of an image scan (CVE-2026-97687, CVE-2026-97689, GHSA-6v7p-g79w-8964, CVE-2025-47273) and are unused at runtime
- CI cancels superseded pull-request runs and no longer triggers on the unused `develop` branch

---

## [0.1.3] - 2026-10-25

### Fixed
- Swagger UI "Try it out" hung for ~30 s and then failed when the `https` server was picked on a plain-http port. Without `SWAGGER_HOST`, requests now use the docs page's own scheme and host (also correct behind a TLS-terminating proxy)

### Added
- `PROXY_COUNT`: trust `X-Forwarded-For` / `X-Forwarded-Proto` from that many reverse proxies, so rate limits count real client IPs behind Cloudflare Tunnel or nginx (previously all clients shared the proxy's limit)
- `/` redirects to `/docs`

### Changed
- Docs page: bilingual (Chinese/English) texts, `/generate` opens ready to execute, request duration shown, Servers dropdown and Schemas section hidden, contact/license links removed, tighter layout and an icon
- Without `SWAGGER_HOST` the spec has no `servers` list (Swagger UI then uses the page's own origin)
- `SWAGGER_SCHEMES` only applies when `SWAGGER_HOST` is set; its default is now `https,http`
- Default host port is now `8505` (Docker Compose `QR_HOST_PORT`, `run_local.sh`, `make run`, README examples); the container still listens on `8080`

---

## [0.1.2] - 2026-10-25

### Changed
- API docs are now an OpenAPI 3.0 spec maintained in `openapi.json` (was Swagger 2.0 generated from docstrings); `/docs` and `/apispec.json` keep their URLs
- `SWAGGER_HOST` / `SWAGGER_SCHEMES` now fill the OpenAPI `servers` list

### Removed
- Python 3.11 support (CI now tests 3.12–3.14; Docker stays on 3.13). Lock files no longer need 3.11-only entries, which Dependabot dropped when it re-resolved them
- Unused `[build-system]` table from `pyproject.toml` (the service is not packaged)
- `flasgger` (unmaintained since 2023) and the dependencies only it needed: mistune, jsonschema, referencing, rpds-py, PyYAML, six, attrs (runtime lock 29 → 20 packages)
- Vendored jQuery and the unused Swagger UI standalone preset

### Added
- Tests that the spec documents exactly the routes the app serves, and that documented limits match the runtime config

---

## [0.1.1] - 2026-10-25

### Changed
- Upgraded Flask-Limiter 3.8.0 → 4.1.1, qrcode 7.4.2 → 8.2, gunicorn 23.0.0 → 26.2.0, python-barcode 0.15.1 → 0.16.1 (generated images are pixel-identical)
- Upgraded dev tools (pytest 9.1.1, pytest-cov 7.1.0, flake8 7.4.1, pylint 4.1.2, mypy 2.4.0, pre-commit 4.6.2, bandit 1.9.4)
- Replaced `safety` with `pip-audit` (no account needed)
- CI now also tests Python 3.14

### Security
- Hash-pinned lock files (`requirements*.txt`) generated from `requirements*.in` with a 14-day release cooldown; Docker and CI install with `--require-hashes`
- Docker base image pinned by digest; removed the unpinned `pip` upgrade from the image build
- Pre-commit hooks frozen to commit SHAs
- Fixed vulnerable dev dependencies: virtualenv 21.14.13, filelock 4.2.4, certifi 2026.10.23
- Dependabot version updates for pip, GitHub Actions and Docker with cooldown
- CI runs `pip-audit` against both lock files

---

## [0.1.0] - 2026-10-25

### Added
- Configurable barcode layout parameters (`module_width`, `module_height`, `quiet_zone`, `font_size`, `text_distance`, `margin_top`) with paper-saving defaults
- `SWAGGER_HOST` / `SWAGGER_SCHEMES` environment variables for the API docs
- `RATE_LIMIT_ENABLED`, `RATE_LIMIT`, `GENERATE_RATE_LIMIT` environment variables
- `gunicorn.conf.py` and `scripts/deploy_local.sh` (versioned build, redeploy, rollback)
- Patched local Swagger UI 5.33.1 and jQuery 3.7.1 assets for `/docs`

### Changed
- Upgraded Flask to 3.1.3 and pinned security floors for werkzeug, pillow, mistune
- Docker Compose now runs the prebuilt `qr-service:stable` image on the external `qrnetwork` network
- CI lint, type and security checks now fail the build

### Security
- Application and gunicorn access logs no longer record encoded content or query strings
- Replaced flasgger's bundled Swagger UI 3.28.0 / jQuery 2.2.4, which have known XSS issues

---

## [0.0.5] - 2026-02-01

### Added
- Full ASCII character support for barcodes (characters 0-127)
- `BARCODE_MAX_LENGTH` configuration setting (64 characters)
- Support for special characters in barcodes: `-`, `.`, `@`, `#`, `_`, `/`, etc.
- Enhanced API documentation for barcode character support

### Changed
- **Breaking**: Barcode maximum length reduced from 1000 to 64 characters
- Removed alphanumeric-only restriction for barcodes
- Improved validation logic with separate limits for QR codes and barcodes
- Updated Swagger documentation to reflect new capabilities

### Fixed
- Barcode validation now properly supports Code128 full character set
- Improved error messages for content validation

---

## [0.0.2] - 2026-02-01

### Added
- Comprehensive input validation with length limits (max 1000 chars)
- Detailed logging for all operations and errors
- Security headers (X-Content-Type-Options, X-Frame-Options, CSP, etc.)
- CORS support for cross-origin requests
- Health check endpoint (`/health`) for monitoring
- Exception handling for all code generation operations
- Type hints throughout the codebase
- Comprehensive test suite with pytest (100+ tests)
- Development dependencies (flake8, black, pylint, mypy)
- Pre-commit hooks for code quality
- GitHub Actions CI/CD pipeline
- Docker multi-stage builds for smaller images
- Non-root user in Docker containers for security
- Health check in Dockerfile
- `.dockerignore` for optimized builds
- `docker-compose.yml` for easy local development
- Complete documentation (LICENSE, CHANGELOG, CONTRIBUTING)
- Code quality tools configuration

### Changed
- Refactored main.py with proper code organization
- Moved all imports to the top (PEP 8 compliant)
- Fixed dependency versions in requirements.txt
- Improved error messages with specific details
- Enhanced Dockerfile with security best practices
- Updated `.gitignore` with comprehensive exclusions
- Improved `run_local.sh` with error checking

### Security
- Added input sanitization and validation
- Implemented rate limiting protection via input validation
- Added security response headers
- Docker containers now run as non-root user
- Fixed potential XSS and injection vulnerabilities

---

## [0.0.1] - 2026-02-01

### Added
- Initial implementation of QR code generation
- Barcode (Code128) generation support
- Flask-based REST API
- Docker support
- Basic documentation in README
- Dynamic PORT configuration

### Changed
- Updated default port from 5033 to 8080 for production
- Moved project files to repository root

---

[Unreleased]: https://github.com/foodsaid/qrbarcode/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/foodsaid/qrbarcode/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/foodsaid/qrbarcode/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/foodsaid/qrbarcode/compare/v0.1.5...v0.2.0
[0.1.5]: https://github.com/foodsaid/qrbarcode/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/foodsaid/qrbarcode/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/foodsaid/qrbarcode/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/foodsaid/qrbarcode/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/foodsaid/qrbarcode/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/foodsaid/qrbarcode/releases/tag/v0.1.0
