"""Nothing in the product imports ``live/`` (CLAUDE.md rule 16; docs/12-owner-first.md).

Why it matters: live trading is the owner's alone. If ``api/``, ``pipeline/`` or
``engine/`` imported it, broker code could become reachable from the customer product.
The check reads every Python file's imports, including imports inside functions and
``importlib.import_module("live...")`` with a literal name.
"""

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PRODUCT = ("api", "pipeline", "engine", "ai")


def imports_live(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute | ast.Name)
            and (node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id)
            in ("import_module", "__import__")
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            names = [node.args[0].value]
        if any(n == "live" or n.startswith("live.") for n in names):
            return True
    return False


def test_no_product_code_imports_live() -> None:
    files = [p for d in PRODUCT if (REPO / d).is_dir() for p in (REPO / d).rglob("*.py")]
    scanned = {p.relative_to(REPO).as_posix() for p in files}
    assert {"pipeline/runs.py", "api/reads.py", "engine/runner.py"} <= scanned
    offenders = [str(p.relative_to(REPO)) for p in files if imports_live(p.read_text())]
    assert offenders == []


@pytest.mark.parametrize(
    "source",
    [
        "import live",
        "import live.kill as k",
        "from live import deploy",
        "from live.ledger import record_started",
        "def f():\n    from live.simulated import run",
        "import importlib\nimportlib.import_module('live.kill')",
        "__import__('live')",
    ],
)
def test_the_check_sees_each_way_of_importing_live(source: str) -> None:
    assert imports_live(source)


@pytest.mark.parametrize(
    "source",
    ["import liveness", "from pipeline.live_view import x", "from . import live", "x = 'live'"],
)
def test_the_check_ignores_names_that_are_not_the_module(source: str) -> None:
    assert not imports_live(source)
