"""Build the folder a deployment runs: the strategy, unchanged, with the risk guard in
front (docs/12-owner-first.md, "Paper and live trading"; decision 0051).

The strategy's ``main.py`` is copied as ``algoverify_strategy.py``, the guard as
``algoverify_guard.py``, and a fixed ``main.py`` subclasses the strategy's ``Strategy``:
its ``initialize`` sets the guarded brokerage model, then runs the strategy's (before,
so the strategy's own fee and fill models on its contracts stay; setting a model later
replaces them), and refuses any other brokerage model. Its ``on_data``
lets the guard check the session's loss and the kill switch before the strategy sees
the slice. The strategy's own code hash is what the ledger records as the code run;
the guard's hash is recorded beside it.
"""

import shutil
from enum import StrEnum
from pathlib import Path

GUARD = Path(__file__).resolve().parent / "lean" / "algoverify_guard.py"
STRATEGY_MODULE = "algoverify_strategy.py"
_RESERVED = {STRATEGY_MODULE, GUARD.name}


class Broker(StrEnum):
    """Whose brokerage model the guard wraps: LEAN's simulated broker, or IBKR's."""

    SIMULATED = "DefaultBrokerageModel"
    IBKR = "InteractiveBrokersBrokerageModel"


_MAIN = """\
# Written by live/deploy.py: the strategy, unchanged, with the risk guard in front.
from AlgorithmImports import *  # noqa: F403

from algoverify_guard import Guard, guarded_model
from algoverify_strategy import Strategy as _Strategy

for _name in ("Initialize", "OnData"):
    if _name in vars(_Strategy):
        raise TypeError("the guard needs the strategy's handlers in snake_case")


class Strategy(_Strategy):
    def initialize(self) -> None:
        self.algoverify_guard = Guard(self)
        super().set_brokerage_model(guarded_model({broker}, self.algoverify_guard))
        super().initialize()

    def set_brokerage_model(self, *args) -> None:
        raise TypeError("the guard sets the brokerage model")

    SetBrokerageModel = set_brokerage_model

    def on_data(self, data) -> None:
        self.algoverify_guard.check()
        if self.algoverify_guard.stopping is None:
            inner = getattr(super(), "on_data", None)
            if inner is not None:
                inner(data)
"""


def build_algorithm(strategy: Path, out: Path, broker: Broker) -> Path:
    """Write the deployed algorithm folder at ``out`` (which must not exist)."""
    if not (strategy / "main.py").is_file():
        raise ValueError("the strategy folder has no main.py")
    clash = sorted(p.name for p in strategy.iterdir() if p.name in _RESERVED)
    if clash:
        raise ValueError(f"the strategy folder uses names the deployment needs: {clash}")
    shutil.copytree(strategy, out, symlinks=True)
    (out / "main.py").rename(out / STRATEGY_MODULE)
    shutil.copyfile(GUARD, out / GUARD.name)
    (out / "main.py").write_text(_MAIN.replace("{broker}", broker.value))
    return out
