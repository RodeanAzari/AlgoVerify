"""The deployed algorithm folder (decision 0051).

Why it matters: the guard is only a guard if every deployment runs behind it, with the
strategy's own code unchanged, so the code hash the ledger records is the code that
trades. LEAN runs of the folder are in tests/integration/test_live_simulated.py.
"""

from pathlib import Path

import pytest

from live.deploy import GUARD, STRATEGY_MODULE, Broker, build_algorithm
from pipeline.runs import hash_code


def _strategy(tmp_path: Path) -> Path:
    s = tmp_path / "strategy"
    s.mkdir()
    (s / "main.py").write_text("class Strategy: pass\n")
    (s / "helpers.py").write_text("X = 1\n")
    return s


@pytest.mark.parametrize("broker", list(Broker))
def test_the_folder_holds_the_strategy_unchanged_behind_the_guard(
    tmp_path: Path, broker: Broker
) -> None:
    strategy = _strategy(tmp_path)
    out = build_algorithm(strategy, tmp_path / "out", broker)
    assert (out / STRATEGY_MODULE).read_bytes() == (strategy / "main.py").read_bytes()
    assert (out / "helpers.py").read_bytes() == (strategy / "helpers.py").read_bytes()
    assert (out / GUARD.name).read_bytes() == GUARD.read_bytes()
    main = (out / "main.py").read_text()
    assert f"guarded_model({broker.value}, self.algoverify_guard)" in main
    assert "{broker}" not in main
    assert sorted(p.name for p in out.iterdir()) == sorted(
        ["main.py", STRATEGY_MODULE, GUARD.name, "helpers.py"]
    )
    assert hash_code(strategy) != hash_code(out)  # the ledger records the strategy's own


def test_the_guard_is_set_before_the_strategy_initializes(tmp_path: Path) -> None:
    # Set after, LEAN replaces the fee and fill models the strategy put on its
    # contracts (found by running it: fills lost their slippage and commission).
    main = build_algorithm(_strategy(tmp_path), tmp_path / "o", Broker.SIMULATED) / "main.py"
    text = main.read_text()
    assert text.index("super().set_brokerage_model(") < text.index("super().initialize()")


@pytest.mark.parametrize("name", [STRATEGY_MODULE, GUARD.name])
def test_a_strategy_using_a_reserved_name_is_refused(tmp_path: Path, name: str) -> None:
    strategy = _strategy(tmp_path)
    (strategy / name).write_text("")
    with pytest.raises(ValueError, match="names the deployment needs"):
        build_algorithm(strategy, tmp_path / "out", Broker.SIMULATED)


def test_a_strategy_without_main_is_refused(tmp_path: Path) -> None:
    strategy = _strategy(tmp_path)
    (strategy / "main.py").unlink()
    with pytest.raises(ValueError, match=r"no main\.py"):
        build_algorithm(strategy, tmp_path / "out", Broker.SIMULATED)
