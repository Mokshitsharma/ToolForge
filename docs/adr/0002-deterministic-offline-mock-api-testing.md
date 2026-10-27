# ADR 0002: Deterministic Offline Mock API Testing

## Status
Accepted

## Context
Testing generated MCP servers against live public APIs introduces network flakiness, rate limiting, and broken builds in air-gapped CI environments.

## Decision
All OpenAPI fixture tests must run against an ephemeral local mock server synthesized directly from the spec's `example` payloads and JSON schemas. Network calls outside `localhost` are strictly prohibited during automated test execution.
