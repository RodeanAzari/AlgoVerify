"""Anchor checks: why each case matters.

An anchor exists to catch what the hash chain cannot (decision 0001): a consistent
rewrite of the newest records, or their removal. A forged or foreign anchor must fail
the check, never be ignored. Object keys carry the workspace id, so ids that could
escape their prefix are refused.
"""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from pipeline.ledger.anchor import Anchor, anchor_key, anchor_prefix, check_anchors
from pipeline.ledger.canonical import payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord, append, verify_chain

T0 = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
WS = "ws-1"


def _chain(n: int, workspace_id: str = WS) -> list[LedgerRecord]:
    records: list[LedgerRecord] = []
    for i in range(n):
        entry = LedgerEntry(
            workspace_id=workspace_id,
            kind=EventKind.TRIAL_STARTED,
            created_at=T0 + timedelta(seconds=i),
            payload_hash=payload_hash({"i": i}),
            seed=0,
        )
        records.append(append(records[-1] if records else None, entry))
    return records


def _anchor(record: LedgerRecord) -> Anchor:
    return Anchor(
        workspace_id=record.workspace_id, seq=record.seq, hash=record.hash, anchored_at=T0
    )


def test_matching_anchors_pass() -> None:
    chain = _chain(5)
    check = check_anchors(WS, chain, [_anchor(chain[1]), _anchor(chain[4])])
    assert check.ok
    assert check.anchors_checked == 2
    assert check.latest_anchored_seq == 5


def test_no_anchors_pass_but_report_nothing_anchored() -> None:
    check = check_anchors(WS, _chain(3), [])
    assert check.ok
    assert check.latest_anchored_seq is None


def test_consistent_rewrite_of_the_newest_record_is_caught() -> None:
    # The chain alone cannot see this: the rewritten chain is valid on its own.
    original = _chain(3)
    fields = original[2].model_dump(exclude={"seq", "prev_hash", "hash"})
    rewritten = [*original[:2], append(original[1], LedgerEntry(**{**fields, "seed": 7}))]
    assert verify_chain(rewritten).ok
    assert rewritten[2].hash != original[2].hash

    check = check_anchors(WS, rewritten, [_anchor(original[2])])
    assert not check.ok
    assert check.first_bad_seq == 3
    assert check.reason == "hash differs from anchor"


def test_removed_newest_records_are_caught() -> None:
    chain = _chain(4)
    check = check_anchors(WS, chain[:2], [_anchor(chain[3])])
    assert not check.ok
    assert check.first_bad_seq == 4
    assert check.reason == "anchored record is missing"


def test_a_forged_anchor_fails_even_beside_a_good_one() -> None:
    chain = _chain(3)
    forged = Anchor(workspace_id=WS, seq=2, hash="f" * 64, anchored_at=T0)
    check = check_anchors(WS, chain, [_anchor(chain[2]), forged])
    assert not check.ok
    assert check.first_bad_seq == 2


def test_an_anchor_from_another_workspace_fails() -> None:
    chain = _chain(2)
    other = _anchor(_chain(2, workspace_id="ws-2")[1])
    check = check_anchors(WS, chain, [other])
    assert not check.ok
    assert check.reason == "anchor from another workspace"


def test_anchor_at_the_last_record_boundary() -> None:
    chain = _chain(3)
    assert check_anchors(WS, chain, [_anchor(chain[2])]).ok
    beyond = Anchor(workspace_id=WS, seq=4, hash=chain[2].hash, anchored_at=T0)
    assert check_anchors(WS, chain, [beyond]).reason == "anchored record is missing"


def test_keys_sort_by_seq() -> None:
    assert anchor_key(WS, 2) < anchor_key(WS, 10)
    assert anchor_key(WS, 1) == "ledger/ws-1/00000000000000000001.json"


@pytest.mark.parametrize("bad", ["", "a/b", "..", "ws 1", "ws\n", "é", "x" * 129])
def test_unsafe_workspace_ids_are_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="object key"):
        anchor_prefix(bad)
    with pytest.raises(ValidationError):
        Anchor(workspace_id=bad, seq=1, hash="0" * 64, anchored_at=T0)


def test_seq_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="seq"):
        anchor_key(WS, 0)


def test_anchor_requires_utc() -> None:
    with pytest.raises(ValidationError):
        Anchor(workspace_id=WS, seq=1, hash="0" * 64, anchored_at=datetime(2026, 1, 1))


def test_anchor_round_trips_through_json() -> None:
    anchor = _anchor(_chain(1)[0])
    assert Anchor.model_validate_json(anchor.model_dump_json()) == anchor
