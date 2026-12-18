"""Building the hand-over program's folder (decision 0063).

Why it matters: the folder is what the owner runs on a real account, away from
AlgoVerify. It must be the paper-tested code with only its imports changed, import
nothing of AlgoVerify's, carry the owner's limits and a schedule the program reads
back, and never be built from limits the owner did not set, a config the paper did not
run under, or trading files that changed since the paper ran.
"""

import json
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from live.config import load_live_config
from live.exit_check import ExitCheck, Judgement, Outcome, load_exit_config
from live.handover import COPIED, PACKAGE, checks, rewrite, write_program
from live.program import PLAN, ProgramPlan, load_plan
from live.reconcile import RefusedError
from live.rule_sheet import Paper
from live.run import LIVE
from pipeline.ledger.canonical import sha256_hex

OWNER = load_live_config(1).model_copy(update={"version": 2, "risk_set_by_owner": True})
CODE = "c" * 64


def _paper(limits: dict[int, bool], live_code: list[str]) -> Paper:
    j = Judgement(Outcome.PASS, 30, 0, 30, Decimal(0), Decimal(0), ())
    risk = OWNER.risk.model_dump()
    return Paper(["d1"], live_code, {v: (risk, owner) for v, owner in limits.items()},
                 ExitCheck(j, Path("r")), load_exit_config(1), None)  # fmt: skip


def test_only_imports_change() -> None:
    source = ("from live.bars import MinuteBar\nfrom pipeline.ledger.canonical import JSONValue\n"
              "x = 'from live.' \nimport json\n")  # fmt: skip
    assert rewrite(source) == (
        f"from {PACKAGE}.bars import MinuteBar\nfrom {PACKAGE}.canonical import JSONValue\n"
        f"x = 'from {PACKAGE}.' \nimport json\n"
    )


@pytest.mark.parametrize(
    "line",
    ["from pipeline.marketdata.rolls import x", "import engine.runner", "    from live import x",
     "from api.app import y", "import pipeline"],
)  # fmt: skip
def test_any_other_algoverify_import_is_refused(line: str) -> None:
    with pytest.raises(RefusedError, match="still imports"):
        rewrite(f"import json\n{line}\n")


def test_the_owner_s_paper_traded_limits_and_unchanged_code_build() -> None:
    assert checks(_paper({2: True}, [CODE]), OWNER, CODE) == []


@pytest.mark.parametrize(
    ("paper", "config", "why"),
    [
        (_paper({1: False}, [CODE]), load_live_config(1),
         "live config 1's limits were not set by the owner"),
        (_paper({3: True}, [CODE]), OWNER, "no paper deployment of the trial"),
        (_paper({2: True}, ["d" * 64]), OWNER, "the trading files differ"),
        (_paper({2: True}, [CODE, "d" * 64]), OWNER, "the trading files differ"),
        (_paper({2: True}, []), OWNER, "the trading files differ"),
    ],
)  # fmt: skip
def test_each_reason_not_to_build_is_named(paper: Paper, config: object, why: str) -> None:
    [said] = checks(paper, config, CODE)  # type: ignore[arg-type]
    assert said.startswith(why)


def _plan(start: date, days: int) -> ProgramPlan:
    held = {start + timedelta(days=i): 202703 for i in range(days)}
    return ProgramPlan(strategy_id="orb", trial="t1", root="NQ", tick=Decimal("0.25"),
                       multiplier=Decimal(20), range_minutes=30, risk=OWNER.risk, held=held,
                       skip=set(), start=start, end=max(held))  # fmt: skip


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("handover") / "program"
    today = datetime.now(UTC).date()
    write_program(folder, _plan(today - timedelta(days=1), 60), "# Rule sheet: orb\n")
    return folder


def test_the_folder_holds_the_tested_files_and_a_true_manifest(built: Path) -> None:
    manifest = json.loads((built / "MANIFEST.json").read_text())
    expected = {f"{PACKAGE}/{n}" for n in (*COPIED, "canonical.py", "__init__.py")}
    assert set(manifest) == expected | {"run.py", PLAN, "RULES.md", "requirements.txt"}
    for served, entry in manifest.items():
        assert sha256_hex((built / served).read_bytes()) == entry["sha256"], served
        if "source" in entry:
            source = LIVE.parent / entry["source"]
            assert sha256_hex(source.read_bytes()) == entry["source_sha256"]
            assert (built / served).read_text() == rewrite(source.read_text())
    assert sorted(p.relative_to(built).as_posix() for p in built.rglob("*") if p.is_file()) == \
        sorted(set(manifest) | {"MANIFEST.json"})  # fmt: skip
    requirements = (built / "requirements.txt").read_text().splitlines()
    assert [r.split("==")[0] for r in requirements] == ["ib_async", "pydantic"]
    assert (built / "RULES.md").read_text() == "# Rule sheet: orb\n"
    assert load_plan(built / PLAN).risk == OWNER.risk


def test_the_folder_imports_nothing_of_algoverify(built: Path) -> None:
    # A fresh interpreter in isolated mode, with only the folder added to its path.
    probe = (
        "import sys, importlib, pkgutil\n"
        f"sys.path.insert(0, {str(built)!r})\n"
        f"import {PACKAGE}\n"
        f"for m in pkgutil.iter_modules({PACKAGE}.__path__):\n"
        f"    importlib.import_module('{PACKAGE}.' + m.name)\n"
        "bad = sorted(n for n in sys.modules if n.split('.')[0] in\n"
        "             {'live', 'pipeline', 'engine', 'ai', 'api', 'sqlalchemy', 'pandas'})\n"
        "print(','.join(bad) or 'clean')\n"
    )
    done = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
        [sys.executable, "-I", "-c", probe],
        capture_output=True, text=True, cwd=built, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "clean"


def test_run_py_checks_its_plan_without_connecting(built: Path, tmp_path: Path) -> None:
    def check(folder: Path) -> subprocess.CompletedProcess[str]:
        # Started from elsewhere, as the owner may.
        return subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            [sys.executable, "-I", str(folder / "run.py"), "--check"],
            cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False,
        )  # fmt: skip

    ok = check(built)
    assert ok.returncode == 0, ok.stderr
    assert "plan for orb (trial t1)" in ok.stdout and "daily loss $1000" in ok.stdout
    stale = tmp_path / "stale"
    write_program(stale, _plan(datetime.now(UTC).date() - timedelta(days=60), 70), "")
    refused = check(stale)
    assert refused.returncode == 2 and "build the program again" in refused.stderr


def test_an_existing_folder_is_never_written_over(built: Path) -> None:
    with pytest.raises(FileExistsError):
        write_program(built, _plan(date(2027, 1, 4), 5), "")
