# Security Policy & Threat Model — ToolForge

## 1. Overview & Trust Boundaries
ToolForge converts arbitrary, potentially hostile OpenAPI specifications into audited, hardened Model Context Protocol (MCP) servers. External OpenAPI specs, generated Python ASTs, and dynamic test executions are treated as **untrusted inputs**.

---

## 2. Protected Assets & Mitigations

| Asset | Sensitivity | Protection Mechanism |
|---|---|---|
| **Host System & Network** | Critical | SSRF protection: blocks loopback (`127.0.0.1`), link-local, and private RFC1918 IPs during spec download. |
| **Test Execution Stage** | Critical | Sandboxed execution: subprocess validation runs with memory caps, CPU time limits, and dropped network access. |
| **Generated MCP Code** | High | Security audit rules: forbids `eval()`, `exec()`, arbitrary shell invocation; secrets sourced exclusively from `os.environ`. |
| **Generated HTTP Clients** | High | Enforces request timeouts (10s), response body size caps (10 MB), application-layer host allowlists, and circuit breakers. Note: AWS Security Groups filter egress by IP/CIDR and port (Layer 4); hostname-based outbound restrictions are enforced at Layer 7 by the generated client or an egress proxy. |

---

## 3. Threat Model & Audit Verification

| Threat | Attack Vector | Defense Mechanism | Test Verification |
|---|---|---|---|
| **Server-Side Request Forgery (SSRF)** | Spec URL points to AWS metadata service `http://169.254.169.254/latest/meta-data`. | Host validation rejects all private/loopback addresses before socket creation; redirect limits enforced. | `tests/test_safe_fetch.py` |
| **Hostile OpenAPI Spec Fuzzing** | Deeply nested recursive `$ref` cycles designed to cause stack overflow / memory exhaustion. | Bounded `$ref` resolution depth (max depth: 15); circular reference detection raises `SpecRefError`. | `tests/test_ref_inlining.py` |
| **Malicious Code Injection in Generated Tools** | Spec description or path injects Python syntax to execute shell commands. | AST template synthesis (no raw string interpolation); `bandit` static analysis run on generated files. | `tests/test_auditor.py`<br>`tests/test_generated_runtime.py` |
| **Denial of Service via Heavy Generation Jobs** | Spammed generation requests exhaust CPU threads. | Bounded async worker pool (`toolforge serve`); per-user build rate limiting and status polling. | `tests/test_service.py` |

---

## 4. Vulnerability Reporting
Please report security issues to `security@toolforge.dev`.
