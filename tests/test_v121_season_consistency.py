"""Real newsletter loading and ticker rendering share archived championship inputs."""
from datetime import datetime, timezone
from pathlib import Path
import ast
import hashlib

import pytest
import newsletter
from clock_broadcast import build_clock_snapshot
from gate4 import add_zero_point_players, build_season_standings
from season_results import season_results_with_turkey
from test_v107_sunday_clock import FakeClockStore
from test_v120_clock_season_results import holiday


def result(player, name, week, points, rank, score):
    return dict(player_id=player, nickname_snapshot=name, season=2026, nfl_week=week,
                week_id=f'w{week}', season_points=points, finish_rank=rank, weekly_score=score)


class Store(FakeClockStore):
    def __init__(self):
        super().__init__()
        self.sundays = [result('p1', 'Alpha', 11, 12, 1, 100),
                        result('p2', 'Bravo', 11, 9, 2, 90),
                        result('p1', 'Alpha', 12, 9, 2, 80),
                        result('p2', 'Bravo', 12, 12, 1, 90)]
        self.special_results = [holiday('p2', 'Bravo', 12, 1, 110),
                                holiday('p1', 'Alpha', 7, 3, 75),
                                holiday('p3', 'Charlie', 12, 1, 120, season=2025)]
        self.week_reads = []
    def get_weekly_results(self, season=None):
        self.week_reads.append(season)
        return list(self.sundays)
    def get_week_by_season_week(self, season, week):
        return dict(id=f'w{week}', season=season, nfl_week=week)
    def get_full_week_pool(self, week_id):
        return []


def render(data):
    return newsletter.build_tuesday_newsletter(**data, lineup_url='https://example.com')


def test_newsletter_season_matches_app_and_ticker_but_weekly_stays_sunday_only():
    store = Store()
    current = dict(id='w13', season=2026, nfl_week=13, data_status='LIVE')
    data = newsletter.load_newsletter_data(store, current)
    assert store.week_reads == [2026] and store.special_reads == [2026]
    assert len(data['final_results']) == 2 and len(data['season_results']) == 6
    text = render(data)
    assert 'Week 12 Final' in text
    assert '🏆 Week 12: 1 Bravo 90.0 • 2 Alpha 80.0' in text
    assert '📈 Season Top 5: 1 Bravo 33 pts • 2 Alpha 28 pts • 3 Charlie 0 pts' in text
    assert 'Week 13 lineup:' in text
    assert 'moved into the season lead' not in text  # Bravo took the lead at Thanksgiving.
    assert 'back-to-back weekly wins' not in text
    board = add_zero_point_players(build_season_standings(season_results_with_turkey(store, 2026)), store.get_registered_players())
    assert [(r['nickname'], r['season_points']) for r in board] == [('Bravo', 33), ('Alpha', 28), ('Charlie', 0)]
    ticker = build_clock_snapshot(store, current, now=datetime(2026, 12, 6, 19, tzinfo=timezone.utc))
    assert ticker['season_text'] == 'SEASON STANDINGS • 1 Bravo 33 PTS • 2 Alpha 28 PTS • 3 Charlie 0 PTS'
    assert render(newsletter.load_newsletter_data(store, current)) == text


def test_future_holiday_does_not_change_previous_sunday_recap():
    store = Store()
    store.sundays = store.sundays[:2]
    data = newsletter.load_newsletter_data(store, dict(id='w12', season=2026, nfl_week=12))
    assert len(data['season_results']) == 2
    text = render(data)
    assert 'Week 11 Final' in text and '1 Alpha 12 pts • 2 Bravo 9 pts' in text


def test_prior_holiday_win_is_not_a_prior_sunday_win():
    store = Store()
    store.special_results[0]['nfl_week'] = 11
    store.special_results[1]['nfl_week'] = 11
    data = newsletter.load_newsletter_data(store, dict(season=2026, nfl_week=13))
    assert 'back-to-back weekly wins' not in render(data)


def test_sunday_can_still_change_leader_after_thanksgiving():
    store = Store()
    store.sundays[2] = result('p1', 'Alpha', 12, 12, 1, 95)
    store.sundays[3] = result('p2', 'Bravo', 12, 9, 2, 90)
    store.special_results[1]['season_points'] = 9
    # Before Sunday Bravo 21 / Alpha 21, Bravo leads by fantasy tiebreak.
    # After Sunday Alpha 33 / Bravo 30, but Alpha also won Week 11; the
    # existing higher-priority back-to-back story should remain intact.
    data = newsletter.load_newsletter_data(store, dict(season=2026, nfl_week=13))
    assert 'Alpha made it back-to-back weekly wins' in render(data)
    store.sundays[0]['finish_rank'] = 2
    data = newsletter.load_newsletter_data(store, dict(season=2026, nfl_week=13))
    assert 'Alpha moved into the season lead with 33 points after Week 12.' in render(data)


def test_special_results_read_failure_does_not_generate_incomplete_newsletter():
    store = Store()
    def fail(name):
        raise RuntimeError('read failed')
    store.client.table = fail
    with pytest.raises(RuntimeError):
        newsletter.load_newsletter_data(store, dict(season=2026, nfl_week=13))


def test_draft_fingerprint_changes_for_holiday_correction_and_logic_upgrade():
    src = (Path(__file__).resolve().parents[1] / 'gate5_ui.py').read_text()
    node = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == '_newsletter_source_fingerprint')
    scope = {'Any': object, 'hashlib': hashlib, '_newsletter': newsletter}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'gate5_ui.py', 'exec'), scope)
    fingerprint = scope[node.name]
    store = Store()
    current = dict(season=2026, nfl_week=13)
    data = newsletter.load_newsletter_data(store, current)
    original = fingerprint(data, 'url')
    store.special_results[0]['season_points'] = 9
    changed = newsletter.load_newsletter_data(store, current)
    assert fingerprint(changed, 'url') != original
    assert fingerprint(data, 'url') == original
