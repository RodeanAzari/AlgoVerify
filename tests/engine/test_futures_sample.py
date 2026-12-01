"""Phase A0 exit test: a sample futures backtest runs from one command (docs/12).

Why it matters: A0 must show LEAN running futures in the sandbox on data we wrote, not
on the licensed sample data in the image. The writer must follow LEAN's layout exactly:
any file LEAN asks for and cannot find fails the run (engine/runner.py), so the data is
complete or the run is an error. The fills must follow from the synthetic quotes, so
the test knows LEAN read our bars and not something else.

The LEAN test needs Docker and the pinned image and is marked ``lean``.
"""

import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.futures_sample import (
    CASH,
    END,
    SEED,
    START,
    fills_pnl,
    main,
    minute_bars,
    run_sample,
    write_lean_futures,
)
from engine.runner import FUTURES_CME_MOUNT, Limits, docker_command

NY = ZoneInfo("America/New_York")
TICK = Decimal("0.25")


def test_bars_lie_inside_cme_sessions() -> None:
    bars = minute_bars(np.random.default_rng(SEED), date(2024, 1, 2), date(2024, 1, 19))
    local = bars["time"].dt.tz_convert(NY)
    assert not (local.dt.hour == 17).any()  # the daily 17:00-18:00 break
    assert not (local.dt.weekday == 5).any()  # Saturday
    sunday = local[local.dt.weekday == 6]
    assert (sunday.dt.hour >= 18).all()  # the week opens Sunday 18:00
    # 15 January 2024 (Martin Luther King Day): the session closes at 13:00 New York.
    mlk = local[(local.dt.date == date(2024, 1, 15)) & (local.dt.hour < 17)]
    assert mlk.max() == pd.Timestamp("2024-01-15 12:59", tz=NY)
    assert (bars["high"] >= bars[["open", "close"]].max(axis=1)).all()
    assert (bars["low"] <= bars[["open", "close"]].min(axis=1)).all()


def test_files_follow_leans_futures_layout(tmp_path: Path) -> None:
    bars = minute_bars(np.random.default_rng(SEED), date(2024, 1, 2), date(2024, 1, 3))
    cme = write_lean_futures(bars, tmp_path)
    minute = cme / "minute/es"
    with zipfile.ZipFile(minute / "20240102_trade.zip") as z:
        assert z.namelist() == ["20240102_es_minute_trade_202403.csv"]
        first = z.read(z.namelist()[0]).decode().splitlines()[0]
    # 2 January 00:00 UTC is 1 January 19:00 New York, an hour into the session.
    row = bars[bars["time"] == pd.Timestamp("2024-01-02", tz="UTC")].iloc[0]
    assert first.split(",")[0] == "0"
    assert Decimal(first.split(",")[4]) == Decimal(int(row["close"])) * TICK
    with zipfile.ZipFile(minute / "20240102_quote.zip") as z:
        quote = z.read(z.namelist()[0]).decode().splitlines()[0].split(",")
    assert Decimal(quote[9]) - Decimal(quote[4]) == TICK  # ask close one tick over bid
    oi = sorted(p.name for p in minute.glob("*_openinterest.zip"))
    assert oi == ["20240101_openinterest.zip", "20240102_openinterest.zip",
                  "20240103_openinterest.zip", "20240104_openinterest.zip"]  # fmt: skip
    assert (cme / "margins/ES.csv").read_text().startswith("date,initial,maintenance\n")


def test_written_bytes_depend_only_on_the_seed(tmp_path: Path) -> None:
    def write(folder: str) -> dict[str, bytes]:
        bars = minute_bars(np.random.default_rng(SEED), date(2024, 1, 2), date(2024, 1, 3))
        cme = write_lean_futures(bars, tmp_path / folder)
        return {p.name: p.read_bytes() for p in sorted((cme / "minute/es").iterdir())}

    assert write("a") == write("b")


def test_futures_data_is_mounted_over_the_image_futures_folder() -> None:
    cmd = docker_command(data=Path("/d"), algorithm=Path("/a"), config=Path("/c.json"),
                         results=Path("/r"), limits=Limits(),
                         data_mount=FUTURES_CME_MOUNT)  # fmt: skip
    assert "/d:/Lean/Data/future/cme:ro" in cmd
    assert not any(m.startswith("/d:/Lean/Data/equity") for m in cmd)


@pytest.mark.lean
def test_sample_runs_and_fills_follow_the_synthetic_quotes(tmp_path: Path) -> None:
    out = run_sample(tmp_path / "s")
    bars = minute_bars(np.random.default_rng(SEED), START, END)
    closes = dict(zip(bars["time"], bars["close"].astype(int), strict=True))

    def close_before(t: pd.Timestamp) -> Decimal:
        return Decimal(closes[t - pd.Timedelta(minutes=1)]) * TICK

    times = [pd.Timestamp(f.time_utc) for f in out.fills]
    assert [f.quantity for f in out.fills] == [Decimal(1), Decimal(-1)] * (len(out.fills) // 2)
    for f, t in zip(out.fills, times, strict=True):
        if f.quantity > 0:  # bought at the ask, at 10:00 New York
            assert t.tz_convert(NY).strftime("%H:%M") == "10:00"
            assert f.price == close_before(t) + TICK
        else:  # sold at the bid of the minute before
            assert f.price == close_before(t)
    sessions = {t.tz_convert(NY).date() for t, f in zip(times, out.fills, strict=True)
                if f.quantity > 0}  # fmt: skip
    assert len(sessions) == 43  # every CME session of January and February 2024
    assert out.equity[-1][1] == CASH + fills_pnl(out)


@pytest.mark.lean
def test_one_command_reports_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "cmd")]) == 0
    assert "Synthetic data, not market data." in capsys.readouterr().out
