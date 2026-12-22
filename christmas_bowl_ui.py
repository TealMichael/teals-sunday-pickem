"""Christmas wrapper around Turkey Bowl's mobile tiles and scoring engine."""
from datetime import datetime, timedelta, timezone
from html import escape
import streamlit as st

from christmas_bowl import ChristmasBowlService, event_lease, maybe_refresh_christmas, refresh_christmas
from turkey_bowl import is_open, is_locked
from turkey_bowl_ui import _lineup_summary, _turkey_mobile_styles, _name
from weekly import ET, POSITIONS, et_label

UTC = timezone.utc
CHRISTMAS_UI_VERSION = 2

def at_bottom(event):
    return datetime.now(ET).date() > datetime.fromisoformat(str(event["game_date"])).date() + timedelta(days=1)


def home_card(store, event, player):
    if st.session_state.get("christmas_bowl_open"):
        if st.button("← Back to Sunday Pick’em", key="christmas_back", use_container_width=True):
            st.session_state.christmas_bowl_open = False
            st.rerun()
        try:
            render_christmas(store, event, player)
        except Exception:
            st.warning("Christmas Bowl is temporarily unavailable. Your Sunday lineup is unaffected.")
            if st.button("Retry Christmas Bowl", key="christmas_retry"):
                st.rerun()
        return True
    st.markdown("### 🎄 Teal’s Christmas Bowl")
    st.caption("Three Christmas games · Five starters · Full season points")
    if event.get("finalized_at"):
        label = "🎄 View final Christmas Bowl standings"
    elif is_locked(event):
        label = "🎄 Christmas Bowl standings"
    else:
        label = "🎄 Open Christmas Bowl"
        if event.get("published_at"):
            try:
                lineup, picks = ChristmasBowlService(store).lineup(str(event["id"]), str(player["id"]))
            except Exception:
                lineup, picks = None, None
            if picks is None:
                st.caption("Your saved lineup status is temporarily unavailable. Open Christmas Bowl to retry.")
            elif lineup and lineup.get("confirmed_at") and len(picks)==5:
                st.success("Your Christmas five are confirmed!")
            elif len(picks)==5:
                st.info("All five saved · confirmation recommended")
            else:
                st.caption(f"{len(picks)} of 5 saved · locks Friday at 12:55 PM ET")
        else:
            st.caption("Pool preparation underway")
    if st.button(label, type="primary", key="christmas_open", use_container_width=True):
        st.session_state.christmas_bowl_open = True
        st.rerun()
    st.divider()
    return False


def _picker(service, event, player):
    from weekly_ui import _render_player_card_button, _stable_order
    eid, pid = str(event["id"]), str(player["id"])
    key = f"christmas::{eid}::{pid}"
    lineup, picks = service.lineup(eid, pid)
    own = {p["position"]: p for p in picks}
    pool = service.pool(eid)
    by_id = {str(r["id"]): r for r in pool}
    complete = set(own) == set(POSITIONS)
    confirmed = complete and bool(lineup and lineup.get("confirmed_at"))
    if confirmed:
        st.success("🎄 You're in! All five Christmas starters are confirmed and saved.")
    elif complete:
        st.success("All five starters are saved. You qualify at lock; confirm below for peace of mind.")
    else:
        st.info(f"{len(own)} of 5 saved · Finish all five to enter.")
    _lineup_summary(own, by_id)
    if key+":last_saved" in st.session_state:
        st.success(st.session_state.pop(key+":last_saved"))
    if any(by_id.get(str(p["pool_player_id"]), {}).get("availability_status") == "OUT" for p in picks):
        st.warning("A saved starter is OUT. Replace before lock if you wish; no emergency swaps.")
    if complete and not confirmed:
        if st.button("🎁 Confirm my Christmas lineup", type="primary", use_container_width=True, key=key+":confirm"):
            try:
                service.confirm(event, pid)
                st.session_state[key+":edit"] = False
                st.rerun()
            except Exception as exc:
                st.error(f"Confirmation not verified. {exc}")
    if complete and not st.session_state.get(key+":edit"):
        if st.button("Edit my picks", use_container_width=True, key=key+":edit_button"):
            st.session_state[key+":edit"] = True
            st.rerun()
        return
    if any(sum(r["position"]==p and r["is_visible"] for r in pool)!=5 for p in POSITIONS):
        st.warning("The Christmas pool is being prepared. Saved choices are retained.")
        return
    next_pos = st.session_state.pop(key+":next", None)
    default = next((p for p in POSITIONS if p not in own), "QB")
    # An explicit widget state plus a non-null default produces a Streamlit
    # warning on the automatic advance. Initialize only the state.
    if next_pos in POSITIONS or key+":position" not in st.session_state:
        st.session_state[key+":position"] = next_pos if next_pos in POSITIONS else default
    pos = st.segmented_control("Choose position", POSITIONS, key=key+":position") or default
    st.caption("Tap a player to save immediately. Your picks stay private until 12:55 PM ET Friday.")
    current = str(own.get(pos, {}).get("pool_player_id") or "")
    for row in _stable_order(pid,eid,pos,[r for r in pool if r["position"]==pos and r["is_visible"]]):
        rid = str(row["id"])
        if _render_player_card_button(row,key=key+":"+pos+":"+rid,selected=rid==current):
            try:
                service.save_pick(event,pid,pos,rid)
                st.session_state[key+":last_saved"] = f"Saved {pos}: {row['player_name']}"
                remaining = [p for p in POSITIONS if p not in set(own)|{pos}]
                if remaining:
                    st.session_state[key+":next"] = remaining[0]
                else:
                    st.session_state[key+":edit"] = False
                st.rerun()
            except Exception as exc:
                st.error(f"Save not verified. Reload to check the saved lineup before continuing. {exc}")
    if complete and st.button("Back to my five",key=key+":done",use_container_width=True):
        st.session_state[key+":edit"] = False
        st.rerun()


