# ToolForge: research notes

Detailed results, scope and next steps. The overview is in the [README](../README.md).

## Limitations

- Supports OpenAPI 3.x. For Swagger 2.0, convert first (e.g. with `swagger2openapi`).
- Auth: API key (header or query) and bearer tokens. OAuth flows are not generated.
- The tester runs tools in a separate process with timeouts, not a network sandbox. Use
  `--allow-writes` only against sandbox or test APIs.
- Only JSON request bodies become tool parameters. Write tools for APIs that take form-encoded
  bodies (all of Stripe's) are generated without their body fields.
- The audit is rule-based. Reworded or spaced-out instructions, HTML-entity or ROT13 text, `getattr` chains, code loaded
  from a file, and deletes described only in the request body still get through.
