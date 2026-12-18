"""Why a deployment stopped (decision 0051). Its own module so the trading files need
nothing from the ledger, and the hand-over program can carry it (decision 0063)."""

from enum import StrEnum


class StopReason(StrEnum):
    FINISHED = "finished"  # the strategy's own end, or the engine's end of data
    RISK_BREACH = "risk_breach"  # the guard flattened and stopped it
    KILL_SWITCH = "kill_switch"  # the owner's kill switch
    ERROR = "error"  # it could not run or finish cleanly
    CANCELLED = "cancelled"  # interrupted on this machine
