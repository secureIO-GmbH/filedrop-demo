# Security Review Report

**Date:** 2026-05-18
**Mode:** Full codebase
**Tech stack:** Python 3.12 / Flask 3.1.0 / Werkzeug 3.1.3 / Gunicorn 23.0.0 / SQLite / Nginx / Docker
**Context loaded:** security-audit/threat-model.md ✓ | security-audit/security-scan-report.md ✓

---

## Executive Summary

FileDrop has a severely under-secured implementation for a publicly accessible service. The application contains **no authentication layer**, **no input validation** on file metadata, **no security headers**, and **no application logging** — leaving it exposed to stored XSS, storage exhaustion, and complete operational blindness. The only mitigating factor is the high-entropy (UUID4 CSPRNG) token system and the correct use of parameterised SQL queries. All six Critical/High threats from the threat model directly correspond to gaps found in the code review.

| Severity | Count |
|---|---|
| Critical | 3 |
| High | 5 |
| Medium | 3 |
| Low | 2 |

---

## Controls Overview

| Control | Rating | Severity of Gaps | Key Finding |
|---|---|---|---|
| C1 — Access Control | **Fail** | Critical | Zero authorisation on all endpoints; no auth layer exists |
| C2 — Cryptography | **Partial** | High | Token generation is sound; no TLS, no HSTS, DB unencrypted at rest |
| C3 — Input Validation | **Partial** | Critical | Parameterised SQL ✓; no filename/content-type/size validation |
| C4 — Secure Design | **Fail** | Critical | Insecure-by-default: no rate limits, no size caps, no trust boundaries enforced |
| C5 — Secure Defaults | **Fail** | High | `MAX_CONTENT_LENGTH=None`, no security headers, unlimited upload size default |
| C6 — Component Security | **Partial** | Medium | Versions pinned; 3 Medium werkzeug CVEs, 2 Low flask CVEs unfixed |
| C7 — Digital Identity | **Fail** | High | No identity system at all; token-only, no expiry, no revocation |
| C8 — Browser Security | **Fail** | High | Zero security headers in nginx or Flask; client-controlled Content-Type enables XSS |
| C9 — Logging & Monitoring | **Fail** | Medium | No application-level logging anywhere in the codebase |
| C10 — SSRF Prevention | **N/A** | — | No outbound HTTP calls; SSRF not applicable |

---

## Detailed Findings

### ⚠️ C1 — Access Control [Fail — Critical]

> Maps to: OWASP A01:2025 | STRIDE: Elevation of Privilege, Spoofing
> Threat model ref: T-011 (Risk 15), T-020 (Risk 6), T-017 (Risk 9)

**What was checked:** All route handlers in `backend/app/routes.py`, `backend/app/__init__.py` (for middleware), Flask blueprint registration.

#### GAP: No authentication or authorisation on any endpoint
- **Files:** `backend/app/routes.py:13`, `backend/app/routes.py:40`
- **Severity:** Critical
- **Detail:** Both `POST /upload` and `GET /download/<token>` have no access control whatsoever — no `@login_required`, no API key check, no session verification. Any person on the internet can upload arbitrary content and any person with a token URL can download files.
  ```python
  # routes.py:13 — no auth decorator
  @main.route("/upload", methods=["POST"])
  def upload_file():
      ...
  # routes.py:40 — no auth decorator
  @main.route("/download/<token>")
  def download_file(token):
      ...
  ```
- **Remediation:** At minimum, add an `Authorization: Bearer <upload-key>` check on `/upload` where the key is set via env var. For `/download`, the UUID4 token acts as a capability, which is acceptable only if combined with token expiry (see T-017).

#### GAP: No deny-by-default posture
- **File:** `backend/app/__init__.py:10–23`
- **Severity:** High
- **Detail:** No global middleware or before-request hook enforces any access control. Adding new routes will be publicly accessible by default. There is no centralised enforcement point.
  ```python
  # __init__.py — register_blueprint adds routes with no default protection
  app.register_blueprint(main)
  ```
- **Remediation:** Define a `before_request` hook or Flask middleware that enforces a baseline access policy; new routes should explicitly opt out of protection, not opt in.

