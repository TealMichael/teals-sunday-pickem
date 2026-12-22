from __future__ import annotations

import importlib
import json
from html import escape
from datetime import datetime, timezone
from typing import Any, Callable

import streamlit as st

import gate4 as _gate4
from automation_recovery import maybe_recover_critical_automation, maybe_refresh_active_live_lane

if getattr(_gate4, "GATE4_LOGIC_SCHEMA_VERSION", 0) < 4:
    _gate4 = importlib.reload(_gate4)

from config import APP_VERSION, LIVE_APP_DISPLAY_REFRESH_SECONDS, NFL_SEASON
from lineup_reveal import build_lineup_reveal
from sunday_drama import build_personal_sunday_drama
from personal_season_story import build_personal_season_story
from turkey_trophy_badge import trophy_badge_html, trophy_badge_markdown
from turkey_loser_badge import loser_badge_html, loser_badge_markdown
from pulse_ui import render_live_pulse, render_reactions
from gate4 import (
    add_zero_point_players,
    build_season_standings,
    build_share_summary,
    build_storylines,
    build_weekly_recap,
    build_weekly_leaderboard,
    profile_stats,
)
from season_results import season_results_with_turkey as _season_results_with_turkey
from validation import validate_single_emoji
from weekly import parse_timestamp, week_phase

GATE4_UI_SCHEMA_VERSION = 20


def _turkey_service(store):
    from turkey_bowl import TurkeyBowlService
    return TurkeyBowlService(store)


def _turkey_badge_ids(store, season: int) -> set[str]:
    """Winners wear the trophy immediately in 2026 and retain the 2027 award.

    Read only finalized special_results, never the provisional live board.
    Older/future seasons retain the existing previous-season trophy rule.
    """
    service = _turkey_service(store)
    if season == 2026:
        return {str(row["player_id"]) for row in service.results(season=season)
                if row.get("is_champion")}
    if season < 2026:
        return set()
    return service.next_season_champions(season)


def _special_badge_ids(store, season: int):
    from christmas_badges import SpecialTrophyIds
    from christmas_bowl import christmas_award_ids
    if season not in (2026, 2027):
        return SpecialTrophyIds(_turkey_badge_ids(store, season))
    rows = _turkey_service(store).results(season=2026, all_events=True)
    turkey = {str(r["player_id"]) for r in rows if r.get("event_type", "turkey_bowl") == "turkey_bowl" and r.get("is_champion")}
    tree, coal = christmas_award_ids(r for r in rows if r.get("event_type") == "christmas_bowl")
    return SpecialTrophyIds(turkey, tree, coal)


def _turkey_loser_badge_ids(store, season: int) -> set[str]:
    if season != 2026:
        return set()
    return _turkey_service(store).loser_badge_ids(season)


