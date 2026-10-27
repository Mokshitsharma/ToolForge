# ADR 0001: Sandboxed Subprocess Isolation for Generated Server Verification

## Status
Accepted

## Context
Validating generated MCP servers requires executing newly synthesized Python code and asserting standard stdio JSON-RPC protocol compliance. Running untrusted generated code in the main application process exposes the host server to memory corruption, infinite loops, and environment tampering.

## Decision
Execute generated MCP servers inside a constrained subprocess with dropped privileges, 30s execution timeouts, and resource memory bounds. Communication occurs strictly over pipes using the Model Context Protocol stdio transport.