def _pending(store,event):
    maybe_refresh_christmas(store,event)
    st.info("Christmas pool preparation is underway. Please check back shortly.")
    if st.button("Check for players",key="christmas_check"):
        st.rerun()


@st.fragment(run_every="30s")
def _standings(service,event,player):
    from gate4_ui import _special_badge_ids, _turkey_loser_badge_ids, _award_badges_html
    event = service.event(2026) or event
    maybe_refresh_christmas(service.store,event)
    if not event.get("published_at"):
        st.warning("Christmas pool was not published before lock. No imaginary entries or awards will be created.")
        return
    board=service.leaderboard(event)
    st.markdown("### 🎄 Christmas Bowl standings")
    if event.get("finalized_at"):
        winners=[r["nickname"] for r in board if r["rank"]==1]
        if winners:
            st.success("🎄 Christmas Bowl champion: "+", ".join(winners))
        st.caption("Final · Season points awarded")
    else:
        st.caption("Provisional · Finalization Saturday, Dec 26 at 9 AM ET or later.")
    if event.get("refreshed_at"):
        st.caption("Last successful scoring update: "+et_label(event["refreshed_at"]))
    for game in service.games(str(event["id"])):
        st.caption(f"{game['away_team']} @ {game['home_team']} · {game['game_status']}"+
                   (f" · {game.get('away_score')}-{game.get('home_score')}" if game['game_status']!='SCHEDULED' else ""))
    trophies=_special_badge_ids(service.store,2026)
    losers=_turkey_loser_badge_ids(service.store,2026)
    for r in board:
        badges=_award_badges_html(str(r["player_id"]),trophy_ids=trophies,loser_ids=losers)
        st.markdown(f"<strong>{r['rank']}. {escape(r['emoji'])} {escape(r['nickname'])}{badges}</strong> — {r['score']:.1f} pts",unsafe_allow_html=True)
        with st.expander(f"{r['nickname']} · starting five"):
            for item in r["roster"]:
                st.caption(f"{item['position']} · {(item.get('player') or {}).get('player_name','—')} · {item['points']:.1f}")
    if not board:
        st.caption("No complete Christmas lineups.")
    _,picks=service.lineup(str(event["id"]),str(player["id"]))
    if len(picks)<5:
        st.caption("Your incomplete lineup did not qualify.")


@st.fragment(run_every="30s")
def _open_view(store,event,player):
    service = ChristmasBowlService(store)
    event = service.event(2026) or event
    if is_locked(event):
        st.rerun()  # Switch to the public standings, never show stale editable tiles.
    elif is_open(event):
        maybe_refresh_christmas(store,event)
        _picker(service,event,player)
    else:
        _pending(store,event)


