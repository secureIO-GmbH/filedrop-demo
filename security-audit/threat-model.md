# Threat Model — FileDrop

> Last updated: 2026-05-18 | Mode: Full | Version: 1

---

## 1. Application Overview

FileDrop is an anonymous file-sharing service. Any user can upload a file and receive a permanent, secret download token link; anyone with that link can retrieve the file. The application handles arbitrary file types of unbounded size with no authentication layer. It is deployed as two Docker containers (Nginx + Python/Flask) with a SQLite database and a shared Docker volume for file storage.

---

## 2. Actors

| Actor | Trust Level | Description |
|---|---|---|
| Anonymous User | None | Any internet-connected party; can upload and download files without authentication |
| Nginx Proxy | Low | Reverse proxy; terminates client connections and forwards to Flask backend |
| Flask Backend | Medium | Core application process; handles upload/download logic |
| Infrastructure Operator | High | Has shell/Docker access to the host machine |

---

## 3. Assets

| Asset | Type | Sensitivity | Notes |
|---|---|---|---|
| Uploaded file content | Data | Varies (potentially High) | User-uploaded data — could contain PII, confidential documents, credentials |
| Download tokens (UUID4 hex) | Data | Medium | 32-char hex token; knowledge grants permanent file access |
| File metadata (SQLite) | Data | Low–Medium | Original filename, content type, upload timestamp; filenames may contain PII |
| Upload endpoint availability | Functional | High | Core service function; no redundancy |
| Server storage (Docker volume) | Infrastructure | High | Unbounded growth; no quota or cleanup |

---

## 4. Data Flow Diagram

```mermaid
flowchart TD
    A[Browser / Client\nAnonymous] -->|HTTP:8080 - No TLS| B[Nginx\nReverse Proxy]
    B -->|Static files| A
    B -->|HTTP POST /upload\nHTTP internal| C[Flask App\ngunicorn:8000]
    B -->|HTTP GET /download/token| C
    C -->|SQL INSERT / SELECT\nParameterised| D[(SQLite DB\n/var/filedrop/db)]
    C -->|File write / read| E[File Storage\n/var/filedrop/uploads]

    style D fill:#f9f,stroke:#333
    style E fill:#f9f,stroke:#333
    style C fill:#bfb,stroke:#333
    style B fill:#bfb,stroke:#333
    style A fill:#bbf,stroke:#333
```

**Key observations:**
- No TLS anywhere — all traffic (including file content and tokens) is transmitted in cleartext
- Both Docker containers run as root (no `USER` directive in either Dockerfile)
- `client_max_body_size 0` and `MAX_CONTENT_LENGTH = None` — no upload size limit anywhere

---

## 5. Trust Boundaries

| Boundary | Controls Present | Gaps / Notes |
|---|---|---|
| Internet → Nginx | Docker port mapping (8080:80) | No TLS, no WAF, no rate limiting, no authentication |
| Nginx → Flask | Docker internal network (`filedrop_net`) | HTTP only, no mTLS, `proxy_request_buffering off` |
| Flask → SQLite | Local filesystem | Parameterised queries ✓; DB file not encrypted at rest |
| Flask → File Storage | Docker volume | Files stored as random UUID names; no content scanning |
| File Storage → Nginx | Volume mount `:ro` for nginx | Read-only mount for nginx — correct |

---

## 6. Threat Register

*Sorted by Risk Score descending. Score = Likelihood (1–5) × Impact (1–5).*

