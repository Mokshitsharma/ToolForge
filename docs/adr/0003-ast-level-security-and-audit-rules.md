# ADR 0003: AST-Level Security and Audit Rule Enforcement

## Status
Accepted

## Context
Generated code must adhere to strict enterprise security standards before being deployed into customer agent environments.

## Decision
Run an automated static AST auditor on every generated Python file before packaging:
- Forbid `eval()`, `exec()`, `compile()`, and `__import__`.
- Disallow hardcoded authentication tokens, API keys, or passwords.
- Verify presence of explicit request timeouts on all HTTP client calls.
- Enforce standard response body size limits (10 MB).
Any violation triggers an immediate compile failure and returns an audit scorecard detailing the flagged line.
