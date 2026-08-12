from __future__ import annotations

from dataclasses import dataclass

from .timeutil import iso_utc


@dataclass(slots=True)
class TradingControl:
    """Manual entry gate with a monotonic generation.

    Feeds and exits remain online while entries are paused.  Every START/STOP
    increments ``generation`` so a candidate that began under an older control
    state can never open after a STOP, including a fast STOP -> START sequence.
    A fresh process always starts PAUSED by design.
    """

    enabled: bool = False
    changed_utc: str | None = None
    started_utc: str | None = None
    generation: int = 0

    def start(self) -> None:
        now = iso_utc()
        self.generation += 1
        self.enabled = True
        self.changed_utc = now
        self.started_utc = now

    def stop(self) -> None:
        self.generation += 1
        self.enabled = False
        self.changed_utc = iso_utc()

    def as_json(self) -> dict:
        return {
            "enabled": self.enabled,
            "status": "RUNNING" if self.enabled else "PAUSED",
            "changed_utc": self.changed_utc,
            "started_utc": self.started_utc,
            "generation": self.generation,
        }


trading_control = TradingControl()
