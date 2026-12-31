# ToolForge on 140 real APIs it had not seen

Run on 30 December 2026. **Mode: offline heuristic designer, no LLM.** No LLM key was available in the session, so this says nothing
about the LLM designer.

## Result

| Target | Result on the 100 final specs | 95% interval | Verdict |
|---|---|---|---|
| At least 85% of servers start and list their tools | **99 of 100 (99%)** | 94.6% to 100% | **Pass** |
| At least 75% of live calls pass, dead APIs left out | **12 of 23 (52.2%)**, 7 APIs | 30.6% to 73.2% | **Fail** |
| The same, dead APIs included | 12 of 51 (23.5%), 17 APIs | 12.8% to 37.5% | Fail |

Calls to one API tend to pass or fail together. Resampling whole APIs gives wider intervals: 18.8% to 89.5% without dead APIs, 5.1% to
45.5% with them. The live sample is small.

**ToolForge caused 1 of the 11 failures on live APIs.** All 51 first requests went to the address and inputs the spec describes. With
that one failure fixed the rate would be 13 of 23 (56.5%), so no ToolForge change could have reached 75% on these calls.

### Read these numbers with care

- **"Starts" is not "works".** 12 of the 99 servers have no API address, because the spec gives none. They list tools but every call fails
  until someone sets the address. Servers that start *and* have an address: 87 of 100 (79% to 93%, exact interval).
- **"Dead" follows the rule fixed beforehand, and three cases are doubtful.** dev.to is up, but the spec's address is wrong
  (`/api/api/...`). stats.nba.com timed out, which may be blocking of scripts. api.swaggerhub.com answered, then redirected to plain HTTP,
  which this machine cannot send. Counting all three as alive gives 12 of 33 (36.4%, 20.4% to 54.9%).
- **Four calls needed a login the spec does not mention** (401). Leaving them out gives 12 of 19 (63.2%, 38.4% to 83.7%). Still a miss.
- **One pass is weak:** an EPA call returned the promised field, but with a "too many rows" message in it.
- **One spec per provider.** Azure, AWS and Google are a third of the directory and count once each at most.

### Servers by group

| Group | Final | Dev |
|---|---|---|
| Swagger 2.0, up to 10 operations | 16/16 | 7/7 |
| Swagger 2.0, 11 to 50 | 17/17 | 7/7 |
| Swagger 2.0, over 50 | 17/17 | 7/7 |
| OpenAPI 3.x, up to 10 | 16/17 | 6/6 |
| OpenAPI 3.x, 11 to 50 | 17/17 | 6/6 |
| OpenAPI 3.x, over 50 | 16/16 | 7/7 |

Dev live calls: 0 of 2, both to hosts that no longer answer. Five more were plain HTTP. So dev gave almost no live evidence to learn from.

### Why live calls did not pass (final)

| Cause | Calls | Whose problem |
|---|---|---|
| No connection: host gone, timeout, certificate mismatch | 17 | API |
| 404 at the address in the spec | 5 | API or spec |
| Answer is not what the spec promises (4 web pages, 1 empty) | 5 | API or spec |
| Login needed, not mentioned in the spec | 4 | Spec |
| HTTP 5xx | 4 | API |
| 400: an input is needed that the spec marks as optional | 3 | Spec |
| Answer over ToolForge's 2 MB limit, thrown away | 1 | **ToolForge** |
| **Total failed** | **39** | |

Not attempted: 10 calls to 4 plain-HTTP APIs, which the test machine's network cannot send. They are in neither rate.

Most tools were never candidates. Of the tools in the 99 servers: 521 need a key or login and 83 more show it only in the text, 111 are
not GET, 106 need an input the spec gives no example for, 20 were over the limit of 5 per API, 17 have no public address, and 3 might change data.

### The 10 worst failures

| # | API | What happened | Cause |
|---|---|---|---|
| 1 | visualcrossing.com | The build never finished | **ToolForge**: endless loop when long tool names start alike |
| 2 | api.ideaconsult.net, `investigation` | API answered 200, the agent got only an error | **ToolForge**: answers over 2 MB are discarded, not cut |
| 3 | api.tokenmetrics.com | 5 of 5 calls: no connection | Host gone |
| 4 | stats.nba.com | 5 of 5 calls timed out | API, or it blocks scripts |
| 5 | dev.to | 4 of 4 calls: 404 | Spec: `/api` is in both the server address and the paths |
| 6 | uebermaps.com | 4 of 4 calls got a web page | API replaced by a website |
| 7 | api.clever-cloud.com | 5 of 5 failed: three 401, one 404, one 500 | Spec does not mention the login |
| 8 | bikewise.org | 3 of 3 calls: HTTP 522 | API down |
| 9 | api.ideaconsult.net, 3 searches | 400 without a search text | Spec marks it optional |
| 10 | api.swaggerhub.com | Redirected from HTTPS to plain HTTP, then no connection | API, plus this machine's network. ToolForge follows such downgrades |

## Fixes

| # | Fix | Status |
|---|---|---|
| 1 | Endless loop on long tool names that start alike | Fixed **after** the final run; that spec now builds. The 99 of 100 is unchanged |
| 2 | Return the first part of an answer over 2 MB instead of an error | Done **after** the final run: the agent gets the first 20,000 characters and a note that the answer is incomplete. Tested against a local API; the live-call result above is unchanged |
| 3 | No API address in the spec (5 of 40 dev, 12 of 100 final): the error now names the variable to set | Fixed from dev, before the final run. **After** it: `toolforge build` and the web UI ask for the address, or take it from `--base-url`. An unattended build (`--yes`) still builds and says what to set |

Fix 1 came from a final spec, so the final set is no longer unseen. A new score needs a new sample.

## How the final run went

The first attempt at the build step hung on failure 1, because the evaluation had no time limit per build. It was stopped with nothing scored
or saved, a limit of 120 seconds was added to the evaluation (a hang counts as a failure), and the step was run again. ToolForge itself did not
change between the two. The live calls ran once. Raw results: `results/real_data/`.

## Run it again

```bash
git clone https://github.com/APIs-guru/openapi-directory ../openapi-directory
git -C ../openapi-directory checkout f04b8d0bcd39c52e1cf3ad7a5fe744709832ae49
pip install -e ".[dev]"
python -m scripts.real_data_eval build  ../openapi-directory final --again
python -m scripts.real_data_eval plan   ../openapi-directory final --again
python -m scripts.real_data_eval live   final --again      # GET only, at most 5 requests per API, 1 a second
python -m scripts.real_data_eval report final              # only recount the saved results
```

`--again` overwrites the saved results. The scored version of ToolForge is commit `13140e7`; later versions include fix 1. Use `dev` in place
of `final` for the dev set, and `sample ../openapi-directory` to redraw the sample. Live results change as APIs come and go. With open network
access the plain-HTTP APIs are called too.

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
