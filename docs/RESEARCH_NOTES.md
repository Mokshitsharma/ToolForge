# ToolForge: research notes

Detailed results, scope and next steps. The overview is in the [README](../README.md).

## Limitations

- Supports OpenAPI 3.x and Swagger 2.0.
- Auth: API key (header or query) and bearer tokens. OAuth flows are not generated.
- The tester runs tools in a separate process with timeouts, not a network sandbox. Use
  `--allow-writes` only against sandbox or test APIs.
- JSON and form-encoded request bodies become tool parameters. In the 18 cached specs, 308 endpoints take a form body
  (Stripe 212, Slack 91, Listen Notes 3, httpbin 2). Multipart bodies and file uploads are left out. The benchmark results in the README
  were measured before form bodies were read; the offline designer picks the same tools with and without them.
- The audit is rule-based. Reworded or spaced-out instructions, HTML-entity or ROT13 text, `getattr` chains, code loaded
  from a file, and deletes described only in the request body still get through.