| ID | Component | STRIDE | Threat Scenario | L | I | Score | Sev | OWASP | CWE | Existing Controls | Status |
|----|-----------|--------|-----------------|---|---|-------|-----|-------|-----|-------------------|--------|
| T-001 | `/upload` endpoint | D | No file size limit — `MAX_CONTENT_LENGTH = None` (`config.py:8`) and `client_max_body_size 0` (`nginx.conf:6`) — any anonymous user can upload arbitrarily large files, exhausting disk and causing service unavailability | 5 | 4 | **20** | Critical | A06:2025, API4:2023 | CWE-400, CWE-770 | None | Open |
| T-002 | `/upload` endpoint | D | No rate limiting on any endpoint — neither Nginx nor Flask implements per-IP or per-session rate limits — trivial to flood upload endpoint and exhaust gunicorn workers or disk I/O | 5 | 4 | **20** | Critical | A06:2025, API4:2023 | CWE-770 | None | Open |
| T-012 | `/download/<token>` | T | `content_type` stored from `request.files["file"].content_type` (`routes.py:23`) — attacker can upload an HTML/JS file with `Content-Type: text/html` and the server will serve it as HTML; anyone who opens the download link in a browser executes attacker-controlled script on the application domain (stored XSS) | 4 | 4 | **16** | High | A05:2025, A06:2025 | CWE-434, CWE-79 | None | Open |
| T-003 | `/upload` endpoint | T | Same root cause as T-012: `content_type` and `original_filename` (`routes.py:22–23`) are stored directly from user input with no validation — malicious or misleading MIME types can bypass downstream consumers' safety assumptions | 4 | 4 | **16** | High | A05:2025, A06:2025 | CWE-434 | None | Open |
| T-011 | All endpoints | S/E | No authentication on any endpoint — `/upload` and `/download/<token>` are publicly accessible with no auth, CAPTCHA, or API key — enables unrestricted abuse, malware hosting, and storage exhaustion | 5 | 3 | **15** | High | A07:2025, API2:2023 | CWE-287 | None | Open |
| T-019 | Nginx → Gunicorn | D | `proxy_request_buffering off` (`nginx.conf:26`) with only 2 gunicorn workers (default `WORKERS=2`) — an attacker who initiates two simultaneous slow uploads (Slowloris-style) can tie up all workers for up to 300 s, making the upload service fully unavailable | 3 | 4 | **12** | High | A06:2025, A10:2025 | CWE-400 | None | Open |
| T-005 | `/download/<token>` | E | `original_filename` stored as-is from `file.filename` (`routes.py:22`) is passed to `send_file(..., download_name=record.original_filename)` — filenames containing path separators or special characters could cause header injection or unexpected client-side behaviour; Werkzeug does partial escaping but not full sanitisation | 3 | 3 | **9** | Medium | A05:2025 | CWE-22, CWE-79 | Werkzeug partial escaping | Open |
| T-006 | All routes | R | No application-level logging anywhere in the codebase — upload events, download events, errors, and IP addresses are not recorded — impossible to detect abuse, investigate incidents, or attribute actions | 3 | 3 | **9** | Medium | A09:2025 | CWE-778, CWE-223 | Nginx access log (if enabled) | Open |
| T-013 | SQLite DB | D | SQLite's single-writer model combined with multiple gunicorn workers — concurrent uploads can cause `database is locked` errors, causing failed uploads and service degradation without any compensating error handling or retry logic | 3 | 3 | **9** | Medium | A10:2025 | CWE-400 | None | Open |
| T-017 | Token system | S/I | Download tokens are permanent and non-revocable — once a token is shared there is no mechanism to expire or revoke access; no TTL, no deletion endpoint, no owner concept | 3 | 3 | **9** | Medium | A01:2025 | CWE-613 | UUID4 token entropy | Open |
| T-008 | All dataflows | I | Nginx listens on HTTP only (`nginx.conf:1`) with no TLS — all file content, tokens, and metadata are transmitted in cleartext; tokens can be intercepted and files downloaded by a network observer (pytm: DE01/DE03) | 2 | 4 | **8** | Medium | A04:2025 | CWE-319 | Internal network is Docker-bridged | Open |
| T-009 | backend/Dockerfile, nginx/Dockerfile | E | Both containers run as root — no `USER` directive in either Dockerfile — if an attacker achieves code execution in either container they have root access, enabling container escape or full data exfiltration | 2 | 4 | **8** | Medium | A02:2025 | CWE-269 | Container isolation | Open |
| T-020 | `/download/<token>` | I | Files are served to any bearer of the token with no authentication, access log, or expiry — sensitive files uploaded by one user can be permanently accessed by anyone who receives the token link | 2 | 3 | **6** | Medium | A01:2025 | CWE-284 | UUID4 128-bit token entropy | Open |
| T-021 | Flask App Server | I | No custom error handlers in routes.py — Flask's default error pages may expose framework version, internal paths, or DB error messages to clients; Werkzeug debug mode off in production (gunicorn) mitigates worst case (pytm: DS01 Excavation) | 3 | 2 | **6** | Medium | A10:2025, A02:2025 | CWE-209 | Gunicorn disables debug | Open |
| T-010 | SQLite DB | T/I | SQLite database stored as a plaintext file on a Docker volume — an operator or attacker with Docker host access can read all file metadata (filenames, content types, tokens) directly without going through the application | 2 | 2 | **4** | Low | A04:2025 | CWE-311 | Volume access requires host access | Open |
| T-015 | `/download/<token>` | T | `original_filename` passed to `download_name` in `send_file` — CRLF characters in a crafted filename could theoretically inject response headers; Werkzeug's RFC 5987 encoding provides partial mitigation | 2 | 2 | **4** | Low | A05:2025 | CWE-93 | Werkzeug RFC 5987 encoding | Open |
| T-016 | Flask App | I | Werkzeug debug mode — disabled in production via gunicorn; only a risk if the app is accidentally run with `flask run` without `FLASK_DEBUG=0` | 1 | 4 | **4** | Low | A02:2025 | CWE-489 | Gunicorn disables Werkzeug reloader | Open |
| T-004 | Token generation | S | `uuid.uuid4().hex` (`utils.py:5`) — UUID4 uses Python's `os.urandom()` CSPRNG; token space is 2¹²² — brute-force enumeration is computationally infeasible | 1 | 3 | **3** | Low | — | CWE-330 | Python CSPRNG (os.urandom) | Accepted Risk |
| T-014 | `/download/<token>` | I | Token enumeration — 404 responses for non-existent tokens vs. missing files are both 404; UUID4 token space (2¹²²) makes brute-force impractical | 1 | 3 | **3** | Low | — | CWE-284 | UUID4 entropy | Accepted Risk |
| T-018 | Werkzeug library | E | CVE-2025-66221/CVE-2026-21860/CVE-2026-27199 — Werkzeug `safe_join()` path traversal on Windows; application runs in Linux Docker containers and does not call `safe_join()` directly — no practical exposure | 1 | 3 | **3** | Low | A03:2025 | CWE-22 | Linux deployment | Open (monitor) |

