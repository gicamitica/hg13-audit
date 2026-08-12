from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .config import settings
from .timeutil import now_utc


@dataclass(slots=True, frozen=True)
class FilterResult:
    passed: bool
    reason: str


class TranscriptFilters:
    """Static migration filters plus per-START duplicate-name memory.

    Static rejects must never consume a name. Duplicate memory is committed only
    after a PAPER position is actually opened, so stale/RPC/dev/RugGuard failures
    cannot poison later candidates with the same name.
    """

    def __init__(self) -> None:
        self.seen_names: set[str] = set()

    @staticmethod
    def normalize_name(name: str) -> str:
        return " ".join((name or "").strip().casefold().split())

    def reset_session(self) -> None:
        self.seen_names.clear()

    def is_duplicate(self, name: str) -> bool:
        if not settings.skip_duplicate_names:
            return False
        normalized = self.normalize_name(name)
        return bool(normalized) and normalized in self.seen_names

    def mark_name(self, name: str) -> None:
        if not settings.skip_duplicate_names:
            return
        normalized = self.normalize_name(name)
        if normalized:
            self.seen_names.add(normalized)

    def evaluate(
        self,
        *,
        name: str,
        migration_utc: datetime,
        creator: str | None,
        dev_token_count: int | None,
        now: datetime | None = None,
    ) -> FilterResult:
        now = now or now_utc()
        normalized = self.normalize_name(name)

        if len((name or "").strip()) < settings.min_name_length:
            return FilterResult(False, f"name prea scurt (<{settings.min_name_length})")

        if normalized in settings.blacklist_exact_set:
            return FilterResult(False, f"blacklist exact: {normalized}")

        for word in settings.blacklist_words_set:
            if word in normalized:
                return FilterResult(False, f"blacklist keyword: {word}")

        if settings.ascii_names_only and not (name or "").isascii():
            return FilterResult(False, "nume non-ASCII")

        age_seconds = max(0.0, (now - migration_utc).total_seconds())
        if age_seconds > settings.migration_fresh_seconds:
            return FilterResult(
                False,
                f"migrare stale {age_seconds:.1f}s > {settings.migration_fresh_seconds:.0f}s",
            )

        if settings.require_dev_history:
            if not creator:
                return FilterResult(False, "creator/dev indisponibil")
            if dev_token_count is None:
                return FilterResult(False, "dev history indisponibil")

        if dev_token_count is not None and dev_token_count > settings.max_dev_tokens:
            return FilterResult(
                False,
                f"dev a lansat {dev_token_count} tokenuri > max {settings.max_dev_tokens}",
            )

        # Duplicate-name protection is deliberately not mutated here. The runtime
        # performs the duplicate check atomically immediately before BUY and marks
        # the name only after the PAPER position is committed successfully.
        dev_text = "?" if dev_token_count is None else str(dev_token_count)
        return FilterResult(True, f"PASS filters | dev tokens={dev_text} | fresh={age_seconds:.1f}s")
