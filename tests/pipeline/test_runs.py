"""Pure parts of run logging: the code hash, the result payload and the pipeline version.

Why it matters: the code hash is one of the eight reproducibility inputs (docs/02). It
must change whenever anything the sandbox mounts changes, and must not depend on how the
folder happened to be created, or two identical builds would look like different code.
"""

import os
import re
from decimal import Decimal
from pathlib import Path

import pytest

from engine.runner import Fill, RunOutput
from pipeline.ledger.canonical import canonical_json, payload_hash, sha256_hex
from pipeline.runs import git_pipeline_version, hash_code, result_payload


def _folder(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir()
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def test_code_hash_matches_its_definition(tmp_path: Path) -> None:
    folder = _folder(tmp_path / "a", {"main.py": b"x = 1\n", "lib/util.py": b"y = 2\n"})
    expected = sha256_hex(
        b'{"files":{"lib/util.py":"' + sha256_hex(b"y = 2\n").encode()
        + b'","main.py":"' + sha256_hex(b"x = 1\n").encode() + b'"}}'
    )  # fmt: skip
    assert hash_code(folder) == expected


def test_code_hash_ignores_creation_order(tmp_path: Path) -> None:
    files = {"main.py": b"a", "b.py": b"b", "sub/c.py": b"c"}
    one = _folder(tmp_path / "one", files)
    two = _folder(tmp_path / "two", dict(reversed(list(files.items()))))
    assert hash_code(one) == hash_code(two)


@pytest.mark.parametrize(
    "change",
    [
        {"main.py": b"x = 2\n"},  # contents
        {"main2.py": b"x = 1\n"},  # name
        {"main.py": b"x = 1\n", "extra.py": b""},  # an added empty file
        {"sub/main.py": b"x = 1\n"},  # folder
    ],
)
def test_code_hash_changes_with_anything_mounted(tmp_path: Path, change: dict[str, bytes]) -> None:
    base = _folder(tmp_path / "base", {"main.py": b"x = 1\n"})
    other = _folder(tmp_path / "other", change)
    assert hash_code(base) != hash_code(other)


def test_code_hash_refuses_symlinks(tmp_path: Path) -> None:
    folder = _folder(tmp_path / "a", {"main.py": b"x"})
    (tmp_path / "outside.py").write_text("secret")
    os.symlink(tmp_path / "outside.py", folder / "link.py")
    with pytest.raises(ValueError, match="symbolic link"):
        hash_code(folder)


def test_code_hash_refuses_an_empty_folder(tmp_path: Path) -> None:
    (tmp_path / "a" / "empty").mkdir(parents=True)
    with pytest.raises(ValueError, match="no files"):
        hash_code(tmp_path / "a")


def test_result_payload_is_exact_and_canonical() -> None:
    output = RunOutput(
        fills=[Fill(1, "S0001", "2001-01-02T14:30:00Z", Decimal(10), Decimal("12.3400"))],
        equity=[(978393600, Decimal("100000")), (978480000, Decimal("99987.66"))],
        log="ignored",
    )
    payload = result_payload(output)
    # Decimals keep their exact digits; the log is not part of the result.
    assert canonical_json(payload) == (
        b'{"equity":[[978393600,"100000"],[978480000,"99987.66"]],'
        b'"fills":[{"order_id":1,"price":"12.3400","quantity":"10",'
        b'"symbol":"S0001","time_utc":"2001-01-02T14:30:00Z"}]}'
    )
    changed = RunOutput(output.fills, [*output.equity[:-1], (978480000, Decimal("99987.67"))], "")
    assert payload_hash(result_payload(changed)) != payload_hash(payload)


def test_pipeline_version_is_a_commit() -> None:
    version = git_pipeline_version(Path(__file__).resolve().parents[2])
    assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", version)
