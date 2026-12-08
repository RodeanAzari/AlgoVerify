# 0045 — The holdout store

Date: 2026-12-08. Status: accepted (owner, 8 Dec: A3 plan step 2, a separate folder plus tests rather than a separate OS user or Docker volume). Code: `pipeline/holdout_store.py`, `pipeline/marketdata/futures.py` (`read_futures_snapshot`), `pipeline/marketdata/databento.py` (`build_snapshot`), `Makefile` (`snapshot-nq`).

**Why.** docs/03 says the holdout is stored apart from everything else and only gate 09 reads it. Until now the only protection was cutting data in code (0036, 0043): the full NQ snapshot, holdout included, sat beside the development one, and any reader could open it.

**Decision.**
- One folder holds every snapshot that reaches a root's holdout: `ALGOVERIFY_HOLDOUT_DIR`, default `~/algoverify-data/holdout`.
- `read_futures_snapshot`, which every run, gate, sample, sweep and the exit harness read through, refuses any path in the store after following links. Gate 09's runner (step 4) will use the unguarded `_read_futures_snapshot`.
- The Databento builder writes a snapshot whose sessions reach its root's holdout only into the store. The same applies to a root with no holdout window. The check runs on the converted sessions, before anything is written. The session before the start may be written anywhere.
- A static test lists the only modules that may name the store's location, its checks, or the unguarded reader. A new reader can't appear without that test changing.
- `make snapshot-nq` now defaults to development data (end 2023-12-01). The full snapshot `nq-databento-20261130` was moved, not rebuilt, from `~/algoverify-data/snapshots/` into the store on 8 Dec; its snapshot id is unchanged.
- The cut in code (0043) stays as a second layer.

**Limits.** This guards against mistakes, not against the owner. A copy made by hand outside the store isn't caught, and the raw Databento files also cover the holdout period; the builder is the only code that reads them. A link inside the store that points outside it isn't refused, because the data it reaches isn't in the store. Equity snapshots have no holdout (Track B).

**Verification** (`tests/pipeline/test_holdout_store.py`, plus one test in `tests/integration/test_research.py`):
- Data reaching the holdout is refused outside the store, with nothing written, and is written inside it.
- The boundary is exact.
- A root with no window is refused outside the store.
- Reading a snapshot in the store is refused, directly, through a link from outside, and through a `..` path.
- A research run on a snapshot in the store is refused before anything is recorded.
- The static ownership check passes.
- Seven planted bugs were each caught: the reader's check removed, links not followed, `>=` loosened to `>`, the builder check bypassed or removed, the missing-window check removed, and a new module naming the store.
- On the real data after the move, the full snapshot is refused and the development snapshot reads, ending 30 Nov 2023.
