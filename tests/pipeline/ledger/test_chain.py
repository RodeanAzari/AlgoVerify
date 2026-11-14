"""Hash chain: a hand-written vector, tamper detection, and input validation."""

import hashlib
import itertools
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from pipeline.ledger.chain import (
    GENESIS_HASH,
    EventKind,
    LedgerEntry,
    LedgerRecord,
    append,
    verify_chain,
)

# SHA-256 of the canonical empty payload "{}".
EMPTY_PAYLOAD = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
T0 = datetime(2026, 11, 14, 12, 0, 0, tzinfo=UTC)


def entry(workspace_id: str = "ws-1", minutes: int = 0, **overrides: Any) -> LedgerEntry:
    fields: dict[str, Any] = {
        "workspace_id": workspace_id,
        "kind": EventKind.TRIAL_STARTED,
        "created_at": T0 + timedelta(minutes=minutes),
        "payload_hash": EMPTY_PAYLOAD,
        "strategy_id": "s-1",
        "trial_number": 1,
        "run_id": "r-1",
        "seed": 42,
    }
    fields.update(overrides)
    return LedgerEntry(**fields)


def chain(n: int, workspace_id: str = "ws-1") -> list[LedgerRecord]:
    records: list[LedgerRecord] = []
    for i in range(n):
        records.append(append(records[-1] if records else None, entry(workspace_id, minutes=i)))
    return records


def test_first_record_matches_hand_computed_hash() -> None:
    body = (
        '{"code_hash":null,"created_at":"2026-11-14T12:00:00.000000Z",'
        '"data_snapshot_id":null,"engine_version":null,"kind":"trial_started",'
        f'"payload_hash":"{EMPTY_PAYLOAD}","run_id":"r-1","seed":42,"seq":1,'
        '"spec_hash":null,"strategy_id":"s-1","thresholds_version":null,'
        '"trial_number":1,"workspace_id":"ws-1"}'
    )
    expected = hashlib.sha256(("0" * 64 + body).encode("ascii")).hexdigest()

    record = append(None, entry())

    assert record.seq == 1
    assert record.prev_hash == GENESIS_HASH
    assert record.hash == expected


def test_records_link_in_sequence() -> None:
    records = chain(4)
    assert [r.seq for r in records] == [1, 2, 3, 4]
    for prev, cur in itertools.pairwise(records):
        assert cur.prev_hash == prev.hash
    assert len({r.hash for r in records}) == 4


def test_valid_chain_passes() -> None:
    result = verify_chain(chain(5))
    assert result.ok
    assert result.records_checked == 5
    assert result.first_bad_seq is None


def test_empty_chain_passes() -> None:
    assert verify_chain([]).ok


HASHED_FIELD_CHANGES: list[tuple[str, object]] = [
    ("workspace_id", "ws-2"),
    ("kind", EventKind.RUN_CANCELLED),
    ("created_at", T0 + timedelta(microseconds=1)),
    ("payload_hash", "a" * 64),
    ("strategy_id", "s-2"),
    ("trial_number", 2),
    ("run_id", "r-2"),
    ("spec_hash", "b" * 64),
    ("code_hash", "c" * 64),
    ("data_snapshot_id", "snap-2"),
    ("thresholds_version", "v2"),
    ("engine_version", "lean-2"),
    ("seed", 43),
]


@pytest.mark.parametrize(("field", "value"), HASHED_FIELD_CHANGES)
def test_every_field_is_covered_by_the_hash(field: str, value: object) -> None:
    records = chain(3)
    # model_copy skips validation, which is what a row edited in the database looks like.
    records[1] = records[1].model_copy(update={field: value})
    result = verify_chain(records)
    assert not result.ok
    assert result.first_bad_seq == 2


def test_hashed_field_list_is_complete() -> None:
    covered = {field for field, _ in HASHED_FIELD_CHANGES}
    assert covered == set(LedgerEntry.model_fields)


def test_tampered_record_with_recomputed_hash_breaks_the_next_link() -> None:
    records = chain(3)
    forged = append(records[0], entry(minutes=1, seed=999))
    records[1] = forged
    result = verify_chain(records)
    assert not result.ok
    assert result.first_bad_seq == 3
    assert result.reason == "prev_hash does not match"


def test_rewriting_the_last_record_is_undetectable_without_an_anchor() -> None:
    # Documents a limit of any hash chain: the newest record can be replaced
    # consistently. The scheduled check must compare against a stored head hash.
    records = chain(3)
    records[2] = append(records[1], entry(minutes=2, seed=999))
    assert verify_chain(records).ok


def test_deleted_record_is_detected() -> None:
    records = chain(4)
    del records[1]
    result = verify_chain(records)
    assert not result.ok
    assert result.first_bad_seq == 3


def test_deleted_first_record_is_detected() -> None:
    result = verify_chain(chain(3)[1:])
    assert not result.ok
    assert result.first_bad_seq == 2


def test_reordered_records_are_detected() -> None:
    records = chain(3)
    records[1], records[2] = records[2], records[1]
    assert not verify_chain(records).ok


def test_record_from_another_workspace_is_detected() -> None:
    records = chain(2)
    foreign = append(records[1], entry(minutes=2)).model_copy(update={"workspace_id": "ws-2"})
    result = verify_chain([*records, foreign])
    assert not result.ok
    assert result.first_bad_seq == 3
    assert result.reason == "record from another workspace"


def test_append_refuses_another_workspace() -> None:
    first = append(None, entry("ws-1"))
    with pytest.raises(ValueError, match="different workspace"):
        append(first, entry("ws-2"))


@pytest.mark.parametrize(
    "created_at",
    [
        datetime(2026, 11, 14, 12, 0, 0),  # naive
        datetime(2026, 11, 14, 7, 0, 0, tzinfo=timezone(timedelta(hours=-5))),
    ],
)
def test_created_at_must_be_utc(created_at: datetime) -> None:
    with pytest.raises(ValidationError):
        entry(created_at=created_at)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("payload_hash", "A" * 64),  # upper-case hex
        ("payload_hash", "a" * 63),
        ("spec_hash", "not-a-hash"),
        ("trial_number", 0),
        ("trial_number", "1"),  # strict: no string-to-int coercion
        ("seed", -1),
        ("workspace_id", ""),
        ("kind", "made_up_kind"),
        ("content", "strategy text"),  # extra fields are refused
    ],
)
def test_invalid_entries_are_rejected(field: str, value: object) -> None:
    # Any: these values are deliberately the wrong type for the field.
    overrides: dict[str, Any] = {field: value}
    with pytest.raises(ValidationError):
        entry(**overrides)


def test_records_are_immutable() -> None:
    record = append(None, entry())
    with pytest.raises(ValidationError):
        record.seed = 1  # type: ignore[misc]  # deliberately writing a frozen field
