# Scorecard: petstore

API: **Swagger Petstore - OpenAPI 3.0** · status: **built**

| Metric | Value |
|---|---|
| Tools | 8 |
| Design attempts | 2 |
| Test rounds | 2 |
| Live test pass rate | 75% (6 passed, 2 failed) |
| Write tools not tested | 0 |
| Tool calls made | 15 (median 2213 ms) |
| Security score | 84/100 (0 high, 1 medium, 2 low) |

## Security findings

| Severity | Check | Tool | Detail |
|---|---|---|---|
| medium | destructive-tool | delete_pet | deletes or overwrites data; require human approval |
| low | url-parameter | add_pet | param 'photo_urls' takes a URL; check nothing downstream fetches it (SSRF) |
| low | url-parameter | update_pet | param 'photo_urls' takes a URL; check nothing downstream fetches it (SSRF) |
