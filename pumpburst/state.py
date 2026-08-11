from __future__ import annotations

from collections import deque
from dataclasses import asdict

from .config import settings
from .models import ClosedTrade, Decision, LaunchView, Position
from .storage import SQLiteStore
from .timeutil import iso_local, iso_utc, now_utc


class RuntimeState:
    def __init__(self) -> None:
        self.launches: dict[str, LaunchView] = {}
        self.selected: deque[LaunchView] = deque(maxlen=30)
        self.rejected: deque[LaunchView] = deque(maxlen=30)
        self.open_positions: dict[str, Position] = {}
        self.closed_trades: deque[ClosedTrade] = deque(maxlen=50)
        self.store: SQLiteStore | None = None
        self.feed_status = "idle"
        self.feed_error: str | None = None
        self.feed_events = 0
        self.last_feed_event_utc: str | None = None

    def attach_store(self, store: SQLiteStore) -> None:
        if self.store is not None:
            return
        self.store = store
        for position in store.load_positions():
            self.open_positions[position.position_id] = position
        self.closed_trades.clear()
        self.closed_trades.extend(store.load_closed_trades(limit=50))

    def set_feed_status(self, status: str, error: str | None = None) -> None:
        self.feed_status = status
        self.feed_error = error

    def note_feed_event(self) -> None:
        self.feed_events += 1
        self.last_feed_event_utc = iso_utc()

    def available_cash_usd(self) -> float:
        realized_pnl = sum(item.pnl_usd for item in self.closed_trades)
        open_capital = sum(item.wallet_budget_usd for item in self.open_positions.values())
        return settings.paper_starting_balance_usd + realized_pnl - open_capital

    def upsert_launch(self, launch: LaunchView) -> None:
        self.launches[launch.mint] = launch
        if launch.decision is Decision.SELECT:
            self._replace_by_mint(self.selected, launch)
        elif launch.decision is Decision.REJECT:
            self._replace_by_mint(self.rejected, launch)

    @staticmethod
    def _replace_by_mint(queue: deque[LaunchView], launch: LaunchView) -> None:
        kept = [item for item in queue if item.mint != launch.mint]
        queue.clear()
        queue.extend(kept)
        queue.appendleft(launch)

    def add_position(self, position: Position) -> None:
        self.open_positions[position.position_id] = position
        if self.store is not None:
            self.store.save_position(position)

    def close_position(self, trade: ClosedTrade) -> None:
        self.open_positions.pop(trade.position_id, None)
        self.closed_trades.appendleft(trade)
        if self.store is not None:
            self.store.close_position(trade)

    def dashboard(self) -> dict:
        now = now_utc()
        launches = sorted(self.launches.values(), key=lambda item: item.launch_utc, reverse=True)[:30]
        realized_pnl = sum(item.pnl_usd for item in self.closed_trades)
        open_capital = sum(item.wallet_budget_usd for item in self.open_positions.values())
        closed_count = len(self.closed_trades)
        wins = sum(1 for item in self.closed_trades if item.pnl_usd > 0)
        starting_balance = settings.paper_starting_balance_usd
        cash_balance = starting_balance + realized_pnl - open_capital

        return {
            "mode": settings.mode,
            "timezone": settings.display_timezone,
            "now_utc": iso_utc(now),
            "now_local": iso_local(now),
            "trade_size_usd": settings.trade_size_usd,
            "feed": {
                "status": self.feed_status,
                "error": self.feed_error,
                "events": self.feed_events,
                "last_event_utc": self.last_feed_event_utc,
            },
            "financial": {
                "starting_balance_usd": starting_balance,
                "cash_balance_usd": cash_balance,
                "open_capital_usd": open_capital,
                "realized_pnl_usd": realized_pnl,
                "equity_usd": starting_balance + realized_pnl,
                "open_positions_count": len(self.open_positions),
                "closed_trades_count": closed_count,
                "wins": wins,
                "losses": closed_count - wins,
                "win_rate_pct": (wins / closed_count * 100) if closed_count else None,
            },
            "new": [self._launch_json(item, now) for item in launches],
            "selected": [self._launch_json(item, now) for item in self.selected],
            "rejected": [self._launch_json(item, now) for item in self.rejected],
            "open_positions": [self._position_json(item) for item in self.open_positions.values()],
            "closed_trades": [item.as_json() for item in self.closed_trades],
            "paper_pnl_usd": realized_pnl,
        }

    @staticmethod
    def _launch_json(launch: LaunchView, now) -> dict:
        value = launch.as_json()
        value["age_ms"] = max(0, int((now - launch.launch_utc).total_seconds() * 1000))
        return value

    @staticmethod
    def _position_json(position: Position) -> dict:
        value = asdict(position)
        value["opened_utc"] = position.opened_utc.isoformat(timespec="milliseconds")
        value["opened_local"] = position.opened_local.isoformat(timespec="milliseconds")
        return value


runtime_state = RuntimeState()
