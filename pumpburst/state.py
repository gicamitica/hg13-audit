from __future__ import annotations

from collections import deque
from dataclasses import asdict

from .config import settings
from .models import ClosedTrade, Decision, LaunchView, Position
from .timeutil import iso_local, iso_utc, now_utc


class RuntimeState:
    def __init__(self) -> None:
        self.launches: dict[str, LaunchView] = {}
        self.selected: deque[LaunchView] = deque(maxlen=30)
        self.rejected: deque[LaunchView] = deque(maxlen=30)
        self.open_positions: dict[str, Position] = {}
        self.closed_trades: deque[ClosedTrade] = deque(maxlen=50)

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

    def close_position(self, trade: ClosedTrade) -> None:
        self.open_positions.pop(trade.position_id, None)
        self.closed_trades.appendleft(trade)

    def dashboard(self) -> dict:
        now = now_utc()
        launches = sorted(self.launches.values(), key=lambda item: item.launch_utc, reverse=True)[:30]
        realized_pnl = sum(item.pnl_usd for item in self.closed_trades)
        open_capital = sum(item.wallet_budget_usd for item in self.open_positions.values())
        closed_count = len(self.closed_trades)
        wins = sum(1 for item in self.closed_trades if item.pnl_usd > 0)
        starting_balance = settings.paper_starting_balance_usd
        cash_balance = None
        if starting_balance is not None:
            cash_balance = starting_balance + realized_pnl - open_capital

        return {
            "mode": settings.mode,
            "timezone": settings.display_timezone,
            "now_utc": iso_utc(now),
            "now_local": iso_local(now),
            "trade_size_usd": settings.trade_size_usd,
            "financial": {
                "starting_balance_usd": starting_balance,
                "cash_balance_usd": cash_balance,
                "open_capital_usd": open_capital,
                "realized_pnl_usd": realized_pnl,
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