#### PASS: Token-based download access uses high-entropy UUID4
- **Evidence:** `backend/app/utils.py:5` — `uuid.uuid4().hex` uses Python's `os.urandom()` CSPRNG; token space is 2¹²², which is computationally infeasible to enumerate. This is the only access control mechanism in the application.

---

### ⚠️ C2 — Cryptography [Partial — High]

> Maps to: OWASP A04:2025 | STRIDE: Information Disclosure, Tampering
> Threat model ref: T-008 (Risk 8)

**What was checked:** `nginx/nginx.conf`, `docker-compose.yml`, `backend/app/config.py`, `backend/app/utils.py`, `.env.example`.

#### GAP: No TLS — all traffic transmitted in cleartext
- **Files:** `nginx/nginx.conf:1`, `docker-compose.yml:4`
- **Severity:** High
- **Detail:** Nginx listens on port 80 only; `docker-compose.yml` exposes `8080:80`. There is no HTTPS configuration, no TLS termination, and no HTTP→HTTPS redirect. File content, download tokens, and file metadata all travel in cleartext over the network.
  ```nginx
  # nginx.conf:1
  server {
      listen 80;
  ```
  ```yaml
  # docker-compose.yml:4
  ports:
    - "8080:80"
  ```
- **Remediation:** Add TLS termination at Nginx (Let's Encrypt / certbot or operator-provided certificate). Add `listen 443 ssl;`, configure `ssl_certificate` and `ssl_key`, and add an HTTP→HTTPS redirect block.

#### GAP: SQLite database not encrypted at rest
- **File:** `backend/app/config.py:6` (`DATABASE_PATH = /var/filedrop/db/filedrop.db`)
- **Severity:** Medium
- **Detail:** The database is a plaintext SQLite file stored on a Docker volume. Anyone with Docker host access can read all metadata (filenames, content types, tokens) without going through the application.
- **Remediation:** For low-sensitivity deployments, this is an accepted risk (host access required). For higher-sensitivity use, consider SQLCipher or encrypting the volume at the OS level.

#### PASS: No secrets in source code
- **Evidence:** `backend/app/config.py:5–8` — all configuration uses `os.environ.get()`. `.env.example` contains only placeholder documentation with no real values. No trufflehog findings.

#### PASS: Token generation uses CSPRNG
- **Evidence:** `backend/app/utils.py:5` — `uuid.uuid4()` calls `os.urandom()` internally. Cryptographically appropriate for generating unguessable tokens.

---

### ⚠️ C3 — Input Validation [Partial — Critical]

> Maps to: OWASP A05:2025 | STRIDE: Tampering, Information Disclosure
> Threat model ref: T-003 (Risk 16), T-012 (Risk 16), T-005 (Risk 9)

**What was checked:** `backend/app/routes.py`, `backend/app/storage.py`, `backend/app/database.py`.

#### GAP: No validation of `original_filename` — stored and served verbatim
- **File:** `backend/app/routes.py:22`
- **Severity:** High
- **Detail:** `original_filename = file.filename` stores the browser-supplied filename with no sanitisation, no length limit, no character filtering, and no path normalisation. This filename is later used in `send_file(..., download_name=record.original_filename)` which sets the `Content-Disposition` header. Filenames containing `\r\n` could theoretically inject response headers; filenames with path separators could confuse downstream systems.
  ```python
  # routes.py:22 — no sanitisation
  original_filename = file.filename
  ```
- **Remediation:**
  ```python
  from werkzeug.utils import secure_filename
  import os
  original_filename = secure_filename(file.filename)[:255]
  if not original_filename:
      return jsonify({"error": "Invalid filename"}), 400
  ```

#### GAP: Client-controlled `content_type` stored and used verbatim — enables stored XSS
- **File:** `backend/app/routes.py:23`
- **Severity:** Critical
- **Detail:** `content_type = file.content_type or "application/octet-stream"` trusts the HTTP `Content-Type` header supplied by the client. An attacker uploads an HTML file with `Content-Type: text/html`; the server stores and later serves it with that type. Anyone who opens the download URL in a browser receives and executes the attacker's HTML/JavaScript on the application domain — a stored Cross-Site Scripting attack.
  ```python
  # routes.py:23 — trusts client-supplied MIME type
  content_type = file.content_type or "application/octet-stream"
  ```
  ```python
  # routes.py:53–56 — serves stored MIME type verbatim
  return send_file(
      str(file_path),
      mimetype=record.content_type or "application/octet-stream",
      ...
  )
  ```
- **Remediation:** Detect the actual MIME type from the file's magic bytes using `python-magic`, and override the stored type for active content categories:
  ```python
  import magic
  detected_type = magic.from_buffer(file.read(2048), mime=True)
  file.seek(0)
  FORCE_DOWNLOAD_TYPES = {"text/html", "application/javascript",
                           "image/svg+xml", "text/xml"}
  content_type = detected_type if detected_type not in FORCE_DOWNLOAD_TYPES \
                 else "application/octet-stream"
  ```

#### GAP: No file size validation
- **File:** `backend/app/config.py:8`, `backend/app/storage.py:10`
- **Severity:** Critical
- **Detail:** `MAX_CONTENT_LENGTH = None` in config, and `file_storage.save(str(dest))` in storage.py writes the entire stream to disk without any size check. Combined with `client_max_body_size 0` in nginx.conf, this means a single request can exhaust all available disk space.
  ```python
  # config.py:8 — explicitly no limit
  MAX_CONTENT_LENGTH = None
  ```
- **Remediation:** Set `MAX_CONTENT_LENGTH = int(os.environ.get("MAX_FILE_SIZE_BYTES", 100 * 1024 * 1024))` and enforce matching `client_max_body_size` in Nginx.

#### PASS: All SQL queries use parameterised statements
- **Evidence:** `backend/app/database.py:25–33` — both `INSERT` and `SELECT` statements use `?` placeholders with the sqlite3 module. No raw string concatenation in any database query.
  ```python
  # database.py:29 — parameterised
  db.execute(
      "INSERT INTO files (token, ...) VALUES (?, ?, ?, ?, ?)",
      (token, original_filename, stored_filename, content_type, file_size),
  )
  # routes.py:43 — parameterised
  row = db.execute("SELECT * FROM files WHERE token = ?", (token,)).fetchone()
  ```

#### PASS: Stored filenames use UUID4 (not user input)
- **Evidence:** `backend/app/storage.py:8–9` — `stored_filename = uuid.uuid4().hex`. The filename used for actual disk storage is not user-controlled, preventing path traversal against the storage layer.

---

### ⚠️ C4 — Secure Design [Fail — Critical]

> Maps to: OWASP A06:2025 | STRIDE: All categories
> Threat model ref: T-001 (Risk 20), T-002 (Risk 20), T-019 (Risk 12)

**What was checked:** Overall architecture — `nginx/nginx.conf`, `docker-compose.yml`, `backend/app/config.py`, `backend/app/__init__.py`, `backend/Dockerfile`.

#### GAP: Insecure-by-design resource limits — no upload size cap, no rate limiting
- **Files:** `backend/app/config.py:8`, `nginx/nginx.conf:6`, absence of rate limiting in `nginx.conf`
- **Severity:** Critical
- **Detail:** The design of the application has no resource consumption controls at any layer. `MAX_CONTENT_LENGTH = None` and `client_max_body_size 0` are both deliberate settings (comments in nginx.conf confirm "No upload size limit"). There is no `limit_req_zone` in nginx.conf and no rate-limiting middleware in Flask. This is an insecure-by-design choice that enables trivial DoS and storage exhaustion by any anonymous actor.

#### GAP: `proxy_request_buffering off` with minimal worker count enables slow-upload DoS
- **Files:** `nginx/nginx.conf:26`, `backend/Dockerfile:13`
- **Severity:** High
- **Detail:** With request buffering disabled, slow connections hold a gunicorn worker open for the full 300-second timeout. With the default `WORKERS=2`, two simultaneous slow uploads take the entire service offline. This is a direct consequence of an architectural choice made without accounting for the attack scenario.
  ```nginx
  # nginx.conf:26
  proxy_request_buffering off;
  ```
  ```dockerfile
  # Dockerfile:13
  CMD ["sh", "-c", "gunicorn --workers ${WORKERS:-2} ..."]
  ```

#### GAP: No trust boundary enforcement in code
- **Files:** All routes in `backend/app/routes.py`
- **Severity:** High
- **Detail:** The application has no code that enforces any trust boundary. All user input is consumed without challenge. There is no middleware layer separating untrusted input from trusted processing. New routes added to the blueprint are public by default.

#### PASS: Internal network isolation via Docker
- **Evidence:** `docker-compose.yml:9` — backend is not port-exposed to the host; only Nginx is. The backend Flask service is only reachable via the `filedrop_net` bridge network, providing network-level isolation for internal traffic.

---

### ⚠️ C5 — Secure Defaults [Fail — High]

> Maps to: OWASP A02:2025 | STRIDE: Information Disclosure
> Threat model ref: T-009 (Risk 8), T-021 (Risk 6)

**What was checked:** `nginx/nginx.conf`, `backend/app/config.py`, `backend/app/__init__.py`, both Dockerfiles.

#### GAP: `MAX_CONTENT_LENGTH = None` — insecure as shipped
- **File:** `backend/app/config.py:8`
- **Severity:** Critical
- **Detail:** The default configuration ships with no file size limit. An operator deploying this application without reading the documentation gets an unsafe system. Secure defaults require that protection is on unless explicitly disabled.

#### GAP: No security headers in Nginx or Flask
- **File:** `nginx/nginx.conf`
- **Severity:** High
- **Detail:** Neither the Nginx configuration nor the Flask application sets any HTTP security headers. Missing headers include: `X-Content-Type-Options: nosniff`, `X-Frame-Options`, `Content-Security-Policy`, `Strict-Transport-Security`, `Referrer-Policy`. The absence of `X-Content-Type-Options: nosniff` makes MIME sniffing attacks more effective and compounds the client-controlled Content-Type issue in C3.
  ```nginx
  # nginx.conf — no add_header directives anywhere
  ```

#### GAP: Both Docker containers run as root by default
- **Files:** `backend/Dockerfile`, `nginx/Dockerfile`
- **Severity:** High
- **Detail:** Neither Dockerfile includes a `USER` directive. Container processes run as root (UID 0). If either application is compromised, the attacker has root within the container, significantly increasing the blast radius of any exploit.

#### PASS: No hardcoded secrets or credentials
- **Evidence:** `backend/app/config.py:5–7` — all sensitive configuration uses `os.environ.get()`. Trufflehog found zero secrets.

#### PASS: Production deployment uses Gunicorn (no Werkzeug debug)
- **Evidence:** `backend/Dockerfile:13` — CMD runs gunicorn, which disables Werkzeug's interactive debugger and reloader. Debug mode cannot be accidentally enabled in the standard Docker deployment.

---

### C6 — Component Security [Partial — Medium]

> Maps to: OWASP A03:2025 | STRIDE: Tampering, DoS
> Threat model ref: T-018 (Risk 3)

**What was checked:** `backend/requirements.txt`, SCA findings from `security-audit/security-scan-report.md`.

#### GAP: Vulnerable dependency versions in use
- **File:** `backend/requirements.txt`
- **Severity:** Medium
- **Detail:** Trivy SCA identified five CVEs across two packages:
  - `werkzeug==3.1.3` — CVE-2025-66221 (Medium), CVE-2026-21860 (Medium), CVE-2026-27199 (Medium) — all `safe_join()` path traversal on Windows; fixed in werkzeug 3.1.6. Low practical risk on Linux Docker, but represents an unpatched supply chain gap.
  - `flask==3.1.0` — CVE-2025-47278 (Low), CVE-2026-27205 (Low) — session-related; no practical impact since this app does not use Flask sessions.
  
  Fix: `werkzeug>=3.1.6` (one version update resolves all three Medium CVEs).

#### GAP: No automated SCA in CI/CD
- **Severity:** Low
- **Detail:** No CI/CD pipeline or SCA integration is visible in the repository. Vulnerable dependencies will not be detected automatically on future updates.
- **Remediation:** Add `pip-audit` or integrate with Dependabot/Snyk. A minimal GitHub Actions workflow:
  ```yaml
  - name: Audit dependencies
    run: pip install pip-audit && pip-audit -r requirements.txt
  ```

#### PASS: All dependencies pinned to exact versions
- **Evidence:** `backend/requirements.txt` — `flask==3.1.0`, `gunicorn==23.0.0`, `werkzeug==3.1.3`. No floating ranges.

#### PASS: Minimal dependency footprint
- **Evidence:** `backend/requirements.txt` — only 3 direct dependencies. Small attack surface from the supply chain perspective.

---

### ⚠️ C7 — Digital Identity [Fail — High]

> Maps to: OWASP A07:2025 | STRIDE: Spoofing, Repudiation
> Threat model ref: T-017 (Risk 9), T-011 (Risk 15)

**What was checked:** `backend/app/utils.py`, `backend/app/routes.py`, `backend/app/database.py` (schema), `backend/app/__init__.py`.

#### GAP: No identity system — no authentication, no user accounts, no sessions
- **Files:** All route handlers in `routes.py`
- **Severity:** High
- **Detail:** FileDrop has no concept of user identity. There are no user accounts, no login flow, no sessions, no JWTs, and no API keys. The sole access control primitive is a download token (UUID4 hex), which is treated as a capability. This is an intentional design choice for anonymous file sharing, but it means there is no accountability, no revocation, and no ability to limit what any individual uploads.

#### GAP: Download tokens never expire and cannot be revoked
- **Files:** `backend/app/database.py:24–36` (schema), `backend/app/routes.py:40–58`
- **Severity:** High
- **Detail:** The `files` table has no `expires_at` column. Once a download URL is shared, access is permanent. There is no endpoint to delete or revoke a file. A user who inadvertently shares a sensitive file has no recourse.
  ```sql
  -- database.py:25–36 — no expiry column
  CREATE TABLE IF NOT EXISTS files (
      id               INTEGER  PRIMARY KEY AUTOINCREMENT,
      token            TEXT     UNIQUE NOT NULL,
      ...
      uploaded_at      DATETIME DEFAULT CURRENT_TIMESTAMP
      -- missing: expires_at, owner_token, is_deleted
  )
  ```
- **Remediation:** Add `expires_at DATETIME` and `owner_token TEXT` columns. Generate a separate owner token (also UUID4) returned at upload time, which allows the uploader to delete their file. Run a periodic cleanup job for expired entries.

#### PASS: Token generation is cryptographically sound
- **Evidence:** `backend/app/utils.py:4–5` — `uuid.uuid4().hex` generates 128-bit random tokens using the OS CSPRNG. Token entropy (≥122 bits effective) exceeds the NIST 800-63b ≥128-bit session identifier requirement.

---

### ⚠️ C8 — Browser Security [Fail — High]

> Maps to: OWASP A05:2025 | STRIDE: Tampering, Information Disclosure
> Threat model ref: T-012 (Risk 16)

**What was checked:** `nginx/nginx.conf`, `nginx/static/index.html`, Flask response headers (no middleware configured in `__init__.py`).

#### GAP: Zero security headers in Nginx configuration
- **File:** `nginx/nginx.conf`
- **Severity:** High
- **Detail:** The Nginx configuration contains no `add_header` directives of any kind. Every HTTP response from the application is missing all standard security headers. This is a complete absence, not a misconfiguration.

  Missing headers:
  | Header | Impact of Absence |
  |---|---|
  | `X-Content-Type-Options: nosniff` | Browser MIME-sniffs responses — combined with client-controlled Content-Type, enables XSS |
  | `X-Frame-Options: DENY` | Application can be framed for clickjacking attacks |
  | `Content-Security-Policy` | No restriction on script sources — XSS payload has full execution capability |
  | `Strict-Transport-Security` | No HTTPS enforcement — cleartext downgrade possible |
  | `Referrer-Policy` | Referrer headers leak navigation context |

- **Remediation:** Add to `nginx.conf` (inside the `server` block):
  ```nginx
  add_header X-Content-Type-Options "nosniff" always;
  add_header X-Frame-Options "DENY" always;
  add_header Referrer-Policy "strict-origin-when-cross-origin" always;
  add_header Content-Security-Policy "default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'" always;
  # Add HSTS only after TLS is configured:
  # add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
  ```

#### GAP: Download endpoint serves files with unvalidated `content_type` — no `nosniff`
- **File:** `backend/app/routes.py:53–56`, `nginx/nginx.conf`
- **Severity:** Critical (this combines C3 and C8 gaps)
- **Detail:** The download response sets `Content-Type` to whatever the attacker uploaded. Without `X-Content-Type-Options: nosniff`, browsers that receive `Content-Type: text/html` will render the response as HTML in a new tab. This enables a stored XSS attack rooted on the application domain. The attack chain is: upload HTML file with crafted Content-Type → share download URL → victim opens URL → JavaScript executes on application origin.

#### GAP: No Content-Security-Policy on static frontend
- **File:** `nginx/static/index.html`
- **Severity:** Medium
- **Detail:** The HTML frontend has no `<meta http-equiv="Content-Security-Policy">` tag and the server sends no CSP header. The inline JavaScript in `index.html` would require `unsafe-inline` in a CSP, which weakens the policy. The inline script should be extracted to a separate `.js` file to allow a proper CSP.

---

### C9 — Logging & Monitoring [Fail — Medium]

> Maps to: OWASP A09:2025 | STRIDE: Repudiation
> Threat model ref: T-006 (Risk 9)

**What was checked:** `backend/app/routes.py`, `backend/app/__init__.py`, `backend/app/database.py`, `backend/wsgi.py`.

#### GAP: No application-level logging anywhere
- **Files:** `backend/app/routes.py`, `backend/app/__init__.py`, `backend/app/database.py`
- **Severity:** High
- **Detail:** There is not a single `logging` call in the entire Flask application. No upload events are logged (file name, size, IP, token), no download events (token accessed, IP), no errors, and no validation failures. If the service is abused for malware distribution, there is no forensic trail. If the disk fills up, there is no log entry indicating when or why.
  ```python
  # routes.py — no import logging, no log calls anywhere
  # __init__.py — no logging.basicConfig() or structlog setup
  ```
- **Remediation:** Add structured logging with Python's `logging` module:
  ```python
  # __init__.py — add after app creation
  import logging
  logging.basicConfig(
      level=logging.INFO,
      format='{"time":"%(asctime)s","level":"%(levelname)s","event":"%(message)s","extra":%(name)s}'
  )
  # routes.py — add to upload handler
  import logging
  logger = logging.getLogger(__name__)
  logger.info("file.uploaded", extra={
      "token": token, "filename": original_filename,
      "size_bytes": file_size, "content_type": content_type,
      "source_ip": request.remote_addr
  })
  ```

#### GAP: Gunicorn access log not explicitly configured
- **File:** `backend/Dockerfile:13`
- **Severity:** Low
- **Detail:** The gunicorn command does not specify `--access-logfile` or `--error-logfile`. By default, gunicorn writes access logs to stdout (which Docker captures), but this is not explicitly confirmed. Without explicit configuration, a future change to gunicorn defaults could silently stop logging HTTP requests.
- **Remediation:** Add `--access-logfile -` (stdout) and `--error-logfile -` to the gunicorn command.

---

### C10 — SSRF Prevention [N/A]

The FileDrop application makes no outbound HTTP requests. No user-supplied URLs are fetched by the server. `BASE_URL` (`config.py:7`) is used only to construct string responses, not to initiate HTTP connections. SSRF is not applicable to this architecture.

---

## Priority Gaps (Threat Model Cross-Reference)

| Threat ID | Threat Scenario | Risk Score | Related Control | Control Rating | Gap |
|---|---|---|---|---|---|
| T-001 | Unbounded file upload size — storage exhaustion | 20 | C3, C4, C5 | Fail | `MAX_CONTENT_LENGTH=None` in `config.py:8`; `client_max_body_size 0` in `nginx.conf:6` |
| T-002 | No rate limiting — request flood DoS | 20 | C4, C5 | Fail | No `limit_req_zone` in nginx.conf; no Flask middleware |
| T-012 | Client-controlled Content-Type → stored XSS | 16 | C3, C8 | Fail | `routes.py:23` trusts client MIME; no `nosniff` header; no CSP |
| T-011 | No authentication on upload | 15 | C1, C7 | Fail | Zero auth on `routes.py:13`; no identity system |
| T-019 | Slow upload exhausts gunicorn workers | 12 | C4 | Fail | `proxy_request_buffering off` + `WORKERS=2` |
| T-009 | Containers run as root | 8 | C5 | Fail | No `USER` in either Dockerfile |

---

## Scan Findings Cross-Reference

| Scan Finding | File | Control | Notes |
|---|---|---|---|
| backend/Dockerfile: no USER (semgrep DS-0002) | `backend/Dockerfile:13` | C5 — Secure Defaults | Confirmed in code review: no USER directive before CMD |
| nginx/Dockerfile: no USER (trivy DS-0002) | `nginx/Dockerfile` | C5 — Secure Defaults | Confirmed: nginx image ships `nginx` user but it is not used |
| werkzeug CVE-2025-66221 (trivy SCA) | `requirements.txt:3` | C6 — Component Security | Medium; Windows-only path traversal; fix: werkzeug>=3.1.6 |
| werkzeug CVE-2026-21860 (trivy SCA) | `requirements.txt:3` | C6 — Component Security | Medium; same root cause; same fix |
| werkzeug CVE-2026-27199 (trivy SCA) | `requirements.txt:3` | C6 — Component Security | Medium; same root cause; same fix |
| flask CVE-2025-47278 (trivy SCA) | `requirements.txt:1` | C6 — Component Security | Low; no Flask sessions used; negligible practical impact |
| flask CVE-2026-27205 (trivy SCA) | `requirements.txt:1` | C6 — Component Security | Low; same |
| Dockerfile HEALTHCHECK missing | Both Dockerfiles | C5 | Operational gap; not a direct security control |

---

## Recommended Actions

### Critical (address immediately — these are directly exploitable)

1. **`backend/app/routes.py:23`** — Replace client-supplied `content_type` with server-detected MIME using `python-magic`; force `application/octet-stream` for active content types (C3, C8)
2. **`backend/app/config.py:8`** — Set `MAX_CONTENT_LENGTH` to a configurable maximum (e.g. 100 MB default); add matching `client_max_body_size` in nginx.conf (C3, C4, C5)
3. **`nginx/nginx.conf`** — Add Nginx rate limiting (`limit_req_zone`) on `/upload` (e.g. 5 req/min per IP) and `/download/` (e.g. 60 req/min per IP) (C4)

### High (address before exposing to untrusted users)

4. **`nginx/nginx.conf`** — Add all security headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Content-Security-Policy`, `Referrer-Policy` (C8)
5. **`backend/app/routes.py:22`** — Apply `werkzeug.utils.secure_filename()` to `original_filename` before storage; enforce max length of 255 chars (C3)
6. **`backend/Dockerfile`** — Add `RUN adduser --system appuser && USER appuser` before CMD (C5) — also add `USER nginx` to `nginx/Dockerfile`
7. **`nginx/nginx.conf`** — Configure TLS (Let's Encrypt or operator cert); add HSTS header after TLS enabled (C2)
8. **`backend/app/routes.py`** — Add structured logging for upload and download events (IP, token, filename, size) (C9)
9. **`backend/app/routes.py:13`** — Add an upload access control (API key or owner token) to prevent anonymous abuse (C1, C7)

### Medium (address within current sprint)

10. **`backend/requirements.txt:3`** — Upgrade `werkzeug==3.1.3` → `werkzeug>=3.1.6` to resolve all three Medium CVEs (C6)
11. **`backend/app/database.py`** — Add `expires_at` and `owner_token` columns; implement TTL-based file expiry (C7)
12. **`nginx/nginx.conf:26`** — Re-enable `proxy_request_buffering on` or reduce `proxy_read_timeout` to limit slow-upload exposure (C4)
13. **`nginx/static/index.html`** — Extract inline `<script>` to a separate `.js` file to enable a proper CSP without `unsafe-inline` (C8)
14. **`backend/Dockerfile:13`** — Add `--access-logfile - --error-logfile -` to gunicorn command (C9)

### Low / Best Practice

15. Add `pip-audit` or Dependabot for automated SCA on dependency updates (C6)
16. Add `HEALTHCHECK` instructions to both Dockerfiles for orchestration-level health monitoring
17. Upgrade `flask==3.1.0` to `>=3.1.3` for the two low-severity session CVEs (no practical impact given no session use)
18. Enable SQLite WAL mode (`PRAGMA journal_mode=WAL`) to reduce write contention under multiple gunicorn workers (C4)

---

_Generated by security-arch-review skill | OWASP Top 10 Proactive Controls 2024_
