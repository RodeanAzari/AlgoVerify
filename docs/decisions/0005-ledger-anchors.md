# 0005 — Ledger anchors in an object-lock bucket

Date: 2026-11-26. Status: accepted (owner chose the storage; details technical). Code: `pipeline/ledger/anchor.py`, `infra/docker-compose.yml`.

**Context.** A hash chain cannot detect a consistent rewrite or removal of its newest records (0001, 0003). A copy of each workspace's head must live where the database administrator cannot change it.

**Options.** (a) Object storage with object lock in compliance mode. (b) A second append-only database. (c) Publishing or timestamping the head hash externally. The owner chose (a), with MinIO locally, and wants no spending before it is needed.

**Choice.**
- An anchor is `{workspace_id, seq, hash, anchored_at}` as JSON at `ledger/<workspace_id>/<seq, 20 digits>.json`. Workspace ids are limited to `[A-Za-z0-9_-]{1,128}` so they cannot escape their prefix.
- One anchor per workspace, written by a job scoped to that workspace. A single combined hash over all workspaces would need a job that reads every workspace, which rule 10 forbids; it is deferred to phase 5 public timestamping, to be designed within rule 10.
- Writes use `If-None-Match: *`, so an unchanged head writes nothing. The bucket must have default retention in COMPLIANCE mode; `AnchorStore` refuses any other bucket.
- Storage credentials can still add versions, and a plain DELETE adds a delete marker. So the check reads **every version** under the workspace's prefix and requires each one to match the chain. A forged anchor raises a false alarm; it cannot hide a rewrite. An unreadable anchor is an error.
- The schedule is every 5 minutes, with 10-year retention in production. Records newer than the last anchor are not yet covered; `AnchorCheck.latest_anchored_seq` shows how far coverage reaches. The scheduled job itself comes with the job queue.
- Credentials: in production the anchor writer holds put-only access and the checker read-only access, separate from the database credentials.
- Locally: MinIO from Chainguard's free image, pinned by digest. MinIO stopped publishing official images in 2025 and is in maintenance mode. It runs unmodified as a local test service and is never shipped, so its AGPLv3 licence does not reach the product (`09-compliance-and-copy.md`). Production uses the hosting provider's S3-compatible storage with object lock; check support when hosting is chosen.

**Consequences.** Tests leave locked objects in local MinIO (one-day retention in test buckets); `docker compose down -v` clears them. Checking every version costs one GET per anchor; revisit if a workspace gathers many thousands.
