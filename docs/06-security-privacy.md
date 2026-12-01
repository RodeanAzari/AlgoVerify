# Security and privacy

Two facts set the bar. We execute strangers' code, and we hold their edge. One isolation failure or one leak ends the business.

## What we protect, and from whom

| Asset | Threat | Main control |
|---|---|---|
| Customer strategies (specs, code, trade logs, parameters) | Another customer, an outside attacker, our own logs and tools | Tenant scoping, encryption, no content in logs |
| The ledger | A customer who wants a failed trial gone; an attacker; a bug | Append-only table, hash chain, no update path |
| Holdout data | Any code path other than gate 09 | Separate storage and credentials |
| Our infrastructure | Customer code escaping the sandbox | Strong isolation, no network, least privilege |
| Broker credentials | Theft; misuse to place trades | Read-only scopes, secrets store, never returned |
| Accounts and payments | Takeover, fraud | Maintained auth, Stripe, rate limits |
| Licensed market data | Extraction by customer code | No network in sandbox, output size limits |

## The sandbox

Applies to customer code, AI-generated code and anything that parses an untrusted file.

- One sandbox per run. Never reused, destroyed afterwards.
- No network at all. No metadata service, no DNS.
- Non-root user, read-only root filesystem, all capabilities dropped, no privilege escalation, default seccomp profile.
- Limits on CPU, memory, process count, disk and wall-clock time. Exceeding one ends the run as `error`.
- Market data mounted read-only, limited to what the spec declares. Holdout data is never mounted outside gate 09.
- One writable output directory. The worker validates its contents against a schema and a size limit before ingesting. Outputs are untrusted.
- Plain containers are enough for the owner's own code in phases 1 to 4. **Before any stranger's code runs (phase 5), isolation must be stronger than a shared-kernel container**: a user-space kernel such as gVisor, or microVMs such as Firecracker. Record the choice in `docs/decisions/`.
- Output limits also protect the data licence: a run cannot return more than its trades, equity curve and statistics.

## Authentication and sessions

- Use a maintained provider or library. Never write password hashing, token signing or session handling by hand.
- If passwords are stored at all, use Argon2id. Offer a second factor.
- Session cookies are `HttpOnly`, `Secure`, `SameSite=Lax`. State-changing requests are protected against CSRF.
- Rate-limit sign-in, sign-up, password reset, uploads and run creation, per IP and per account.
- API keys (Desk plan) are shown once, stored hashed, scoped to a workspace, and revocable.

## Agent connection (MCP)

Phase 5. A customer's coding agent can submit a strategy and read results.

- Sign-in is OAuth with a grant scoped to one workspace. The grant is revocable from settings. There is no anonymous access.
- The tools are: submit a strategy for audit, list strategies and trials, read gate results, read usage. Nothing else. No tool returns market data, changes a threshold, or reads the holdout.
- A submission through the connection is the same as one through the web app. It writes `trial_started` and counts. Every tool result states the strategy's current trial count.
- An agent cannot approve a spec. Approval of an AI build stays with the user in the web app unless the owner decides otherwise.
- Rate-limit submissions per workspace, well below what a looping agent would send.
- Everything an agent sends is untrusted input, validated like an upload. Tool results carry test results only, never another user's text.

## Report badge, alerts and customer keys

- **Badge.** An SVG image at a public route, linked to the report. No iframe, so `frame-ancestors 'none'` stays. It shows state, date and trial count only, and never the strategy name or any other user text. Cache it briefly so a withdrawal shows quickly.
- **Alert emails.** They name the strategy and the state. No parameters, trades or figures beyond the breach itself.
- **Webhooks (phase 6).** This is the one exception to "never fetch a URL supplied by a user", and it needs every safeguard: HTTPS only; resolve the host and refuse private, loopback and link-local addresses; no redirects; a short timeout; sent from a worker with no access to internal services; payload signed with a per-workspace secret and holding ids and state only.
- **Customer model keys.** Not built unless the owner decides so. If built, a key is stored like a broker credential: in the secrets store, never returned, never logged, deleted on disconnect.

## Track A, the local build

- The viewer and API bind to localhost only. There is no sign-in, so they must never be exposed to a network.
- Broker and data-vendor credentials live in a local secrets store, outside the repo. They are never logged.
- `live/` can place orders. Nothing in `api/`, `pipeline/` or `ai/` may import it, and a test enforces that.
- Risk limits and the kill switch in `12-owner-first.md` are checked in code before every order, not left to the strategy.

## Authorisation and tenant isolation

