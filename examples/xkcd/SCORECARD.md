# Scorecard: xkcd

API: **XKCD** · status: **built**

| Metric | Value |
|---|---|
| Tools | 2 |
| Design attempts | 1 |
| Test rounds | 1 |
| Live test pass rate | 100% (2 passed, 0 failed) |
| Write tools not tested | 0 |
| Tool calls made | 2 (median 2113 ms) |
| Security score | 90/100 (0 high, 1 medium, 0 low) |

## Security findings

| Severity | Check | Tool | Detail |
|---|---|---|---|
| medium | insecure-transport | - | default base URL uses plain HTTP: http://xkcd.com |
