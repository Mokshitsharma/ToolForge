# ToolForge on 140 real APIs it had not seen

## Plan, written before the first run

**Targets (fixed).** At least 85% of final specs produce a server that starts and lists its tools. At least 75% of
live calls pass.

**Data.** [APIs.guru openapi-directory](https://github.com/APIs-guru/openapi-directory), pinned commit, drawn with seed
20261230 by `scripts/real_data_eval.py sample`; the list and file hashes are in `benchmarks/real_data/sample.json`.

- Every provider whose API this repository already used is left out completely.
- One random API per provider, latest version. So dev and final never share a provider, and Azure, AWS and Google (a third
  of the directory) count once each.
- Equal shares of six groups: Swagger 2.0 or OpenAPI 3.x, times up to 10, 11 to 50, or more than 50 operations.
- 40 dev, 100 final. Problems are fixed using dev only. Final runs once.

**Mode.** Offline heuristic designer, no LLM, 12 tools per server (the CLI default).

**A server passes** if the normal pipeline builds it and an MCP client can start it over stdio and list exactly the planned tools
(at least one).

**Live calls** go through the tools of the generated server.

- GET only, no key: the operation asks for no login, and either says so or the spec describes no login at all. Required inputs
  that look like credentials and paths that look like they change data rule a tool out.
- Added before the first live call: where a spec describes no login, a tool is also ruled out if the text, a parameter or a
  documented 401/403 response shows that a key is needed.
- Inputs come only from the spec's own examples, defaults and enums. A tool with a required input the spec gives no value for is not
  called, because a made-up id tests nothing. The number skipped is reported.
- The first 5 such tools per API. A guard inside the server process refuses other methods, allows 5 requests per API
  (redirects count) and spaces them one second apart. Retries are off.

**A call passes** if the tool returns no error and the answer has the type the spec promises, with at least one promised field.
An HTML page where data was promised fails.

**A dead API** is one where no call got through: no connection, HTTP 5xx, 404/410 or a web page instead of data, on every
call, at the address the spec gives. The pass rate is reported with and without dead APIs. The live target counts as met only
if the rate without dead APIs is at least 75%; the rate with them is shown next to it.
