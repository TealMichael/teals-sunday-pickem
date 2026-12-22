"""Winner and loser awards appear beside names without touching Sunday scoring.

Run the pure presentation/season rule helpers in isolation; this test doesn't
require Streamlit or Supabase access, so it can run offline and on GitHub.
"""
from __future__ import annotations

import ast
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = (ROOT / "gate4_ui.py").read_text(encoding="utf-8")


def _helpers(service):
    needed = {
        "_turkey_badge_ids", "_turkey_loser_badge_ids", "_award_badges_html",
        "_award_badges_markdown", "_badged_name_html", "_badge_name_map",
    }
    module = ast.parse(UI)
    functions = [node for node in module.body if isinstance(node, ast.FunctionDef) and node.name in needed]
    assert {f.name for f in functions} == needed
    program = ast.Module(body=functions, type_ignores=[])
    namespace = {
        "_turkey_service": lambda store: service,
        "trophy_badge_html": lambda: '<img alt="winner" />',
        "loser_badge_html": lambda: '<img alt="loser" />',
        "trophy_badge_markdown": lambda: '![winner](data:image/png;base64,AA)',
        "loser_badge_markdown": lambda: '![loser](data:image/png;base64,AA)',
        "escape": escape,
        "set": set,
        "Any": object,
    }
    # Make runtime annotations lazy in extracted code.
    import __future__
    code = compile(program, "gate4_ui.py", "exec", flags=__future__.annotations.compiler_flag)
    exec(code, namespace)
    return namespace


class Service:
    def __init__(self):
        self.reads = []
    def results(self, *, season=None):
        self.reads.append(("results", season))
        if season == 2026:
            return [
                {"player_id": "mike", "is_champion": True},
                {"player_id": "jenny", "is_champion": False},
                {"player_id": "cassidy", "is_champion": False},
            ]
        return []
    def next_season_champions(self, season):
        self.reads.append(("next", season))
        return {"mike"}
    def loser_badge_ids(self, season):
        self.reads.append(("loser", season))
        return {"cassidy"} if season == 2026 else set()


def test_both_awards_visible_in_current_season_and_winner_keeps_next_year_trophy():
    service = Service()
    funcs = _helpers(service)
    assert funcs["_turkey_badge_ids"](None, 2025) == set()
    assert funcs["_turkey_badge_ids"](None, 2026) == {"mike"}
    assert funcs["_turkey_loser_badge_ids"](None, 2026) == {"cassidy"}
    assert funcs["_turkey_badge_ids"](None, 2027) == {"mike"}
    assert funcs["_turkey_loser_badge_ids"](None, 2027) == set()
    assert ("results", 2026) in service.reads
    assert ("next", 2027) in service.reads


def test_badges_render_after_nickname_as_real_icons_and_escape_untrusted_names():
    functions = _helpers(Service())
    badges = functions["_badged_name_html"]
    winner = badges("Mike T.", "mike", trophy_ids={"mike"}, loser_ids={"cassidy"})
    loser = badges("Cassidy", "cassidy", trophy_ids={"mike"}, loser_ids={"cassidy"})
    assert winner == 'Mike T.<img alt="winner" />'
    assert loser == 'Cassidy<img alt="loser" />'
    assert badges('<script>x</script>', 'jenny', trophy_ids={'mike'}, loser_ids={'cassidy'}) == '&lt;script&gt;x&lt;/script&gt;'
    mixed = badges('Shared', 'mike', trophy_ids={'mike'}, loser_ids={'mike'})
    assert mixed.index('alt="winner"') < mixed.index('alt="loser"')
    lookup = functions["_badge_name_map"]([{"nickname":"Mike T.","player_id":"mike"}],trophy_ids={"mike"})
    assert lookup('mike t.') == 'mike t.<img alt="winner" />'
    assert lookup('Unknown') == 'Unknown'


def test_badges_cover_all_main_player_name_surfaces_without_mutating_sunday_data():
    for required in (
        'trophy_ids=trophy_ids, loser_ids=loser_ids',
        '_leaderboard_rows(leaderboard, str(player["id"]), detail=True, trophy_ids=trophy_ids, loser_ids=loser_ids)',
        '_render_season_rows(standings, str(player.get("id")), trophy_ids=_special_badge_ids(store, season), loser_ids=_turkey_loser_badge_ids(store, season))',
        '_render_roster_detail(row, current_player_id, trophy_ids=trophy_ids, loser_ids=loser_ids)',
        '_storylines(bundle, leaderboard, trophy_ids=trophy_ids, loser_ids=loser_ids)',
        '_weekly_recap(store, fresh_week, bundle, leaderboard, trophy_ids=trophy_ids, loser_ids=loser_ids)',
        'trophy_ids=trophy_ids, loser_ids=loser_ids) for r in winners',
    ):
        assert required in UI, required
    assert 'dict(row, nickname=' not in UI
    assert (ROOT / "gate4.py").is_file()  # Shared Sunday scorer stays separate.
    assert 'GATE4_UI_SCHEMA_VERSION = 20' in UI
    assert 'getattr(_gate4_ui, "GATE4_UI_SCHEMA_VERSION", 0) < 20:' in (ROOT / "app.py").read_text()
