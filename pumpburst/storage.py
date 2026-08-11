from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .models import ClosedTrade, Position


class SQLiteStore:
    """Small durable PAPER ledger.

    Strategy samples are intentionally ephemeral; open positions and closed trades
    survive process/server restarts.
    """

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS open_positions (
                position_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            )
            """
        )
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS closed_trades (
                position_id TEXT PRIMARY KEY,
                closed_utc TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        self._db.commit()

    @staticmethod
    def _position_payload(position: Position) -> str:
        value = asdict(position)
        value["opened_utc"] = position.opened_utc.isoformat()
        value["opened_local"] = position.opened_local.isoformat()
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    @staticmethod
    def _trade_payload(trade: ClosedTrade) -> str:
        value = asdict(trade)
        for key in ("opened_utc", "closed_utc", "opened_local", "closed_local"):
            value[key] = value[key].isoformat()
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    @staticmethod
    def _position_from_payload(payload: str) -> Position:
        value = json.loads(payload)
        value["opened_utc"] = datetime.fromisoformat(value["opened_utc"])
        value["opened_local"] = datetime.fromisoformat(value["opened_local"])
        return Position(**value)

    @staticmethod
    def _trade_from_payload(payload: str) -> ClosedTrade:
        value = json.loads(payload)
        for key in ("opened_utc", "closed_utc", "opened_local", "closed_local"):
            value[key] = datetime.fromisoformat(value[key])
        return ClosedTrade(**value)

    def save_position(self, position: Position) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO open_positions(position_id,payload) VALUES(?,?)",
                (position.position_id, self._position_payload(position)),
            )
            self._db.commit()

    def close_position(self, trade: ClosedTrade) -> None:
        with self._lock:
            self._db.execute("DELETE FROM open_positions WHERE position_id=?", (trade.position_id,))
            self._db.execute(
                "INSERT OR REPLACE INTO closed_trades(position_id,closed_utc,payload) VALUES(?,?,?)",
                (trade.position_id, trade.closed_utc.isoformat(), self._trade_payload(trade)),
            )
            self._db.commit()

    def load_positions(self) -> list[Position]:
        with self._lock:
            rows = self._db.execute("SELECT payload FROM open_positions").fetchall()
        return [self._position_from_payload(row[0]) for row in rows]

    def load_closed_trades(self, limit: int = 50) -> list[ClosedTrade]:
        with self._lock:
            rows = self._db.execute(
                "SELECT payload FROM closed_trades ORDER BY closed_utc DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._trade_from_payload(row[0]) for row in rows]

    def ledger_summary(self) -> tuple[float, int, int]:
        """Return realized P&L, closed count, win count across the full ledger."""
        with self._lock:
            rows = self._db.execute("SELECT payload FROM closed_trades").fetchall()
        realized = 0.0
        wins = 0
        for (payload,) in rows:
            value = json.loads(payload)
            pnl = float(value.get("pnl_usd", 0.0))
            realized += pnl
            if pnl > 0:
                wins += 1
        return realized, len(rows), wins

    def close(self) -> None:
        with self._lock:
            self._db.close()
