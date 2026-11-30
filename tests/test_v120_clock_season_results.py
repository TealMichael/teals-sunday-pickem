"""Regression: archived holiday awards appear in the same season board on AWTRIX."""
from datetime import datetime, timezone
from pathlib import Path
import ast

import pytest
from clock_broadcast import build_clock_snapshot, refresh_clock_snapshot
from gate4 import add_zero_point_players, build_season_standings
from season_results import season_results_with_turkey
from test_v107_sunday_clock import FakeClockStore

WEEK = {'id': 'w12', 'season': 2026, 'nfl_week': 12, 'data_status': 'LIVE'}
NOW = datetime(2026, 11, 29, 19, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def holiday(player, name, points, rank, fantasy, season=2026):
    return dict(event_id='turkey12', nfl_week=12, season=season, player_id=player,
                nickname_snapshot=name, emoji_snapshot='🏈', season_points=points,
                finish_rank=rank, weekly_score=fantasy, finalized_at='2026-11-27T14:00:00Z')


def test_clock_and_app_match_after_turkey_changes_rank_and_totals():
    store = FakeClockStore()
    baseline = build_clock_snapshot(store, WEEK, now=NOW)
    assert '1 Alpha 12 PTS' in baseline['season_text']
    store.special_results = [holiday('p2', 'Bravo', 12, 1, 90),
                             holiday('p1', 'Alpha', 7, 3, 80),
                             holiday('p3', 'Charlie', 9, 2, 85, season=2025)]
    # Exercise the actual app's season results import without importing Streamlit.
    ui = ast.parse((ROOT / 'gate4_ui.py').read_text())
    imports = [node for node in ui.body if isinstance(node, ast.ImportFrom)
               and node.module == 'season_results']
    scope = {}
    exec(compile(ast.Module(body=imports, type_ignores=[]), 'gate4_ui.py', 'exec'), scope)
    app_results = scope['_season_results_with_turkey'](store, 2026)
    standings = add_zero_point_players(build_season_standings(app_results), store.get_registered_players())
    assert [(r['nickname'], r['season_points']) for r in standings] == [('Bravo', 21), ('Alpha', 19), ('Charlie', 0)]
    updated = build_clock_snapshot(store, WEEK, now=NOW)
    assert updated['season_text'] == 'SEASON STANDINGS • 1 Bravo 21 PTS • 2 Alpha 19 PTS • 3 Charlie 0 PTS'
    assert ''.join(r['text'] for r in updated['season_rich']) == updated['season_text']
    assert {k: v for k, v in baseline.items() if k not in ('season_text', 'season_rich')} == {k: v for k, v in updated.items() if k not in ('season_text', 'season_rich')}
    assert store.special_reads == [2026, 2026, 2026]


def test_separate_same_week_awards_and_repeat_reads_do_not_duplicate():
    store = FakeClockStore()
    store.special_results = [holiday('p1', 'Alpha', 12, 1, 90)]
    weekly = [dict(holiday('p1', 'Alpha', 9, 2, 80), week_id='sunday12')]
    weekly[0].pop('event_id')
    for _ in range(2):
        combined = season_results_with_turkey(store, 2026, weekly_results=weekly)
        assert len(combined) == 2 and len(weekly) == 1
        row = build_season_standings(combined)[0]
        assert (row['season_points'], row['total_fantasy_points'], row['weeks']) == (21, 170, 2)


def test_refresh_persists_corrected_snapshot_and_preserves_previous_on_failure(caplog):
    store = FakeClockStore()
    store.get_clock_snapshot = lambda week_id: {'payload': store.snapshot} if store.snapshot else None
    store.upsert_clock_snapshot = lambda week_id, payload: setattr(store, 'snapshot', payload)
    assert refresh_clock_snapshot(store, WEEK, now=NOW) is not None
    store.special_results = [holiday('p2', 'Bravo', 12, 1, 90)]
    corrected = refresh_clock_snapshot(store, WEEK, now=NOW)
    assert corrected is store.snapshot and '1 Bravo 21 PTS' in corrected['season_text']
    def fail(name):
        raise RuntimeError('private provider error must not appear in logs')
    store.client.table = fail
    with caplog.at_level('WARNING', logger='clock_broadcast'):
        assert refresh_clock_snapshot(store, WEEK, now=NOW) is None
    assert store.snapshot is corrected
    assert 'Clock snapshot refresh failed for week w12 (RuntimeError)' in caplog.text
    assert 'private provider error' not in caplog.text


def test_turkey_fantasy_tiebreak_is_preserved_in_clock_rank():
    store = FakeClockStore()
    store.special_results = [holiday('p1', 'Alpha', 6, 4, 80),
                             holiday('p2', 'Bravo', 9, 2, 90)]
    # Both have 18 season points; Bravo wins on total fantasy points.
    snapshot = build_clock_snapshot(store, WEEK, now=NOW)
    assert '1 Bravo 18 PTS • 2 Alpha 18 PTS' in snapshot['season_text']


def test_native_clock_refresh_keeps_revision_fence_and_only_writes_snapshot(monkeypatch):
    import refresh_protocol
    store = FakeClockStore()
    store._refresh_protocol = True
    store.clear_week_cache = lambda: None
    store.get_week = lambda week_id: WEEK
    store.special_results = [holiday('p2', 'Bravo', 12, 1, 90)]
    calls = []
    def rpc(target, name, **kwargs):
        assert target is store
        calls.append((name, kwargs))
        return 42 if name == 'refresh_revision' else True
    monkeypatch.setattr(refresh_protocol, 'rpc', rpc)
    snapshot = refresh_clock_snapshot(store, WEEK, now=NOW)
    assert snapshot is not None and '1 Bravo 21 PTS' in snapshot['season_text']
    assert [name for name, _ in calls] == ['refresh_revision', 'refresh_edit']
    edit = calls[1][1]
    assert edit['p_expected_revision'] == 42
    assert edit['p_table'] == 'clock_snapshots' and edit['p_operation'] == 'upsert'
    assert edit['p_conflict'] == 'week_id' and edit['p_rows'][0]['payload'] == snapshot