---

## 7. High-Risk Remediations

### T-001: Unbounded File Upload Size (Risk: 20 — Critical)
**Files:** `backend/app/config.py:8`, `nginx/nginx.conf:6`
**Threat:** No upload size limit enables disk exhaustion by a single anonymous user.
**Remediation:**
- Set `MAX_CONTENT_LENGTH` in `config.py` (e.g., `100 * 1024 * 1024` for 100 MB) and make it configurable via an env var.
- Set `client_max_body_size 100m;` in `nginx.conf` to match.
- Implement per-user or per-IP total storage quota.
**Effort:** Low (30 minutes)
**OWASP:** A06:2025 — Insecure Design, API4:2023
**Status:** [ ] Open

---

### T-002: No Rate Limiting (Risk: 20 — Critical)
**Files:** `nginx/nginx.conf` (no `limit_req_zone`), Flask routes (no middleware)
**Threat:** Unauthenticated flood of requests can exhaust gunicorn workers, disk I/O, and SQLite write capacity.
**Remediation:**
- Add Nginx rate limiting:
  ```nginx
  limit_req_zone $binary_remote_addr zone=upload_limit:10m rate=5r/m;
  limit_req_zone $binary_remote_addr zone=download_limit:10m rate=30r/m;
  # Inside location /upload: limit_req zone=upload_limit burst=3 nodelay;
  # Inside location /download/: limit_req zone=download_limit burst=10 nodelay;
  ```
- Consider adding a storage quota per-IP (tracked in the DB) if anonymous use is maintained.
**Effort:** Low (1–2 hours)
**OWASP:** A06:2025, API4:2023
**Status:** [ ] Open

---

### T-012 / T-003: Client-Controlled Content-Type Enables Stored XSS (Risk: 16 — High)
**File:** `backend/app/routes.py:23`
**Threat:** Attacker sets `Content-Type: text/html` on upload; download link serves the file as HTML — executing attacker JavaScript on the application domain.
**Remediation:**
1. **Detect actual MIME type** server-side using `python-magic` (or `filetype`) rather than trusting the client's `Content-Type` header.
2. For the download endpoint, **force `Content-Disposition: attachment`** (already done via `as_attachment=True`) — but also force a safe content type for downloads if the detected type is active content (HTML, JS, SVG):
   ```python
   SAFE_PASSTHROUGH = {"image/jpeg", "image/png", "image/gif", "application/pdf", ...}
   if content_type not in SAFE_PASSTHROUGH:
       content_type = "application/octet-stream"
   ```
3. Add a `Content-Security-Policy: default-src 'none'` header to download responses.
**Effort:** Medium (2–4 hours)
**OWASP:** A05:2025, A06:2025
**Status:** [ ] Open

---

### T-011: No Authentication on Upload Endpoint (Risk: 15 — High)
**File:** `backend/app/routes.py:13–37` (no auth check)
**Threat:** Any anonymous user can upload arbitrary content with no barrier — malware hosting, CSAM, legal liability, storage abuse.
**Remediation (choose based on use case):**
- **Option A (minimal):** Add an API key check via `Authorization: Bearer <key>` header; key set via env var.
- **Option B (moderate):** Implement a simple upload token system or short-lived one-time tokens.
- **Option C (low-friction):** Add proof-of-work or CAPTCHA to the upload flow.
- At minimum: add `X-Upload-Source` validation or IP allowlist for trusted uploader IPs.
**Effort:** Medium (2–4 hours for option A)
**OWASP:** A07:2025, API2:2023
**Status:** [ ] Open

