from __future__ import annotations

from dataclasses import dataclass

from .timeutil import iso_utc


@dataclass(slots=True)
class TradingControl:
    """Manual entry gate.

    The process/feed may stay online while entries are paused. Exits are never
    blocked by this control so an already-open PAPER position remains protected.
    A fresh process always starts PAUSED by design.
    """

    enabled: bool = False
    changed_utc: str | None = None

    def start(self) -> None:
        self.enabled = True
        self.changed_utc = iso_utc()

    def stop(self) -> None:
        self.enabled = False
        self.changed_utc = iso_utc()

    def as_json(self) -> dict:
        return {
            "enabled": self.enabled,
            "status": "RUNNING" if self.enabled else "PAUSED",
            "changed_utc": self.changed_utc,
        }


trading_control = TradingControl()
