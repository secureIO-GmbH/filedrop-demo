# Security Audit Summary

**Date:** 2026-05-18
**Mode:** Full
**Overall Posture:** 🔴 At Risk

---

## Findings at a Glance

| Source | Critical | High | Medium | Low |
|---|---|---|---|---|
| Security Scan (SAST + Secrets + SCA + IaC) | 0 | 2 | 3 | 4 |
| Threat Model (STRIDE) | 2 | 4 | 8 | 6 |
| Security Review (OWASP Controls) | 3 | 5 | 3 | 2 |
| **Total unique** | **3** | **7** | **9** | **8** |

_Totals deduplicated: scan IaC findings (root containers) folded into threat model T-009 and review C5. Scan SCA findings folded into threat model T-018 and review C6. The stored-XSS and storage-exhaustion issues appear across all three assessments and are counted once each at their highest-reported severity._

---

## Cross-Cutting Issues

Issues corroborated by more than one assessment — highest confidence, highest priority.

### 🔴 Storage Exhaustion via Unbounded Upload — Confirmed by threat model + review

- **Threat model:** T-001 (Risk 20 — Critical): `MAX_CONTENT_LENGTH = None` (`config.py:8`), `client_max_body_size 0` (`nginx.conf:6`)
- **Review:** C3 — Fail (Critical gap), C4 — Fail (Critical gap), C5 — Fail: insecure-by-default shipping configuration
- **Remediation:** Set `MAX_CONTENT_LENGTH` env var (default 100 MB); match in Nginx `client_max_body_size`; add per-IP upload quota

---

### 🔴 Stored XSS via Client-Controlled Content-Type — Confirmed by scan + threat model + review

- **Scan:** Additional observation in `security-scan-report.md` — client-controlled `content_type` noted
- **Threat model:** T-012 (Risk 16 — High): `routes.py:23` trusts `file.content_type` from HTTP header; attacker uploads HTML with `Content-Type: text/html`; download URL executes attacker JavaScript in browser on the application domain
- **Review:** C3 — Fail (Critical gap): no MIME validation; C8 — Fail (Critical): no `X-Content-Type-Options: nosniff`, no CSP
- **Remediation:** Detect MIME from file magic bytes (python-magic); force `application/octet-stream` for active content types; add `X-Content-Type-Options: nosniff` and CSP headers in nginx.conf

---

### 🔴 No Rate Limiting — Request Flood DoS — Confirmed by threat model + review

- **Threat model:** T-002 (Risk 20 — Critical): no `limit_req_zone` in nginx.conf, no Flask middleware
- **Threat model:** T-019 (Risk 12 — High): `proxy_request_buffering off` + default 2 gunicorn workers → 2 slow uploads exhaust entire service
- **Review:** C4 — Fail (Critical): no resource consumption controls at any layer
- **Remediation:** Add Nginx `limit_req_zone` (5 req/min per IP on `/upload`); increase `WORKERS`; add `client_body_timeout 30s`

---

### 🟠 No Authentication on Upload — Confirmed by threat model + review

- **Threat model:** T-011 (Risk 15 — High): zero auth on `/upload` endpoint (`routes.py:13`); enables malware hosting, CSAM, legal liability
- **Review:** C1 — Fail (Critical), C7 — Fail (High): no identity system, no deny-by-default
- **Remediation:** Add API key authentication on `/upload` at minimum (env-var-backed bearer token); consider CAPTCHA or proof-of-work for public deployments

---

### 🟠 Containers Run as Root — Confirmed by scan + threat model + review

- **Scan:** `backend/Dockerfile:13` and `nginx/Dockerfile` — High (DS-0002, semgrep + trivy IaC)
- **Threat model:** T-009 (Risk 8 — Medium): root container = full container access if application is compromised
- **Review:** C5 — Fail (High): insecure default; both Dockerfiles missing `USER` directive
- **Remediation:** Add `RUN adduser --system appuser && USER appuser` to backend Dockerfile; add `USER nginx` to nginx Dockerfile

---

