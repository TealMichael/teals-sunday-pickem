"""Shared finalized season-award inputs for the app and AWTRIX clock."""
from __future__ import annotations

from typing import Any

SPECIAL_RESULTS_VERSION = 2


def season_results_with_turkey(
    store, season: int, *, weekly_results: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Combine separate archived Sunday and holiday rounds exactly once.

    Both tables have unique round/player keys. Do not deduplicate by NFL week:
    Thanksgiving and Sunday Week 12 intentionally earn separate awards.
    No live lineups, ESPN requests, writes or fallback to incomplete results.
    Callers with existing Sunday archives can reuse them for Sunday-only stats.
    """
    from turkey_bowl import TurkeyBowlService

    regular = store.get_weekly_results(season=season) if weekly_results is None else weekly_results
    return list(regular) + TurkeyBowlService(store).results(season=season, all_events=True)