def _award_badges_html(player_id: str, *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> str:
    badges = []
    if player_id in (trophy_ids or set()):
        badges.append(trophy_badge_html())
    if player_id in (loser_ids or set()):
        badges.append(loser_badge_html())
    if hasattr(trophy_ids, "tree"):
        from christmas_badges import christmas_badges_for
        badges.extend(christmas_badges_for(player_id, trophy_ids))
    return ''.join(badges)


def _award_badges_markdown(player_id: str, *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> str:
    badges = []
    if player_id in (trophy_ids or set()):
        badges.append(trophy_badge_markdown())
    if player_id in (loser_ids or set()):
        badges.append(loser_badge_markdown())
    if hasattr(trophy_ids, "tree"):
        from christmas_badges import christmas_badges_for
        badges.extend(christmas_badges_for(player_id, trophy_ids, markdown=True))
    return (' ' + ' '.join(badges)) if badges else '' 


def _badged_name_html(nickname: str, player_id: str, *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> str:
    """Render a safe display-only name without changing persisted nicknames."""
    return escape(str(nickname)) + _award_badges_html(str(player_id), trophy_ids=trophy_ids, loser_ids=loser_ids)


def _badge_name_map(leaderboard: list[dict[str, Any]], *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None):
    """Resolve older social-card name-only data to registered player IDs."""
    id_by_name = {str(row.get("nickname") or "").casefold(): str(row.get("player_id") or "")
                  for row in leaderboard}
    return lambda nickname: _badged_name_html(str(nickname), id_by_name.get(str(nickname).casefold(), ""),
                                               trophy_ids=trophy_ids, loser_ids=loser_ids)


# Previous release: GATE4_UI_SCHEMA_VERSION = 13
# Previous performance release: GATE4_UI_SCHEMA_VERSION = 12
# Previous release: GATE4_UI_SCHEMA_VERSION = 11
# Previous cumulative marker: GATE4_UI_SCHEMA_VERSION = 10
# Prior cumulative marker: GATE4_UI_SCHEMA_VERSION = 9
# Prior cumulative marker: GATE4_UI_SCHEMA_VERSION = 8
# Prior cumulative marker: GATE4_UI_SCHEMA_VERSION = 7
# Prior cumulative marker: GATE4_UI_SCHEMA_VERSION = 6
# Legacy regression marker only: GATE4_UI_SCHEMA_VERSION = 5
_HOTFIX78_LEGACY_CADENCE_MARKER = """@st.fragment(run_every="30s")
def render_live_sunday"""
# Legacy regression marker only: GATE4_UI_SCHEMA_VERSION = 4


def _ordinal(rank: int) -> str:
    if 10 <= rank % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(rank % 10, "th")
    return f"{rank}{suffix}"


def _medal(rank: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(int(rank), "")


def render_nav(*, include_commissioner: bool = False) -> str:
    # v0.4.5 hard-cleans the legacy Leaderboard sub-tab state so the second
    # destination is always a dedicated season-standings screen.
    st.session_state.pop("gate4_subtab", None)
    st.session_state.pop("gate4_leaderboard_subtab", None)
    # Four stable public destinations. Keep the stored values unchanged for
    # backward compatibility, but render consistent Material icons instead of
    # platform-dependent emoji. This mirrors native mobile tab-bar guidance:
    # familiar icon + single-word label + persistent selected state.
    options = ["🏈 Sunday", "🏆 Season", "🕘 History", "👤 Profile"]
    nav_labels = {
        "🏈 Sunday": ":material/sports_football: Sunday",
        "🏆 Season": ":material/emoji_events: Season",
        "🕘 History": ":material/history: History",
        "👤 Profile": ":material/person: Profile",
    }
    # Only the server-approved owner is offered a fifth destination. "Commish"
    # keeps five destinations legible inside the existing small-screen dock.
    if include_commissioner:
        options.append("🛡️ Commissioner")
        nav_labels["🛡️ Commissioner"] = ":material/admin_panel_settings: Commish"
    default = st.session_state.get("gate4_tab") or options[0]
    # v0.4.4 simplifies the app shell: the current-week leaderboard lives on
    # Sunday, while the old Leaderboard destination becomes Season. Preserve a
    # user's old tab intent across the deploy instead of bouncing them to Sunday.
    if default == "🏆 Leaderboard":
        default = "🏆 Season"
        st.session_state.gate4_tab = default
    if default not in options:
        default = options[0]

    # A widget key can survive while the surrounding app mode changes. Normalize
    # stale state before mounting the Gate 4 navigator so Streamlit never has to
    # reconcile a value of the wrong shape/type.
    existing = st.session_state.get("gate4_nav")
    if existing == "🏆 Leaderboard":
        st.session_state.pop("gate4_nav", None)
        existing = None
        default = "🏆 Season"
    elif existing is not None and existing not in options:
        st.session_state.pop("gate4_nav", None)
        existing = None

    segmented = getattr(st, "segmented_control", None)
    if segmented:
        selected = segmented(
            "Navigation",
            options,
            default=None if existing in options else default,
            format_func=lambda option: nav_labels[option],
            key="gate4_nav",
            label_visibility="collapsed",
            required=True,
            width="stretch",
            wrap=False,
        )
    else:
        fallback = st.session_state.get("gate4_nav_fallback")
        if fallback is not None and fallback not in options:
            st.session_state.pop("gate4_nav_fallback", None)
        selected = st.radio(
            "Navigation",
            options,
            index=options.index(default),
            format_func=lambda option: nav_labels[option],
            horizontal=True,
            key="gate4_nav_fallback",
            label_visibility="collapsed",
        )
    selected = selected or default
    if selected == "🛡️ Commissioner" and st.session_state.get("gate4_tab") != selected:
        # Returning to the fifth tab always starts from its compact dashboard.
        st.session_state.g5_view = "Home"
    st.session_state.gate4_tab = selected
    return selected


def _live_freshness_state(
    week: dict[str, Any], games: list[dict[str, Any]] | None = None,
    *, now: datetime | None = None,
) -> tuple[str, str]:
    """Describe confirmed refresh age without calling an NFL provider.

    A week can still say LIVE after its games have all finished. Only show a
    live-data health indicator when the shared game feed has a live game.
    """
    stamp = parse_timestamp(week.get("last_data_refresh_at"))
    status = str(week.get("data_status") or "").upper()
    live_games = status == "LIVE" and any(
        isinstance(game, dict) and str(game.get("game_status") or "").upper() == "LIVE"
        for game in (games or [])
    )
    if not stamp:
        return (
            "warning", "Live scores are waiting for their first NFL refresh. Your lineup is safe."
        ) if live_games else ("quiet", "NFL data refresh pending.")
    age_minutes = max(0, int(((now or datetime.now(timezone.utc)) - stamp).total_seconds() // 60))
    if age_minutes < 1:
        label = "just now"
    elif age_minutes == 1:
        label = "1 minute ago"
    else:
        label = f"{age_minutes} minutes ago"
    if not live_games:
        return "quiet", f"NFL data last checked {label}."
    if age_minutes <= 7:
        return "fresh", f"🟢 Live updates active · NFL data checked {label}."
    if age_minutes <= 15:
        return "delayed", f"🟠 NFL data checked {label} · live scores may be delayed."
    return (
        "warning",
        f"Live scores may be delayed. NFL data was last checked {label}; your lineup is safe.",
    )


def _last_updated(week: dict[str, Any], games: list[dict[str, Any]] | None = None) -> None:
    tone, message = _live_freshness_state(week, games)
    if tone == "warning":
        st.warning(message)
    else:
        st.caption(message)



def _render_lineup_reveal(
    week: dict[str, Any], bundle: dict[str, Any], *,
    show_summary: bool = True, show_details: bool = True,
    reveal: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Post-lock reveal only; no public starter/owner details before 1 PM ET."""
    if week_phase(week) != "locked" or bool(week.get("is_demo")):
        return
    reveal = reveal if reveal is not None else build_lineup_reveal(bundle)
    count = int(reveal["lineup_count"])
    if count == 0:
        return
    popular = reveal.get("most_popular")
    popular_text = (
        f'{popular["position"]} {popular["player_name"]} · {popular["count"]} of {count} lineups'
        if popular else "No starters recorded"
    )
    same_groups = reveal["same_brain"]
    if show_summary:
        st.markdown(
            '<div class="card-tight">'
            '<div class="eyebrow">🔓 THE 1 PM LINEUP REVEAL</div>'
            f'<strong>{count} lineup{"s" if count != 1 else ""} in · {reveal["complete_count"]} complete</strong>'
            f'<div class="small">🔥 Crowd pick: {escape(popular_text)}</div>'
            f'<div class="small">🦄 {len(reveal["solo_picks"])} solo pick{"s" if len(reveal["solo_picks"]) != 1 else ""}'
            f' · 👯 {len(same_groups)} Same Brain group{"s" if len(same_groups) != 1 else ""}</div>'
            '</div>',
            unsafe_allow_html=True,
        )
    if show_details:
        with st.expander("See who picked whom — all five positions", expanded=False):
            st.caption("Locked starters only. Emergency backups stay private until activated.")
            for position in reveal["positions"]:
                pos = position["position"]
                choices = position["choices"]
                st.markdown(f"**{pos} · {position['picks_count']} picks**")
                if not choices:
                    st.caption("No starters selected.")
                    continue
                for choice in choices:
                    count_for_choice = int(choice["count"])
                    if count_for_choice == 1:
                        owner = f' · 🦄 {choice["owners"][0]} went alone'
                    else:
                        owner = " · " + ", ".join(choice["owners"])
                    st.markdown(
                        '<div class="lineup-row">'
                        f'<span class="small"><strong>{escape(choice["player_name"])}</strong>'
                        f' · {count_for_choice} of {count} lineups{escape(owner)}</span>'
                        '</div>',
                        unsafe_allow_html=True,
                    )
            if same_groups:
                st.markdown("**👯 Same Brain — identical complete fives**")
                for names in same_groups:
                    st.caption(" + ".join(names))
    return reveal



def _render_personal_sunday_drama(
    week: dict[str, Any], bundle: dict[str, Any],
    leaderboard: list[dict[str, Any]], current_player_id: str,
) -> None:
    """Small, post-lock personal race card. No guesses about future outcomes."""
    if week_phase(week) != "locked" or bool(week.get("is_demo")):
        return
    drama = build_personal_sunday_drama(bundle, leaderboard, current_player_id)
    if not drama:
        return

    rank = int(drama["rank"])
    tied = drama["tied_with"]
    rank_text = f"Tied for {_ordinal(rank)}" if tied else _ordinal(rank)
    highlights: list[str] = []
    if tied:
        names = ", ".join(tied[:2])
        if len(tied) > 2:
            names += f" +{len(tied) - 2} more"
        highlights.append(f"🤝 Level with {names}")
    chase = drama["chasing"]
    if chase:
        names = ", ".join(chase["names"][:2])
        if len(chase["names"]) > 2:
            names += f" +{len(chase['names']) - 2} more"
        highlights.append(f"🎯 {chase['gap']:.1f} pts behind {names}")
    ahead = drama["holding_off"]
    if ahead:
        names = ", ".join(ahead["names"][:2])
        if len(ahead["names"]) > 2:
            names += f" +{len(ahead['names']) - 2} more"
        highlights.append(f"🛡️ {ahead['gap']:.1f} pts ahead of {names}")

    games = drama["games"]
    game_parts: list[str] = []
    if games["live"]:
        game_parts.append(f'{games["live"]} live')
    if games["scheduled"]:
        game_parts.append(f'{games["scheduled"]} not started')
    if games["unknown"]:
        game_parts.append(f'{games["unknown"]} status unavailable')
    if not game_parts and games["known_players"] and games["final"] == games["known_players"]:
        game_parts.append("All your players' games are final")
    if game_parts:
        highlights.append("🏈 Your players at last NFL update: " + " · ".join(game_parts))

    rival = drama["rival_games"]
    if rival:
        their_games = rival["games"]
        their_parts: list[str] = []
        if their_games["live"]:
            their_parts.append(f'{their_games["live"]} live')
        if their_games["scheduled"]:
            their_parts.append(f'{their_games["scheduled"]} not started')
        if their_parts:
            highlights.append(f'{rival["name"]} at last NFL update: ' + " · ".join(their_parts))

    top = drama["top_scorer"]
    if top:
        highlights.append(f'⭐ Your top scorer: {top["name"]} · {top["points"]:.1f} pts')

    details = "".join(f'<div class="small">{escape(line)}</div>' for line in highlights)
    st.markdown(
        '<div class="card-tight">'
        '<div class="eyebrow">🏈 YOUR SUNDAY RACE</div>'
        f'<strong>{escape(rank_text)} of {int(drama["total_lineups"])} · {float(drama["score"]):.1f} pts</strong>'
        f'{details}'
        '</div>',
        unsafe_allow_html=True,
    )


def _storylines(bundle: dict[str, Any], leaderboard: list[dict[str, Any]], *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> None:
    story = build_storylines(bundle, leaderboard)
    popular = story.get("most_popular")
    alone = story.get("went_alone") or []
    same = story.get("same_brain") or []
    badged = _badge_name_map(leaderboard, trophy_ids=trophy_ids, loser_ids=loser_ids)

    st.markdown("### Sunday Storylines")
    cards: list[str] = []
    if popular and popular.get("player_name"):
        cards.append(
            f'<div class="story-card"><div class="story-icon">🔥</div><div class="story-title">Most Popular Pick</div><div class="story-main">{escape(str(popular["player_name"]))}</div><div class="small">{int(popular["count"])} of {int(popular["total"])} lineups</div></div>'
        )
    else:
        cards.append('<div class="story-card"><div class="story-icon">🔥</div><div class="story-title">Most Popular Pick</div><div class="small">Waiting for locked lineups.</div></div>')

    if alone:
        item = alone[0]
        more = len(alone) - 1
        more_html = f'<div class="story-more">+ {more} other solo pick{"s" if more != 1 else ""}</div>' if more > 0 else ""
        cards.append(
            f'<div class="story-card"><div class="story-icon">🦄</div><div class="story-title">Went Alone</div><div class="story-main">{badged(item["nickname"])}</div><div class="small">Only one on {escape(str(item["player_name"]))}</div>{more_html}</div>'
        )
    else:
        cards.append('<div class="story-card"><div class="story-icon">🦄</div><div class="story-title">Went Alone</div><div class="small">No solo picks this week.</div></div>')

    if same:
        names = same[0]
        cards.append(
            f'<div class="story-card"><div class="story-icon">👯</div><div class="story-title">Same Brain</div><div class="story-main">{" + ".join(badged(n) for n in names[:3])}</div><div class="small">Picked the exact same five</div></div>'
        )
    else:
        cards.append('<div class="story-card"><div class="story-icon">👯</div><div class="story-title">Same Brain</div><div class="small">No identical lineups.</div></div>')

    st.markdown(f'<div class="story-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def _copy_recap_button(text: str, week_id: str) -> None:
    """Small first-party clipboard helper with a legacy fallback for phones."""
    payload = json.dumps(str(text))
    safe_id = "".join(ch for ch in str(week_id) if ch.isalnum())[:32] or "week"
    st.components.v1.html(
        f"""
<div class="copy-wrap">
  <button id="copy-{safe_id}" type="button">📋 Copy recap for group chat</button>
  <span id="copy-status-{safe_id}" aria-live="polite"></span>
</div>
<style>
  :root {{ color-scheme:light; }}
  html,body {{ margin:0; padding:0; background:transparent; font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  .copy-wrap {{ display:flex; align-items:center; gap:10px; width:100%; }}
  button {{ flex:1; min-height:44px; border:1px solid #0F766E; border-radius:12px; background:#0F766E; color:#fff; font-size:14px; font-weight:800; cursor:pointer; }}
  span {{ color:#155E56; font-size:12px; font-weight:750; white-space:nowrap; }}
</style>
<script>
const text = {payload};
const button = document.getElementById("copy-{safe_id}");
const status = document.getElementById("copy-status-{safe_id}");
async function copyText() {{
  let copied = false;
  try {{ await navigator.clipboard.writeText(text); copied = true; }} catch (err) {{}}
  if (!copied) {{
    const area = document.createElement("textarea");
    area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area); area.focus(); area.select();
    try {{ copied = document.execCommand("copy"); }} catch (err) {{ copied = false; }}
    document.body.removeChild(area);
  }}
  status.textContent = copied ? "Copied!" : "Select the text below to copy.";
  if (copied) setTimeout(() => status.textContent = "", 1800);
}}
button.addEventListener("click", copyText);
</script>
        """,
        height=50,
    )


def _weekly_recap(store, week: dict[str, Any], bundle: dict[str, Any], leaderboard: list[dict[str, Any]], *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    season_results = store.get_weekly_results(season=int(week.get("season") or NFL_SEASON))
    season = add_zero_point_players(build_season_standings(
        _season_results_with_turkey(store, int(week.get("season") or NFL_SEASON), weekly_results=season_results)
    ), store.get_registered_players())
    recap = build_weekly_recap(
        bundle,
        leaderboard,
        season_results,
        current_week=int(week.get("nfl_week") or 0),
    )

    badged = _badge_name_map(leaderboard + season, trophy_ids=trophy_ids, loser_ids=loser_ids)
    champions = list(recap.get("champions") or [])
    if champions:
        names = " + ".join(badged(row.get("nickname") or "Champion") for row in champions)
        score = float(champions[0].get("score") or 0)
        title = "Co-Champions" if len(champions) > 1 else "Champion"
        st.markdown(
            f'<div class="recap-hero"><div class="recap-kicker">🏆 WEEKLY {escape(title.upper())}</div><div class="recap-champion">{names}</div><div class="recap-score">{score:.1f} points</div></div>',
            unsafe_allow_html=True,
        )

    cards: list[str] = []
    popular = recap.get("most_popular")
    if popular and popular.get("player_name"):
        cards.append(
            f'<div class="recap-card"><div class="story-icon">🔥</div><div class="story-title">Most Popular</div><div class="story-main">{escape(str(popular["player_name"]))}</div><div class="small">{int(popular["count"])} of {int(popular["total"])} lineups</div></div>'
        )

    solo = recap.get("boldest_solo")
    if solo:
        cards.append(
            f'<div class="recap-card"><div class="story-icon">🦄</div><div class="story-title">Boldest Solo</div><div class="story-main">{badged(solo["nickname"])}</div><div class="small">Only one on {escape(str(solo["player_name"]))} • {float(solo["points"]):.1f} pts</div></div>'
        )
    else:
        cards.append('<div class="recap-card"><div class="story-icon">🦄</div><div class="story-title">Boldest Solo</div><div class="small">No solo picks this week.</div></div>')

    closest = recap.get("closest_finish")
    if closest:
        if closest.get("tied"):
            closest_main = f'{badged(closest["upper"])} + {badged(closest["lower"])}'
            closest_small = f'Dead heat at {float(closest["upper_score"]):.1f}'
        else:
            closest_main = f'{badged(closest["upper"])} over {badged(closest["lower"])}'
            closest_small = f'Just {float(closest["gap"]):.1f} points apart'
        cards.append(
            f'<div class="recap-card"><div class="story-icon">🤏</div><div class="story-title">Closest Finish</div><div class="story-main">{closest_main}</div><div class="small">{closest_small}</div></div>'
        )

    same = recap.get("same_brain") or []
    if same:
        cards.append(
            f'<div class="recap-card"><div class="story-icon">👯</div><div class="story-title">Same Brain</div><div class="story-main">{" + ".join(badged(name) for name in same[:3])}</div><div class="small">Picked the exact same five</div></div>'
        )
    else:
        cards.append('<div class="recap-card"><div class="story-icon">👯</div><div class="story-title">Same Brain</div><div class="small">No identical lineups this week.</div></div>')

    mover = recap.get("biggest_mover")
    if mover and mover.get("movers"):
        names = " + ".join(badged(row.get("nickname") or "Player") for row in mover["movers"][:3])
        places = int(mover.get("places") or 0)
        cards.append(
            f'<div class="recap-card"><div class="story-icon">📈</div><div class="story-title">Biggest Mover</div><div class="story-main">{names}</div><div class="small">Up {places} place{"s" if places != 1 else ""} in the season race</div></div>'
        )
    elif int(week.get("nfl_week") or 0) <= 1:
        cards.append('<div class="recap-card"><div class="story-icon">📈</div><div class="story-title">Season Race</div><div class="story-main">And we’re off</div><div class="small">Week 1 sets the starting order.</div></div>')
    else:
        cards.append('<div class="recap-card"><div class="story-icon">📈</div><div class="story-title">Biggest Mover</div><div class="small">No one climbed the season standings this week.</div></div>')

    st.markdown("### Week in Review")
    st.markdown(f'<div class="recap-grid">{"".join(cards)}</div>', unsafe_allow_html=True)

    share_text = build_share_summary(week, recap, leaderboard, season)
    with st.expander("📤 Share Results", expanded=False):
        st.caption("Copy this clean recap into the group chat.")
        _copy_recap_button(share_text, str(week.get("id") or week.get("nfl_week") or "week"))
        st.code(share_text, language=None)
    return season, recap


def _render_roster_detail(row: dict[str, Any], current_player_id: str, *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> None:
    is_self = str(row.get("player_id")) == str(current_player_id)
    with st.container(border=True):
        st.markdown(
            f"#### {escape(str(row.get('emoji') or '🏈'))} "
            f"{_badged_name_html(str(row.get('nickname') or 'Player'), str(row.get('player_id') or ''), trophy_ids=trophy_ids, loser_ids=loser_ids)} "
            f"• {float(row.get('score') or 0):.1f} pts", unsafe_allow_html=True)
        st.caption("Tap the same leaderboard row again to close.")
        for roster in row.get("roster") or []:
            pos = str(roster.get("position") or "")
            if roster.get("missing"):
                st.markdown(
                    f'<div class="score-row"><span class="position-pill">{escape(pos)}</span><div class="score-body"><strong>Missing position</strong><div class="small">Scores 0.0</div></div><div class="score-points">0.0</div></div>',
                    unsafe_allow_html=True,
                )
                continue
            player = roster.get("player") or {}
            starter = roster.get("starter") or {}
            backup = roster.get("backup") or {}
            name = str(player.get("player_name") or "Player")
            emergency = bool(roster.get("emergency_activated"))
            status = str(roster.get("game_status_text") or "")
            meta = f"{player.get('team_abbr','')} vs {player.get('opponent_abbr','')}"
            if emergency:
                meta = f"🚨 Emergency activated for {starter.get('player_name','starter')} • {meta}"
            elif is_self and backup:
                meta = f"{meta} • Emergency: {backup.get('player_name')} (private)"
            st.markdown(
                f'<div class="score-row"><span class="position-pill">{escape(pos)}</span><div class="score-body"><strong>{escape(name)}</strong><div class="small">{escape(meta)}</div><div class="small">{escape(status)}</div></div><div class="score-points">{float(roster.get("points") or 0):.1f}</div></div>',
                unsafe_allow_html=True,
            )
            breakdown = player.get("score_breakdown") or {}
            if breakdown:
                with st.expander(f"{pos} scoring details"):
                    for component in breakdown.values():
                        detail_text = component.get("text") if isinstance(component, dict) else None
                        if detail_text:
                            st.write(str(detail_text))


def _toggle_leaderboard_detail(player_id: str) -> None:
    """Select the roster before the normal authenticated page/fragment run."""
    if str(st.session_state.get("gate4_detail_player_id") or "") == player_id:
        st.session_state.pop("gate4_detail_player_id", None)
    else:
        st.session_state.gate4_detail_player_id = player_id


def _leaderboard_rows(leaderboard: list[dict[str, Any]], current_player_id: str, *, detail: bool = True, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> None:
    if not leaderboard:
        st.info("No one has a lineup in this week yet.")
        return
    own = next((row for row in leaderboard if str(row.get("player_id")) == str(current_player_id)), None)
    if own:
        st.markdown(
            f'<div class="you-strip"><strong>You: {_ordinal(int(own["rank"]))}</strong><span>{float(own["score"]):.1f} pts</span></div>',
            unsafe_allow_html=True,
        )
    if detail:
        st.caption("Tap any player to see their five and scoring details.")

    selected_id = str(st.session_state.get("gate4_detail_player_id") or "")
    for row in leaderboard:
        rank = int(row.get("rank") or 0)
        row_player_id = str(row.get("player_id") or "")
        is_self = row_player_id == str(current_player_id)
        medal = _medal(rank)
        prefix = f"{medal} " if medal else ""
        badge = _award_badges_markdown(row_player_id, trophy_ids=trophy_ids, loser_ids=loser_ids)
        label = f"{prefix}{rank}. {row.get('emoji','🏈')} {row.get('nickname','Player')}{badge}  ·  {float(row.get('score') or 0):.1f} pts"
        if is_self:
            label += "  ← YOU"
        st.button(
            label, key=f"leaderbtn_{row.get('lineup_id')}", use_container_width=True,
            on_click=_toggle_leaderboard_detail if detail else None,
            args=(row_player_id,) if detail else None,
        )
        if detail and selected_id == row_player_id:
            _render_roster_detail(row, current_player_id, trophy_ids=trophy_ids, loser_ids=loser_ids)


# Legacy cadence marker only: @st.fragment(run_every="60s")
@st.fragment(run_every=f"{LIVE_APP_DISPLAY_REFRESH_SECONDS}s")
def render_live_sunday(store, week: dict[str, Any], player: dict[str, Any], *, show_storylines: bool = True) -> None:
    """Render live Sunday as a self-refreshing view.

    GitHub remains the durable five-minute backend. While this screen is open,
    one leased active session may run the faster two-speed live lane; every other
    phone simply rereads shared Supabase state every 15 seconds. The older
    recovery path still provides a last-resort rescue if both lanes fall behind.
    """
    from refresh_protocol import native
    try:
        fresh_week = (store.read_live_week(str(week["id"])) if native(store) else store.get_week(str(week["id"]))) or week
    except Exception:
        fresh_week = store.get_week(str(week["id"])) or week
    fresh_week, _active_refresh = maybe_refresh_active_live_lane(store, fresh_week)
    fresh_week, _recovery = maybe_recover_critical_automation(store, fresh_week)
    # FINAL is a structural page transition because the full app owns the
    # one-time champion celebration. Promote a newly-final week to a full rerun.
    if str(fresh_week.get("data_status") or "").upper() == "FINAL" and str(week.get("data_status") or "").upper() != "FINAL":
        st.rerun()

    bundle = store.get_week_public_bundle(str(fresh_week["id"]))
    leaderboard = build_weekly_leaderboard(bundle)
    season = int(week.get("season") or NFL_SEASON)
    trophy_ids = _special_badge_ids(store, season)
    loser_ids = _turkey_loser_badge_ids(store, season)
    # The trophy is a visual label in standings, not a mutation of player names
    # passed to the recap, reactions, or other Sunday features.
    data_status = str(fresh_week.get("data_status") or "LIVE").upper()
    title = "Final Results" if data_status == "FINAL" else ("Provisional Results" if data_status == "PROVISIONAL" else "Live Sunday")
    st.markdown(f"### {title}")
    if data_status == "PROVISIONAL":
        st.caption("Sunday scoring is complete, but results stay provisional until Monday reconciliation.")
    elif data_status == "FINAL":
        st.caption("Monday reconciliation is complete. These results are FINAL.")
    else:
        st.caption("Scores refresh automatically during Sunday games.")
    _last_updated(fresh_week, list(bundle.get("games") or []))
    # Preserve the post-lock privacy gate and prioritize the player's position
    # and live standings. The long who-picked-whom view moves below the scores.
    reveal = None
    if show_storylines and data_status != "FINAL":
        reveal = _render_lineup_reveal(fresh_week, bundle, show_details=False)
        # The previous Sunday Race card is superseded by one compact Pulse.
        # _render_personal_sunday_drama(fresh_week, bundle, leaderboard, str(player.get("id") or ""))
    render_live_pulse(store, fresh_week, player, leaderboard, final=data_status == "FINAL")
    season: list[dict[str, Any]] = []
    if data_status == "FINAL":
        season, _ = _weekly_recap(store, fresh_week, bundle, leaderboard, trophy_ids=trophy_ids, loser_ids=loser_ids)
    if fresh_week.get("refresh_status") == "running":
        st.caption("Updating live scores…")
    elif fresh_week.get("refresh_status") == "delayed":
        st.caption("Live update delayed. Showing the last saved scores.")
    st.markdown("### Standings")
    _leaderboard_rows(leaderboard, str(player["id"]), detail=True, trophy_ids=trophy_ids, loser_ids=loser_ids)
    render_reactions(store, fresh_week, player, leaderboard)
    if show_storylines and data_status != "FINAL":
        if reveal:
            _render_lineup_reveal(fresh_week, bundle, show_summary=False, reveal=reveal)
        with st.expander("More Sunday storylines", expanded=False):
            _storylines(bundle, leaderboard, trophy_ids=trophy_ids, loser_ids=loser_ids)
    if data_status == "FINAL":
        if season:
            leader = season[0]
            own = next((row for row in season if str(row.get("player_id")) == str(player.get("id"))), None)
            own_text = f"You: {_ordinal(int(own['rank']))} — {int(own['season_points'])} pts" if own else ""
            st.markdown(
                f'<div class="card-tight"><div class="eyebrow">Season Leader</div><strong>{escape(str(leader.get("emoji") or "🏆"))} {_badged_name_html(str(leader.get("nickname") or "Leader"), str(leader.get("player_id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids)} — {int(leader.get("season_points") or 0)} pts</strong><div class="small">{escape(own_text)}</div></div>',
                unsafe_allow_html=True,
            )


def _render_season_rows(standings: list[dict[str, Any]], current_player_id: str | None = None, *, trophy_ids: set[str] | None = None, loser_ids: set[str] | None = None) -> None:
    if not standings:
        st.info("Season standings will appear after the first finalized Sunday.")
        return
    for row in standings:
        rank = int(row.get("rank") or 0)
        is_self = current_player_id is not None and str(row.get("player_id")) == str(current_player_id)
        you = '<span class="you-badge">YOU</span>' if is_self else ""
        badges = _award_badges_html(str(row.get("player_id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids)
        st.markdown(
            f'<div class="season-row"><div class="season-left"><div class="season-name">{_medal(rank)} {rank}. {escape(str(row.get("emoji") or "🏈"))} {escape(str(row.get("nickname") or "Player"))}{badges} {you}</div><div class="small">{float(row.get("total_fantasy_points") or 0):.1f} total fantasy pts</div></div><div class="season-points">{int(row.get("season_points") or 0)} pts</div></div>',
            unsafe_allow_html=True,
        )


def _profile_stat_grid(stats: dict[str, Any]) -> None:
    items = [
        ("🏆", "Wins", str(int(stats.get("wins") or 0))),
        ("🥈", "Seconds", str(int(stats.get("seconds") or 0))),
        ("🥉", "Thirds", str(int(stats.get("thirds") or 0))),
        ("⭐", "Season Points", str(int(stats.get("season_points") or 0))),
        ("🏈", "Fantasy Points", f"{float(stats.get('total_fantasy_points') or 0):.1f}"),
    ]
    html = ''.join(
        f'<div class="profile-stat"><div class="profile-stat-icon">{icon}</div><div class="profile-stat-value">{escape(value)}</div><div class="profile-stat-label">{escape(label)}</div></div>'
        for icon, label, value in items
    )
    st.markdown(f'<div class="profile-grid">{html}</div>', unsafe_allow_html=True)


def render_leaderboards(store, week: dict[str, Any], player: dict[str, Any], phase: str) -> None:
    """Render the season championship destination.

    The current-week leaderboard intentionally lives on Sunday after the 1 PM
    lock, so this top-level destination has one job: season standings. Keeping
    this function name avoids churn in the Gate 4 integration layer.
    """
    st.markdown("### Season")
    season = int(week.get("season") or NFL_SEASON)
    results = _season_results_with_turkey(store, season)
    standings = add_zero_point_players(build_season_standings(results), store.get_registered_players())
    if not results:
        st.caption("Season points begin after Week 1 becomes FINAL on Monday.")
    _render_season_rows(standings, str(player.get("id")), trophy_ids=_special_badge_ids(store, season), loser_ids=_turkey_loser_badge_ids(store, season))
    if any(r.get("is_special_event") for r in results):
        st.caption("Holiday bowls each count as one additional full season-points round.")
    with st.expander("ⓘ How season points work"):
        st.write("1st 12 • 2nd 9 • 3rd 7 • 4th 6 • 5th 5 • 6th 4 • 7th 3 • 8th 2 • 9th 1 • 10th+ 0")
        st.caption("Ties receive the full points for that rank; the next rank skips appropriately.")

def render_history(store, season: int) -> None:
    st.markdown("### History")
    results = store.get_weekly_results(season=season)
    holiday_results = _turkey_service(store).results(season=season)
    loser_ids = _turkey_loser_badge_ids(store, season)
    trophy_ids = _special_badge_ids(store, season)
    if holiday_results:
        with st.expander("🦃 Turkey Bowl — Thanksgiving", expanded=True):
            for row in sorted(holiday_results, key=lambda r: (int(r["finish_rank"]), str(r["nickname_snapshot"]).casefold())):
                badges = _award_badges_html(str(row.get("player_id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids)
                st.markdown(
                    f"<strong>{int(row['finish_rank'])}. {escape(str(row['emoji_snapshot']))} "
                    f"{escape(str(row['nickname_snapshot']))}{badges}</strong> "
                    f"— {float(row['weekly_score']):.1f} pts",
                    unsafe_allow_html=True,
                )
            st.caption("An extra full season-points round, separate from Sunday Week 12.")
    from christmas_bowl import ChristmasBowlService
    christmas_results = ChristmasBowlService(store).results(season=season)
    if christmas_results:
        with st.expander("🎄 Christmas Bowl — Christmas Day", expanded=True):
            for row in christmas_results:
                name = _badged_name_html(row["nickname_snapshot"], str(row["player_id"]), trophy_ids=trophy_ids, loser_ids=loser_ids)
                st.markdown(f"<strong>{row['finish_rank']}. {name}</strong> — {float(row['weekly_score']):.1f} pts", unsafe_allow_html=True)
            st.caption("A separate full season-points round from Sunday Week 16.")
    if not results:
        if not holiday_results and not christmas_results:
            st.info("Your first finalized Sunday will appear here Monday morning.")
        return
    by_week: dict[int, list[dict[str, Any]]] = {}
    for row in results:
        by_week.setdefault(int(row.get("nfl_week") or 0), []).append(row)
    for nfl_week in sorted(by_week, reverse=True):
        rows = sorted(by_week[nfl_week], key=lambda r: (int(r.get("finish_rank") or 999), str(r.get("nickname_snapshot") or "").casefold()))
        with st.expander(f"Week {nfl_week}", expanded=nfl_week == max(by_week)):
            for row in rows:
                rank = int(row.get("finish_rank") or 0)
                st.markdown(
                    f'<div class="history-row"><span>{_medal(rank)} {rank}. {escape(str(row.get("emoji_snapshot") or "🏈"))} {escape(str(row.get("nickname_snapshot") or "Player"))}{_award_badges_html(str(row.get("player_id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids)}</span><strong>{float(row.get("weekly_score") or 0):.1f}</strong></div>',
                    unsafe_allow_html=True,
                )
            st.caption("Detailed weekly rosters are intentionally removed after the next Tuesday pool publishes.")


def _how_to_play() -> None:
    with st.expander("How to Play & Scoring"):
        st.markdown(
            """
**Pick five:** one QB, RB, WR, TE, and K from the shared weekly choices. Duplicate picks are allowed.

**Eligible games:** Sunday games beginning at 1:00 PM ET or later, including Sunday Night Football. Thursday, Monday, Saturday/holiday, and Sunday-morning international games do not count.

**Lock:** every lineup locks Sunday at exactly 1:00 PM ET. Missing positions score 0.

**Scoring:** half-PPR with fractional scoring. Passing: 1/25 yds, 4/pass TD, -2/INT. Rushing/receiving: 1/10 yds, 6/TD, 0.5/reception. Fumble lost -2. Two-point conversion 2. Return TD 6. Kicker: every made FG 3, made XP 1, misses 0.

**Questionable players:** you may choose a healthy emergency backup from the same position pool. If the starter is later ruled OUT/inactive and does not play, the backup activates. If the starter plays, the starter counts. Emergency picks stay private unless they activate.

**Weekly ties:** ties are allowed. Tied players receive the full season points for that rank; the next rank skips appropriately.

**Season points:** 1st 12, 2nd 9, 3rd 7, then 6–5–4–3–2–1 through 9th. Season standings sort by season points, then total fantasy points. A remaining season tie means co-champions.

**Final:** Sunday-night results are provisional. Monday reconciliation makes the week FINAL.
            """
        )



def _story_week_row(week: dict[str, Any]) -> str:
    """Small escaped season-history row; only archived FINAL weeks appear."""
    finish = int(week["finish_rank"])
    finish_text = _ordinal(finish) if finish > 0 else "Unranked"
    delta = week.get("rank_move")
    movement = (
        "First ranked week" if delta is None else
        f"↑ {delta} place{'s' if delta != 1 else ''}" if delta > 0 else
        f"↓ {abs(delta)} place{'s' if delta != -1 else ''}" if delta < 0 else
        "Rank unchanged"
    )
    return (
        '<div class="history-row">'
        f'<span><strong>Week {int(week["week"])}</strong> · {escape(finish_text)} finish'
        f'<div class="small">{float(week["score"]):.1f} fantasy pts · '
        f'+{int(week["earned_points"])} season pts</div>'
        f'<div class="small">{escape(movement)} in season standings</div></span>'
        f'<span><strong>#{int(week["season_rank"])}</strong><div class="small">'
        f'{int(week["season_points"])} pts total</div></span>'
        '</div>'
    )


def _render_personal_season_story(story: dict[str, Any]) -> None:
    """Read-only personal progress and earned badges from FINAL history."""
    st.markdown("#### My Season Story")
    summary = story.get("summary")
    if not summary:
        st.caption("Your story starts after your first finalized Sunday.")
        return

    rank = summary.get("season_rank")
    current_rank = f"{_ordinal(int(rank))} in the season" if rank is not None else "Season rank pending"
    best_score = summary.get("best_score")
    best_text = (
        f'{float(best_score):.1f} pts in Week {int(summary["best_week"])}'
        if best_score is not None and summary.get("best_week") is not None else "Not available"
    )
    st.markdown(
        '<div class="card-tight"><div class="eyebrow">YOUR SEASON SO FAR</div>'
        f'<strong>{escape(current_rank)} · {int(summary["season_points"])} season pts</strong>'
        f'<div class="small">{int(summary["weeks_played"])} week'
        f'{"s" if int(summary["weeks_played"]) != 1 else ""} played'
        f' · Personal best: {escape(best_text)}</div>'
        '</div>', unsafe_allow_html=True,
    )
    st.caption("Finalized Sundays only. Weekly scores and ranks are historical; no projections.")
    weeks = story["weeks"]
    for week in weeks[:3]:
        st.markdown(_story_week_row(week), unsafe_allow_html=True)
    if len(weeks) > 3:
        with st.expander(f"See {len(weeks) - 3} earlier weeks", expanded=False):
            for week in weeks[3:]:
                st.markdown(_story_week_row(week), unsafe_allow_html=True)

    st.markdown("#### My Achievements")
    awards = story.get("awards") or []
    if not awards:
        st.caption("Your first achievement is on its way.")
        return
    st.caption(f"{len(awards)} earned · Based on finalized results, never live projections.")
    for award in awards[:4]:
        st.markdown(
            '<div class="card-tight">'
            f'<strong>{escape(str(award["icon"]))} {escape(str(award["title"]))}</strong>'
            f'<div class="small">{escape(str(award["detail"]))} · Week {int(award["week"])}</div>'
            '</div>', unsafe_allow_html=True,
        )
    if len(awards) > 4:
        with st.expander(f"See {len(awards) - 4} more achievements", expanded=False):
            for award in awards[4:]:
                st.markdown(
                    '<div class="card-tight">'
                    f'<strong>{escape(str(award["icon"]))} {escape(str(award["title"]))}</strong>'
                    f'<div class="small">{escape(str(award["detail"]))} · Week {int(award["week"])}</div>'
                    '</div>', unsafe_allow_html=True,
                )


def render_profile(store, player: dict[str, Any], season: int, on_sign_out: Callable[[], None] | None) -> None:
    trophy_ids = _special_badge_ids(store, season)
    loser_ids = _turkey_loser_badge_ids(store, season)
    trophy = _award_badges_html(str(player.get("id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids)
    st.markdown(
        f"### {escape(str(player.get('emoji') or '🏈'))} "
        f"{escape(str(player.get('nickname') or 'Player'))}{trophy}",
        unsafe_allow_html=True,
    )
    # One cached archive read supplies both personal totals and full-group
    # historical ranks. Never read current lineups or run NFL provider requests.
    archived = store.get_weekly_results(season=season)
    combined = _season_results_with_turkey(store, season, weekly_results=archived)
    player_id = str(player["id"])
    own_sundays = [row for row in archived if str(row.get("player_id")) == player_id]
    own_results = [row for row in combined if str(row.get("player_id")) == player_id]
    stats = profile_stats(player_id, own_sundays)
    total = profile_stats(player_id, own_results)
    # Preserve the existing Sunday wins/seconds/thirds. Only championship
    # season points and fantasy-points tiebreakers include Turkey Bowl.
    stats["season_points"] = total["season_points"]
    stats["total_fantasy_points"] = total["total_fantasy_points"]
    _profile_stat_grid(stats)
    _render_personal_season_story(build_personal_season_story(archived, player_id))

    with st.expander("Change emoji"):
        new_emoji = st.text_input("Choose one emoji", value=str(player.get("emoji") or "🏈"), max_chars=8, key="profile_emoji")
        if st.button("Save Emoji", use_container_width=True):
            ok, message = validate_single_emoji(new_emoji)
            if not ok:
                st.error(message)
            else:
                updated = store.update_player_emoji(str(player["id"]), new_emoji.strip())
                if updated:
                    st.session_state.player = updated
                st.toast("Emoji updated.")
                st.rerun()

    with st.expander("Add to Home Screen"):
        st.markdown("**iPhone/iPad (Safari):** Share → **Add to Home Screen**.\n\n**Android (Chrome):** Menu → **Add to Home screen** or **Install app** if offered.")
        st.caption("Optional: open Sunday Pick'em from your home screen like a regular phone app. You can still play normally in your browser.")

    _how_to_play()
    st.markdown("#### Trophy Case")
    all_turkey = _turkey_service(store).results()
    by_turkey_year = {}
    for winner in all_turkey:
        if winner.get("is_champion"):
            by_turkey_year.setdefault(int(winner["season"]), []).append(winner)
    for year, winners in sorted(by_turkey_year.items(), reverse=True):
        names = " + ".join(_badged_name_html(str(r["nickname_snapshot"]), str(r.get("player_id") or ""), trophy_ids=trophy_ids, loser_ids=loser_ids) for r in winners)
        st.markdown(f'<div class="card-tight"><strong>{trophy_badge_html()} {year} Turkey Bowl</strong><div class="small">{names}</div></div>', unsafe_allow_html=True)
    from christmas_bowl import ChristmasBowlService
    from christmas_badges import christmas_badge
    christmas_winners = [r for r in ChristmasBowlService(store).results() if r.get("is_champion")]
    for year in sorted({int(r["season"]) for r in christmas_winners}, reverse=True):
        winners = [r for r in christmas_winners if int(r["season"]) == year]
        names = " + ".join(_badged_name_html(r["nickname_snapshot"], str(r["player_id"]), trophy_ids=trophy_ids, loser_ids=loser_ids) for r in winners)
        st.markdown(f'<div class="card-tight"><strong>{christmas_badge("tree")} {year} Christmas Bowl</strong><div class="small">{names}</div></div>', unsafe_allow_html=True)
    champions = store.get_season_champions()
    if champions:
        by_season: dict[int, list[dict[str, Any]]] = {}
        for row in champions:
            by_season.setdefault(int(row.get("season") or 0), []).append(row)
        for champ_season in sorted(by_season, reverse=True):
            names = " + ".join(
                escape(str(row.get('emoji_snapshot') or '🏆')) + ' ' +
                _badged_name_html(str(row.get('nickname_snapshot') or 'Champion'),
                                  str(row.get('player_id') or ''),
                                  trophy_ids=trophy_ids,
                                  loser_ids=loser_ids)
                for row in by_season[champ_season])
            st.markdown(f'<div class="card-tight"><strong>🏆 {champ_season} Champion</strong><div class="small">{names}</div></div>', unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="card-tight"><strong>🏆 {season} Champion</strong><div class="small">Awarded after the regular-season finale.</div></div>', unsafe_allow_html=True)

    st.caption(f"Build {APP_VERSION}")
    if on_sign_out:
        st.button("Sign Out", key="profile_signout", type="secondary", use_container_width=True, on_click=on_sign_out)


def maybe_render_final_celebration(store, week: dict[str, Any], player: dict[str, Any]) -> None:
    if str(week.get("data_status") or "").upper() != "FINAL":
        return
    results = store.get_weekly_results(week_id=str(week["id"]))
    if not results:
        return
    key = f"celebrated::{week['id']}"
    if st.session_state.get(key):
        return
    st.session_state[key] = True
    champions = [row for row in results if bool(row.get("is_champion"))]
    if not champions:
        return
    names = " + ".join(str(row.get("nickname_snapshot") or "Champion") for row in champions)
    score = float(champions[0].get("weekly_score") or 0)
    earned = int(champions[0].get("season_points") or 0)
    own = next((row for row in results if str(row.get("player_id")) == str(player.get("id"))), None)
    own_text = f"You finished {_ordinal(int(own['finish_rank']))} with {float(own['weekly_score']):.1f}." if own else ""
    footballs = "".join(f'<span class="football f{i}">🏈</span>' for i in range(24))
    title = "CO-CHAMPIONS" if len(champions) > 1 else "WEEKLY CHAMPION"
    st.markdown(
        f'''<div class="champion-overlay">{footballs}<div class="champion-card"><div class="eyebrow">{title}</div><div class="champion-name">🏆 {escape(names)}</div><div class="champion-score">{score:.1f} points • +{earned} season pts</div><div class="small">{escape(own_text)}</div></div></div>''',
        unsafe_allow_html=True,
    )


def _demo_bundle() -> dict[str, Any]:
    names = [
        ("demo-a", "Jenny", "🦅"), ("demo-b", "Mike T.", "🤘"), ("demo-c", "Alan", "🐺"),
        ("demo-d", "Chris", "🦬"), ("demo-e", "Sarah", "🔥"), ("demo-f", "Nate", "🦈"),
        ("demo-g", "Emily", "🌙"), ("demo-h", "Ryan", "🧀"),
    ]
    pool = []
    for pos_idx, pos in enumerate(("QB","RB","WR","TE","K")):
        for slot in range(1, 6):
            pid = f"{pos}-{slot}"
            pool.append({
                "id": pid, "position": pos, "player_name": f"Demo {pos} {slot}", "team_abbr": "DET",
                "opponent_abbr": "GB", "availability_status": "HEALTHY", "score_total": float(8 + pos_idx*2 + slot),
                "score_breakdown": {"demo": {"text": f"Demo scoring — +{8 + pos_idx*2 + slot:.1f}"}}, "game_status": "LIVE",
            })
    players = [{"id": pid, "nickname": name, "emoji": emoji} for pid, name, emoji in names]
    lineups = []
    picks = []
    patterns = [
        [1,1,1,1,1], [1,2,2,2,2], [1,2,3,3,3], [2,2,2,2,2],
        [3,3,3,3,3], [4,4,4,4,4], [5,5,5,5,5], [5,5,5,5,5],
    ]
    for idx, (pid, _, _) in enumerate(names):
        lid = f"lineup-{idx}"
        lineups.append({"id": lid, "player_id": pid, "confirmed_at": "demo"})
        for pos, slot in zip(("QB","RB","WR","TE","K"), patterns[idx]):
            picks.append({"lineup_id": lid, "position": pos, "pool_player_id": f"{pos}-{slot}", "emergency_pool_player_id": None})
    return {"players": players, "lineups": lineups, "picks": picks, "pool": pool, "games": []}


def render_gate4_demo(current_player: dict[str, Any] | None = None) -> None:
    st.markdown('<div class="status-test"><strong>Gate 4 Demo Mode</strong><br>Synthetic lineups and scores only. Nothing here touches Week 1.</div>', unsafe_allow_html=True)
    top1, top2, top3 = st.columns(3)
    with top1:
        if st.button("Live Demo", use_container_width=True):
            st.session_state.gate4_demo_phase = "live"
            st.rerun()
    with top2:
        if st.button("Final Demo", use_container_width=True):
            st.session_state.gate4_demo_phase = "final"
            st.session_state.pop("gate4_demo_final_seen", None)
            st.rerun()
    with top3:
        if st.button("Exit Demo", use_container_width=True):
            st.session_state.gate4_demo = False
            st.session_state.gate4_demo_phase = "live"
            st.session_state.gate4_tab = "🏈 Sunday"
            st.session_state.pop("gate4_nav", None)
            st.session_state.pop("gate4_nav_fallback", None)
            st.session_state.pop("gate4_detail_player_id", None)
            # Commissioner remains authenticated; exit returns to the admin hub.
            st.rerun()

    phase = st.session_state.get("gate4_demo_phase") or "live"
    bundle = _demo_bundle()
    leaderboard = build_weekly_leaderboard(bundle)
    demo_player_id = "demo-b"
    current_player = current_player if isinstance(current_player, dict) else {}
    demo_player = {
        "id": demo_player_id,
        "nickname": current_player.get("nickname") or "Mike T.",
        "emoji": current_player.get("emoji") or "🤘",
    }

    if phase == "final" and not st.session_state.get("gate4_demo_final_seen"):
        st.session_state.gate4_demo_final_seen = True
        champions = [row for row in leaderboard if int(row.get("rank") or 0) == 1]
        names = " + ".join(str(row.get("nickname")) for row in champions)
        score = float(champions[0].get("score") or 0) if champions else 0
        footballs = "".join(f'<span class="football f{i}">🏈</span>' for i in range(24))
        st.markdown(
            f'<div class="champion-overlay">{footballs}<div class="champion-card"><div class="eyebrow">CO-CHAMPIONS</div><div class="champion-name">🏆 {escape(names)}</div><div class="champion-score">{score:.1f} points • +12 season pts</div><div class="small">Demo celebration only</div></div></div>',
            unsafe_allow_html=True,
        )

    tab = render_nav()
    if tab == "🏈 Sunday":
        st.markdown("### " + ("Final Results" if phase == "final" else "Live Sunday"))
        _storylines(bundle, leaderboard)
        st.markdown("### Standings")
        _leaderboard_rows(leaderboard, demo_player_id, detail=True)
        if phase == "final":
            st.caption("Demo includes a first-place tie, traditional competition ranking, and full season points for tied champions.")
    elif tab == "🏆 Season":
        st.markdown("### Season Standings")
        demo_results = []
        for row in leaderboard:
            demo_results.append({
                "player_id": row["player_id"], "nickname_snapshot": row["nickname"], "emoji_snapshot": row["emoji"],
                "season_points": row["season_points_if_final"], "weekly_score": row["score"], "finish_rank": row["rank"],
            })
        _render_season_rows(build_season_standings(demo_results), demo_player_id)
        st.caption("Demo season standings use the exact weekly placement points that will feed the real season leaderboard.")
    elif tab == "🕘 History":
        st.markdown("### History")
        st.markdown(
            '<div class="history-card"><div class="history-head"><div><div class="eyebrow">Final</div><div class="week-title">Week 3</div></div><div class="small">View final standings</div></div>'
            '<div class="history-row"><span>🥇 🦅 Jenny</span><strong>91.4</strong></div>'
            '<div class="history-row"><span>🥈 🤘 Mike T.</span><strong>87.2</strong></div>'
            '<div class="history-row"><span>🥉 🐺 Alan</span><strong>81.9</strong></div></div>',
            unsafe_allow_html=True,
        )
        st.caption("Production history keeps final standings but removes detailed rosters after the next Tuesday pool publishes.")
    else:
        st.markdown(f"### {demo_player.get('emoji')} {demo_player.get('nickname')}")
        _profile_stat_grid({"wins": 3, "seconds": 2, "thirds": 1, "season_points": 68, "total_fantasy_points": 842.7})
        _how_to_play()
        st.markdown("#### Trophy Case")
        st.markdown('<div class="card-tight"><strong>🏆 2026 Champion</strong><div class="small">Awarded after the regular-season finale.</div></div>', unsafe_allow_html=True)