### 🟠 No Security Headers — Confirmed by threat model + review

- **Threat model:** T-012 (Risk 16 — High): absence of `X-Content-Type-Options` amplifies stored XSS; T-008 (Risk 8 — Medium): no HSTS
- **Review:** C8 — Fail (High): zero `add_header` directives in nginx.conf; no CSP, no HSTS, no X-Frame-Options, no nosniff
- **Remediation:** Add full header suite to nginx.conf server block (5 headers, <30 min effort)

---

### 🟠 No Application Logging — Confirmed by threat model + review

- **Threat model:** T-006 (Risk 9 — Medium): no audit trail for uploads, downloads, or errors
- **Review:** C9 — Fail (High): not a single `logging` call in the Flask application
- **Remediation:** Add structured JSON logging for upload/download events including source IP, token, filename, and file size

---

## Top Priorities

Ordered by risk. Address before deploying to any untrusted network.

### Critical

1. `backend/app/routes.py:23` — Client-controlled `content_type` stored and served verbatim enables stored XSS on the application domain. Any anonymous user can plant and share a JavaScript payload. _(Source: all three assessments — T-012 Risk 16, C3/C8 Fail)_
2. `backend/app/config.py:8` + `nginx/nginx.conf:6` — Unlimited upload size (`MAX_CONTENT_LENGTH=None`, `client_max_body_size 0`) enables storage exhaustion by a single anonymous user. _(Source: T-001 Risk 20, C3/C4/C5 Fail)_
3. `nginx/nginx.conf` (missing) — No rate limiting of any kind. Trivial to flood the upload endpoint and exhaust the default 2-worker gunicorn process pool. _(Source: T-002 Risk 20, T-019 Risk 12, C4 Fail)_

### High

4. `backend/app/routes.py:13` — No authentication on the upload endpoint. Any internet user can upload content of any kind with no barrier. Add bearer token auth via env var as a minimum. _(Source: T-011 Risk 15, C1 Fail)_
5. `nginx/nginx.conf` — Zero security headers. Add `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, CSP, and `Referrer-Policy` in under 30 minutes. _(Source: T-012 Risk 16, C8 Fail)_
6. `backend/Dockerfile` + `nginx/Dockerfile` — Both containers run as root. Add non-root `USER` directives to reduce blast radius of any compromise. _(Source: Scan DS-0002 High, T-009 Risk 8, C5 High)_
7. `nginx/nginx.conf` + `docker-compose.yml` — No TLS. All tokens and file content transmitted in cleartext. Configure HTTPS termination. _(Source: T-008 Risk 8, C2 High)_

### Medium

- Token expiry and revocation not implemented — `files` table has no `expires_at` column; uploaded files are permanently accessible. Add TTL column and cleanup job. _(T-017, C7)_
- No application-level logging — zero forensic capability if the service is abused. Add structured logging in `routes.py`. _(T-006, C9)_
- Werkzeug 3.1.3 has three Medium CVEs (all safe_join, Linux-only low risk) — upgrade to `werkzeug>=3.1.6`. _(T-018, C6)_
- SQLite with `proxy_request_buffering off` and 2 workers creates slow-upload DoS surface — re-enable buffering or raise worker count. _(T-019)_
- `original_filename` not sanitised before storage — apply `werkzeug.utils.secure_filename()`. _(T-005, C3)_

---

## Sub-Report Index

| Report | Saved At | Top Finding |
|---|---|---|
| Security Scan | `security-audit/security-scan-report.md` | 2 High: both Docker containers run as root (DS-0002); 3 Medium Werkzeug CVEs |
| Threat Model | `security-audit/threat-model.md` | T-001/T-002 (Risk 20 Critical): unbounded uploads + no rate limiting enable trivial DoS |
| Security Review | `security-audit/security-arch-review-report.md` | C3/C4/C8 Fail (Critical): stored XSS via client-controlled Content-Type; insecure-by-default configuration |

---

_Generated by security-audit orchestrator_
_Sub-skills: security-scan · threat-model · security-arch-review_
