# Prowl API v2 migration + notification enhancements — design

Date: 2026-12-11

## Intent

Prowl now documents `/2/*` as the current JSON API and `/1/*` (aliased at
`/publicapi`) as the "old, frozen legacy API". The script currently uses
`/publicapi/add` (v1, XML). Move to v2 while keeping the CLI and Nagios
integration backward compatible, and add three capabilities the current API
exposes: tappable URLs, multiple recipient keys, and safe retries using an
idempotency key.

## Goals

- Send notifications through `POST https://api.prowl.app/2/add` with a JSON body.
- Keep all existing CLI options, required arguments, exit codes, and Nagios
  command blocks working unchanged.
- Map v1 integer priorities to the v2 strings without changing which priority
  any state/notification type receives.
- Report Prowl's JSON error `detail` instead of only the HTTP status.
- Support multiple API keys from one contact (`pager` field, comma-separated).
- Add optional `--url` passed through to Prowl for tappable notifications.
- Retry transient failures up to 3 total attempts using one `Idempotency-Key`
  per invocation.

## Non-goals

- No provider-key support, config files, JSON output mode, or new subcommands.
- No local URL validation or URL-encoding of Nagios macros.
- No change to the priority levels themselves (only their representation).
- No change to exit codes: 0 success, 1 API/connection failure, 2 usage error.

## Anti-goals

- Do not suppress legitimate repeated alerts (rules out deterministic,
  content-derived idempotency keys).
- Do not block a Nagios notification command for more than a few seconds.
- Do not break existing Nagios command definitions that omit `--url` or use a
  single API key.

## Approaches considered

1. **Minimal v1-to-v2 form swap** — keep `application/x-www-form-urlencoded`,
   change the path, rename `apikey` to `apikeys[]`, and stringify priorities.
   Small DIFF, but response handling is still JSON and the form encoding hides
   the array shape. Not chosen.
2. **Stay on v1, document rate limits** — v1 has no idempotency support and is
   frozen. Does not meet the chosen scope. Rejected.
3. **v2 JSON body + random per-invocation key with transient retries** — chosen.
   Clear request shape, structured responses, and the idempotency key protects
   against duplicates when the script's own retry follows a timed-out send.

## Design

### Request

`send_prowl(apikeys, event, description, priority="normal", url=None)` posts
JSON to `PROWL_API_URL = "https://api.prowl.app/2/add"`:

```json
{
  "apikeys": ["<40-hex-key>", "..."],
  "application": "Nagios",
  "event": "...",
  "description": "...",
  "priority": "high",
  "url": "https://..."   // omitted when not supplied
}
```

Headers: `Content-Type: application/json` and `Idempotency-Key: <uuid4>`
(generated once per invocation and reused across retries). Requests use a
15-second timeout.

### CLI

- `--apikey` remains required but is split on commas; whitespace around each
  key is trimmed and empty entries are discarded. If nothing remains, exit 2
  with a usage error. This matches v1's comma-separated key behavior and works
  with `$CONTACTPAGER$`.
- `--url URL` is added to the common options as optional. It is passed through
  verbatim; users can embed Nagios macros in the Nagios command line.
- All other options are unchanged.

### Priority mapping

Replace integer priorities with the v2 enum. To preserve current behavior:

| State / type | v1 int | v2 string |
|---|---|---|
| DOWN, CRITICAL, PROBLEM | 1 | `high` |
| WARNING, UNKNOWN, ACKNOWLEDGEMENT, FLAPPINGSTART | 0 | `normal` |
| UP, OK, RECOVERY, FLAPPINGSTOP, FLAPPINGDISABLED, DOWNTIME* | -1 | `moderate` |
| fallback | 0 | `normal` |

The old comments called `-1` "Low"; Prowl's scale names it `moderate`. Mapping
to `moderate` preserves the existing notification behavior.

### Response and errors

- HTTP 200: parse JSON and inspect `notifications[]`.
  - All entries `status == "sent"` → success (exit 0).
  - Any `status == "error"`: `invalid_api_key` is definitive → report and
    exit 1. `server_error` is transient → retry.
- HTTP error: parse the Problem JSON when possible and print `code`, `title`,
  and `detail`; otherwise print `HTTP <code> <reason>`.
- Malformed successful response → report and exit 1.

### Retries

- Up to 3 total attempts: initial + 2 retries, sleeping 1s then 2s.
- Retry on: `URLError`/timeout, HTTP 429, HTTP 5xx, and per-key
  `server_error`.
- Do not retry: HTTP 400, 401, 415, `invalid_api_key`, malformed responses.
- Same `Idempotency-Key` on every attempt.
- After the final attempt, print the error and exit 1.

## Testing

Unit tests (stdlib `unittest`) will cover:

- URL, JSON body, headers, and optional `url` field.
- Comma-separated key parsing and empty-key usage error.
- Priority mapping to the v2 strings.
- Error `detail` reporting and 200-with-error statuses.
- Retry on 429, 5xx, network error, and `server_error`; no retry on 401.
- Same idempotency key across retries; exactly 3 attempts on exhaustion.
- Existing host/service message and exit-code behavior (updated assertions).

`time.sleep` is patched in tests; no real delays.

## Documentation

README will be updated for: v2 endpoint, `--url`, comma-separated keys, retry
behavior, and the 1,000/hour per-IP rate limit (higher with a provider key).
The Nagios command blocks remain valid; `--url` is shown as an optional line.

## Left to the builder

- Exact wording of error messages.
- Internal helper names and whether retry logic lives in `send_prowl` or a
  helper.
- Test structure details.

## Amendment 2026-12-11 (post-review)

- Added an overall 10-second send deadline with a 5-second per-attempt
  timeout. This resolves the contradiction between the original 15-second
  per-attempt timeout (worst case ~48 seconds) and the "do not block more
  than a few seconds" anti-goal.
- Truncated or malformed HTTP responses (`http.client.HTTPException`, such as
  `IncompleteRead` and `BadStatusLine`) are treated as retryable connection
  errors instead of escaping as tracebacks.