---

### T-019: Slow Upload Attack Exhausts All Workers (Risk: 12 — High)
**Files:** `nginx/nginx.conf:26` (`proxy_request_buffering off`), `backend/Dockerfile:13` (`--workers ${WORKERS:-2}`)
**Threat:** Two concurrent slow uploads pin both default gunicorn workers for 300 seconds.
**Remediation:**
- Re-enable request buffering (`proxy_request_buffering on`) so Nginx buffers the full request before forwarding to gunicorn — or combine with a lower `proxy_read_timeout`.
- Increase the default number of gunicorn workers: `WORKERS = max(4, 2 * cpu_count + 1)`.
- Add Nginx `client_body_timeout 30s;` to drop stalled connections.
**Effort:** Low (1 hour)
**OWASP:** A06:2025, A10:2025
**Status:** [ ] Open

---

## 8. Medium-Risk Summary

| ID | Threat | Remediation | Effort |
|----|--------|-------------|--------|
| T-005 | Filename injection in Content-Disposition | Sanitise `original_filename` — strip `\r\n`, path separators, and limit to 255 chars before storing | Low |
| T-006 | No audit logging | Add structured logging (upload/download events with IP, token, timestamp, file size) using Python `logging` + gunicorn `access-logfile` | Low |
| T-008 | No TLS — cleartext traffic | Add TLS termination at Nginx (Let's Encrypt / certbot); redirect HTTP → HTTPS | Medium |
| T-009 | Containers run as root | Add `USER` directive to both Dockerfiles (`appuser` for backend, `nginx` for nginx container) — scan finding DS-0002 | Low |
| T-013 | SQLite concurrency under multi-worker gunicorn | Enable WAL mode (`PRAGMA journal_mode=WAL`) on DB init; or migrate to PostgreSQL for production | Low (WAL), High (PostgreSQL) |
| T-017 | Permanent tokens, no expiry/revocation | Add `expires_at` column to `files` table; delete entries (and files) after TTL; add optional owner token for revocation | Medium |
| T-020 | Files accessible to any token bearer forever | Addressed by T-017 (TTL) and T-011 (auth) remediations | — |
| T-021 | Flask default error pages may disclose internals | Register custom error handlers in `__init__.py` that return generic JSON; suppress framework headers | Low |

---

## 9. Accepted / Low Risks

| ID | Threat | Rationale |
|----|--------|-----------|
| T-004 | Token brute-force | UUID4 uses Python CSPRNG (`os.urandom`); 2¹²² token space is computationally infeasible to enumerate |
| T-014 | Token enumeration via error timing | Same token space argument; both 404 paths return identical responses |
| T-015 | CRLF in download filename | Werkzeug uses RFC 5987 encoding for Content-Disposition filenames; residual risk very low |
| T-016 | Werkzeug debug mode | Gunicorn production deployment prevents activation; risk only in development |
| T-018 | Werkzeug CVEs (safe_join Windows) | Application runs exclusively in Linux Docker containers; Windows-specific path sequences are not exploitable |
| T-010 | SQLite plaintext at rest | Docker volume requires host access; metadata sensitivity is low (no passwords/PII stored by design) |

---

## 10. Security Scan Cross-Reference

Cross-referencing with `security-audit/security-scan-report.md`:

| Scan Finding | Severity | Maps to Threat |
|---|---|---|
| backend/Dockerfile: no USER (DS-0002, semgrep + trivy) | High | T-009 |
| nginx/Dockerfile: no USER (DS-0002, trivy) | High | T-009 |
| werkzeug CVE-2025-66221 (trivy SCA) | Medium | T-018 |
| werkzeug CVE-2026-21860 (trivy SCA) | Medium | T-018 |
| werkzeug CVE-2026-27199 (trivy SCA) | Medium | T-018 |
| flask CVE-2025-47278 (trivy SCA) | Low | Not modelled separately (no session use) |
| flask CVE-2026-27205 (trivy SCA) | Low | Not modelled separately (no session use) |
| Dockerfile HEALTHCHECK missing (trivy) | Low | Not a direct security threat; operational gap |

**Scan findings not yet in threat register (manual additions from scan report):**
- Unlimited file size and no authentication were flagged as "additional observations" in the scan report — these are the Critical threats T-001, T-002, and T-011 above, confirming both tools identified the same root issues.

---

_Generated by threat-model skill_
_Frameworks applied: STRIDE, OWASP Top 10 (2025), OWASP API Security Top 10 (2023), pytm threat library_