def render_christmas(store,event,player):
    _turkey_mobile_styles()
    st.markdown('<h1 class="tb-title" style="color:#b91c1c">🎄 Teal’s Christmas Bowl</h1>',unsafe_allow_html=True)
    st.caption("Packers @ Bears · Bills @ Broncos · Rams @ Seahawks")
    st.caption("Christmas Day · Lock: 12:55 PM ET · Five starters, no backups")
    service=ChristmasBowlService(store)
    if is_locked(event):
        _standings(service,event,player)
    else:
        _open_view(store,event,player)
    st.markdown('<div class="tb-bottom-clearance"></div>',unsafe_allow_html=True)


def render_commissioner_christmas(store):
    service=ChristmasBowlService(store)
    event=service.event(2026)
    if not event:
        st.warning("Run migration 019 before enabling Christmas Bowl.")
        return
    eid=str(event["id"])
    st.caption(f"Pool: {'published' if event.get('published_at') else 'pending'} · Awards: {'final' if event.get('finalized_at') else 'pending'}")
    if st.button("Refresh / publish / finalize Christmas", key="christmas_admin_refresh", disabled=bool(event.get("finalized_at"))):
        try:
            st.write(refresh_christmas(store,force=True))
        except Exception as exc:
            st.error(f"Christmas refresh failed: {exc}")
    if not event.get("published_at"):
        return
    rows=service.table("special_lineups").select("id,confirmed_at,player_id,special_picks(position)").eq("event_id",eid).execute().data or []
    st.caption(f"{sum(len(r['special_picks'])==5 for r in rows)} complete · {sum(bool(r.get('confirmed_at')) for r in rows)} confirmed · {len(rows)} started")
    # Counts and statuses only; no private starter identities before lock.
    by_player={str(r["player_id"]):r for r in rows}
    with st.expander("Participation status"):
        for player in store.get_registered_players():
            saved=by_player.get(str(player["id"]),{})
            count=len(saved.get("special_picks") or [])
            status="Confirmed" if count==5 and saved.get("confirmed_at") else ("Complete / saved" if count==5 else f"{count}/5 saved")
            st.caption(f"{player['nickname']} · {status}")
    if not is_locked(event):
        with st.expander("Pool adjustments"):
            pool=service.pool(eid)
            by_id={str(r["id"]):r for r in pool}
            pos=st.selectbox("Position",POSITIONS,key="christmas_admin_position")
            outgoing=st.selectbox("Visible player to replace",[str(r["id"]) for r in pool if r["position"]==pos and r["is_visible"]],
                                  format_func=lambda x:_name(by_id[x]),key="christmas_admin_out")
            incoming=st.selectbox("Healthy reserve",[str(r["id"]) for r in pool if r["position"]==pos and not r["is_visible"] and r["availability_status"]!="OUT"],
                                  format_func=lambda x:_name(by_id[x]),key="christmas_admin_in")
            if st.button("Promote reserve",disabled=not outgoing or not incoming,key="christmas_admin_promote"):
                try:
                    with event_lease(service,event,force=True) as acquired:
                        if acquired:
                            service.promote_reserve(event,outgoing,incoming)
                            st.success("Reserve promoted. Existing saved starters were preserved.")
                        else:
                            st.warning("Refresh in progress. Try again shortly.")
                except Exception as exc:
                    st.error(f"Promotion failed: {exc}")
        return
    pool=service.pool(eid)
    if pool:
        by_id={str(r["id"]):r for r in pool}
        target=st.selectbox("Score correction",list(by_id),format_func=lambda x:_name(by_id[x]),key="christmas_correct")
        value=by_id[target]
        score=st.number_input("Corrected fantasy points",min_value=-100.,max_value=250.,value=float(value["manual_score_override"] if value.get("manual_score_override") is not None else value.get("score_total") or 0),key=f"christmas_score::{target}")
        reason=st.text_input("Reason",key="christmas_reason")
        clear=st.checkbox("Clear override",key="christmas_clear")
        if st.button("Apply Christmas correction",disabled=len(reason.strip())<3,key="christmas_correct_apply"):
            try:
                with event_lease(service,event,force=True) as acquired:
                    if not acquired:
                        st.warning("Refresh in progress; try again shortly.")
                    else:
                        service.correct_score(service.event(2026),target,None if clear else score,reason)
                        st.success("Correction saved.")
            except Exception as exc:
                st.error(f"Correction failed: {exc}")
