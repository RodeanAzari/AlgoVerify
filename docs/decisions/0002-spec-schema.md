# 0002 — Spec schema, version 1

Date: 2026-11-15. Status: accepted (technical). Code: `pipeline/spec/schema.py`.

**Context.** The spec is hashed into the ledger (`spec_hash`) and every trial is identified by it, so its encoding must stay stable for years. The phase 1 spec must cover hand-written textbook strategies before the AI layer exists. docs/04 gives one example, not a full grammar.

**Options.** (a) A closed vocabulary for every rule now. (b) A closed envelope with open rule sections. (c) Free-form YAML.

**Choice.** (b). Every field is fixed and unknown fields are refused, except `signal`, `entry`, `exit` and `weighting`, which map snake_case keys to strings, booleans, numbers or lists of them. Numbers are integers or decimals: floats are converted through their shortest decimal text, `5.0` is stored as `5`, `0.50` as `0.5`, and decimals are hashed as fixed-point strings, so equal values hash equally. Every content section carries a provenance label (`user_text`, `paper`, `answer`, `default`), and there is no "needs answer" label: a draft is not a spec. Added beyond the docs example: `schema_version`, `provenance`, `expected_behaviour.holding_days`, and `universe.symbols` as an alternative to `universe.index`. `spec_hash` is SHA-256 of the canonical JSON of the whole spec.

**Consequences.** Any change to the encoding changes every stored `spec_hash`, so it needs a new `schema_version` and a new record; a test pins the hash of the docs example. The rule sections are closed when the phase 4 code template needs a fixed vocabulary, as schema version 2. YAML loading is not built; specs are JSON until then.
