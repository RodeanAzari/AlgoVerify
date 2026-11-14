# 0001 — Ledger canonical JSON and hash format

Date: 2026-11-14. Status: accepted (technical). Code: `pipeline/ledger/`.

**Context.** The ledger hash must be recomputable by anyone, in any language, for years. Changing it later would mean re-hashing an append-only table, which we never do.

**Options.** (a) RFC 8785 (JCS) in full, including its float formatting. (b) A strict subset: sorted keys, no whitespace, UTF-8, and no floats at all. (c) Python `json.dumps` defaults.

**Choice.** (b). Keys are sorted by Unicode code point. Allowed values are objects with string keys, arrays, strings, integers, booleans and null. Floats are refused; a non-integer number is hashed as a decimal string. `hash = SHA-256(prev_hash as ASCII hex || canonical JSON of every field except prev_hash and hash)`. `created_at` is `YYYY-MM-DDTHH:MM:SS.ffffffZ`. The first record per workspace uses 64 zeros as `prev_hash`.

**Consequences.** Payloads with gate values must encode them as strings before hashing. Key order differs from JCS only for keys outside the Basic Multilingual Plane. A hash chain alone cannot detect a consistent rewrite of its newest record, so the scheduled chain check must also compare the head hash with one stored outside the ledger table (to be designed with the Postgres table).