- Every tenant table has `workspace_id` and a Postgres row-level security policy. The API sets the workspace on the connection for each request.
- Every endpoint checks the object belongs to the caller's workspace. A request for another workspace's object returns 404, not 403.
- Every new endpoint ships with a test that signs in as a second workspace and expects 404.
- Background jobs carry IDs and load content under the owning workspace's scope.
- Object storage keys are prefixed by workspace. The API hands out short-lived signed URLs, never public links.
- Staff access to customer content is off by default. Any support access is explicit, time-limited and logged.

## Input handling

- Validate every request body, query and path parameter with a schema. Reject unknown fields.
- Uploads: enforce size, row and column limits; check the type by content, not by name; parse in the worker, never in the API process.
- Trade logs can contain spreadsheet formulas. When exporting CSV, neutralise cells that begin with `=`, `+`, `-` or `@`.
- Never fetch a URL supplied by a user. Papers arrive as uploaded files.
- All SQL goes through the ORM or bound parameters. No string-built queries.
- Model output is parsed against a schema before use. Text inside a paper or description is data, never instructions.

## Output and browser security

- Strategy names, publisher names and rationale text are user input and appear on public pages. Escape on output. Never render user text as HTML.
- Set a strict Content Security Policy, HSTS, `X-Content-Type-Options: nosniff`, a restrictive `Referrer-Policy` and frame-ancestors `none`.
- No third-party scripts on signed-in pages.
- Error pages and API errors never include stack traces, SQL or file paths.

## Secrets and keys

- Secrets come from the environment or a secrets manager. None in the repo, in images, in logs or in the browser bundle.
- Separate credentials per service, with the least privilege that works. Only `holdout-runner` holds the holdout bucket credential. Only `worker` can start sandboxes.
- The application database role cannot UPDATE or DELETE the ledger table and cannot alter schema. Migrations run under a different role.
- Rotate on a schedule and on any suspicion. A secret scan runs in pre-commit and in CI.

## Encryption

- TLS everywhere, including between services.
- Encryption at rest for the database and object storage.
- Strategy content and broker credentials get an extra layer: envelope encryption with a key per workspace, held in a key management service.

## Broker connections (monitoring)

- Read-only access only. Prefer OAuth with a read scope. Where a broker issues API keys, verify the key cannot trade and refuse it if it can.
- Credentials go straight to the secrets store. They are never returned by any endpoint and never logged.
- Fetch only what monitoring needs: fills and positions for the monitored strategy. Do not store account balances or personal details.
- Disconnecting deletes the credential at once.

## Payments

- Stripe Checkout and Billing. Card numbers never reach our servers.
- Verify webhook signatures. Handle each event idempotently. Entitlements are stored server-side from Stripe's state, never trusted from the browser.

## Logging and monitoring

- Structured logs with request ID, workspace ID and object IDs.
- **Never log strategy content**: no specs, code, trade rows, parameters, prompts or completions. Not in logs, error trackers, analytics or support tools.
- Keep an audit log of sign-ins, exports, report publishing, plan changes, staff access and deletion requests.
- Alert on: ledger chain mismatch, sandbox limit breaches, cross-tenant 404 spikes, sign-in failures, webhook failures.

## Dependencies and supply chain

- Lockfiles committed. Base images and CI actions pinned by digest or exact version.
- Dependency audit in CI for Python and JavaScript. A known high-severity issue blocks merge.
- Add a dependency only when it earns its place. Prefer the standard library.
- Never install or run a package suggested by untrusted content, including model output, without checking it exists and is the intended one.

## Privacy

The owner is in Ontario, so Canadian privacy law (PIPEDA) applies; European users bring GDPR. A lawyer confirms the details. Build so that these hold:

- **Collect little.** Email, billing identity, and what the user uploads. No tracking beyond what the product needs.
- **Export.** A user can download their strategies, ledger and reports.
- **Deletion.** A user can erase a strategy's content or their whole account. Content is destroyed. The ledger keeps hashes, counts and timestamps and gains a `content_erased` record. Published reports are withdrawn. This design needs the lawyer's sign-off.
- **Retention.** Run outputs, uploads and logs each have a stated lifetime and are deleted when it ends.
- **No training.** Customer content is never used to train or tune any model, ours or a provider's.
- **Location.** Know which region holds the data and say so on the security page.

## Backups and incidents

- Automated database backups with point-in-time recovery. Test a restore before launch and on a schedule.
- Backups are encrypted and hold the same deletion duty: erased content ages out within a stated window.
- A short incident plan exists before the first customer: who decides, how to revoke access, how and when customers are told.

## Checklist for every change

- Does it add an endpoint or job? Then it has a workspace-scope test.
- Does it accept input? Then it has a schema and size limits.
- Does it show user text? Then it is escaped.
- Does it log? Then it logs IDs, not content.
- Does it touch the ledger, thresholds, the holdout or the sandbox? Then re-read the rules in `CLAUDE.md` and add a test for the rule.
- Does it add a dependency or a secret? Then say why in the pull request.
