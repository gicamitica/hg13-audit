from __future__ import annotations

from collections import deque
from dataclasses import asdict
from datetime import datetime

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

        # Lifetime PAPER ledger totals. These survive START/STOP and process restarts.
        self.realized_pnl_total = 0.0
        self.closed_count_total = 0
        self.wins_total = 0

        # Current START-session totals. These are dashboard analytics only and do
        # not alter the durable PAPER ledger or available-cash accounting.
        self.session_realized_pnl_total = 0.0
        self.session_closed_count_total = 0
        self.session_wins_total = 0
        self.session_launch_count = 0
        self._session_launch_mints: set[str] = set()
        self._session_started_dt: datetime | None = None
        self.session_active = False

        self.feed_status = "idle"
        self.feed_error: str | None = None
        # feed_events is the current START-session unique-event count.
        # feed_events_total survives START/STOP inside the same process and also
        # counts unique late/paused feed deliveries that are intentionally ignored
        # by the current trading session.
        self.feed_events = 0
        self.feed_events_total = 0
        self.feed_session_started_utc: str | None = None
        self.last_feed_event_utc: str | None = None

    def attach_store(self, store: SQLiteStore) -> None:
        if self.store is not None:
            return
        self.store = store
        for position in store.load_positions():
            self.open_positions[position.position_id] = position
        self.closed_trades.clear()
        self.closed_trades.extend(store.load_closed_trades(limit=50))
        self.realized_pnl_total, self.closed_count_total, self.wins_total = store.ledger_summary()

    def set_feed_status(self, status: str, error: str | None = None) -> None:
        self.feed_status = status
        self.feed_error = error

    @staticmethod
    def _parse_utc(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    def reset_trading_session(self, *, started_utc: str | None = None) -> None:
        """Start clean session analytics without touching the durable PAPER ledger."""
        session_start = started_utc or iso_utc()
        self.feed_events = 0
        self.feed_session_started_utc = session_start
        self._session_started_dt = self._parse_utc(session_start) or now_utc()
        self.session_realized_pnl_total = 0.0
        self.session_closed_count_total = 0
        self.session_wins_total = 0
        self.session_launch_count = 0
        self._session_launch_mints.clear()
        self.session_active = True
        self.launches.clear()
        self.selected.clear()
        self.rejected.clear()

    def end_trading_session(self) -> None:
        """Freeze session counters at STOP while lifetime feed/ledger state continues."""
        self.session_active = False

    def note_feed_event(self, *, session: bool | None = None) -> None:
        """Count one unique feed delivery; active-session counting stops at STOP."""
        if session is None:
            session = self.session_active
        if session:
            self.feed_events += 1
        self.feed_events_total += 1
        self.last_feed_event_utc = iso_utc()

    def available_cash_usd(self) -> float:
        open_cost = sum(item.wallet_budget_usd for item in self.open_positions.values())
        return settings.paper_starting_balance_usd + self.realized_pnl_total - open_cost

    def upsert_launch(self, launch: LaunchView) -> None:
        is_new = launch.mint not in self.launches
        if self.session_active and is_new and launch.mint not in self._session_launch_mints:
            self._session_launch_mints.add(launch.mint)
            self.session_launch_count += 1

        self.launches[launch.mint] = launch
        self._remove_by_mint(self.selected, launch.mint)
        self._remove_by_mint(self.rejected, launch.mint)
        if launch.decision is Decision.SELECT:
            self.selected.appendleft(launch)
        elif launch.decision is Decision.REJECT:
            self.rejected.appendleft(launch)

    @staticmethod
    def _remove_by_mint(queue: deque[LaunchView], mint: str) -> None:
        kept = [item for item in queue if item.mint != mint]
        queue.clear()
        queue.extend(kept)

    def add_position(self, position: Position) -> None:
        self.open_positions[position.position_id] = position
        if self.store is not None:
            self.store.save_position(position)

    def _belongs_to_current_session(self, opened_utc: datetime) -> bool:
        return bool(self._session_started_dt is not None and opened_utc >= self._session_started_dt)

    def close_position(self, trade: ClosedTrade) -> None:
        self.open_positions.pop(trade.position_id, None)
        self.closed_trades.appendleft(trade)

        self.realized_pnl_total += trade.pnl_usd
        self.closed_count_total += 1
        if trade.pnl_usd > 0:
            self.wins_total += 1

        if self._belongs_to_current_session(trade.opened_utc):
            self.session_realized_pnl_total += trade.pnl_usd
            self.session_closed_count_total += 1
            if trade.pnl_usd > 0:
                self.session_wins_total += 1

        if self.store is not None:
            self.store.close_position(trade)

    @staticmethod
    def _marked_value(position: Position) -> float:
        value = position.metadata.get("mark_net_usd")
        if isinstance(value, (int, float)):
            return max(0.0, float(value))
        # A just-opened position may not have received its first mark yet.
        # Use cost temporarily rather than showing a fictitious instant loss.
        return position.wallet_budget_usd

    def dashboard(self) -> dict:
        now = now_utc()
        launches = sorted(self.launches.values(), key=lambda item: item.launch_utc, reverse=True)[:30]

        # Lifetime/current-ledger values retained for executor accounting and history.
        open_cost = sum(item.wallet_budget_usd for item in self.open_positions.values())
        open_value = sum(self._marked_value(item) for item in self.open_positions.values())
        unrealized_pnl = open_value - open_cost
        starting_balance = settings.paper_starting_balance_usd
        cash_balance = starting_balance + self.realized_pnl_total - open_cost
        total_pnl = self.realized_pnl_total + unrealized_pnl
        equity = cash_balance + open_value

        # Session-only values are based exclusively on positions opened after the
        # latest START. This prevents historical ledger totals from polluting the
        # live experiment's P&L, win rate, and trade counts.
        session_positions = [
            item
            for item in self.open_positions.values()
            if self._belongs_to_current_session(item.opened_utc)
        ]
        session_open_cost = sum(item.wallet_budget_usd for item in session_positions)
        session_open_value = sum(self._marked_value(item) for item in session_positions)
        session_unrealized_pnl = session_open_value - session_open_cost
        session_total_pnl = self.session_realized_pnl_total + session_unrealized_pnl
        session_cash_balance = (
            starting_balance + self.session_realized_pnl_total - session_open_cost
        )
        session_equity = session_cash_balance + session_open_value
        session_losses = self.session_closed_count_total - self.session_wins_total
        lifetime_losses = self.closed_count_total - self.wins_total

        return {
            "mode": settings.mode,
            "strategy": settings.strategy,
            "launchpad": settings.launchpad,
            "timezone": settings.display_timezone,
            "now_utc": iso_utc(now),
            "now_local": iso_local(now),
            "trade_size_usd": settings.trade_size_usd,
            "buy_amount_sol": settings.buy_amount_sol,
            "slippage_pct": settings.slippage_pct,
            "cooldown_seconds": settings.cooldown_seconds,
            "feed": {
                "status": self.feed_status,
                "error": self.feed_error,
                "events": self.feed_events,
                "events_since_start": self.feed_events,
                "events_total": self.feed_events_total,
                "session_launches": self.session_launch_count,
                "session_active": self.session_active,
                "session_started_utc": self.feed_session_started_utc,
                "last_event_utc": self.last_feed_event_utc,
            },
            "financial": {
                # Existing fields remain lifetime/current-ledger for compatibility.
                "starting_balance_usd": starting_balance,
                "cash_balance_usd": cash_balance,
                "open_cost_usd": open_cost,
                "open_value_usd": open_value,
                "open_capital_usd": open_value,
                "unrealized_pnl_usd": unrealized_pnl,
                "realized_pnl_usd": self.realized_pnl_total,
                "total_pnl_usd": total_pnl,
                "equity_usd": equity,
                "open_positions_count": len(self.open_positions),
                "closed_trades_count": self.closed_count_total,
                "wins": self.wins_total,
                "losses": lifetime_losses,
                "win_rate_pct": (
                    self.wins_total / self.closed_count_total * 100
                    if self.closed_count_total
                    else None
                ),
                # Explicit lifetime aliases make the API semantics unambiguous.
                "lifetime_realized_pnl_usd": self.realized_pnl_total,
                "lifetime_total_pnl_usd": total_pnl,
                "lifetime_closed_trades_count": self.closed_count_total,
                "lifetime_wins": self.wins_total,
                "lifetime_losses": lifetime_losses,
                # Session-only experiment metrics shown by the dashboard.
                "session_cash_balance_usd": session_cash_balance,
                "session_open_cost_usd": session_open_cost,
                "session_open_value_usd": session_open_value,
                "session_unrealized_pnl_usd": session_unrealized_pnl,
                "session_realized_pnl_usd": self.session_realized_pnl_total,
                "session_total_pnl_usd": session_total_pnl,
                "session_equity_usd": session_equity,
                "session_open_positions_count": len(session_positions),
                "session_closed_trades_count": self.session_closed_count_total,
                "session_wins": self.session_wins_total,
                "session_losses": session_losses,
                "session_win_rate_pct": (
                    self.session_wins_total / self.session_closed_count_total * 100
                    if self.session_closed_count_total
                    else None
                ),
            },
            "new": [self._launch_json(item, now) for item in launches],
            "selected": [self._launch_json(item, now) for item in self.selected],
            "rejected": [self._launch_json(item, now) for item in self.rejected],
            "open_positions": [self._position_json(item) for item in self.open_positions.values()],
            "closed_trades": [item.as_json() for item in self.closed_trades],
            # Backward-compatible top-level P&L remains lifetime/current-ledger.
            "paper_pnl_usd": total_pnl,
            "session_pnl_usd": session_total_pnl,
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
