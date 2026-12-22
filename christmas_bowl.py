"""Christmas's small extension of the proven Turkey Bowl engine."""
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from uuid import uuid4
from threading import Lock, Thread
import logging

from gate4 import build_weekly_leaderboard
from nfl_sources import normalize_team
from refresh_transport import provider_scope
from turkey_bowl import TurkeyBowlService, TurkeyBowlError, is_open, is_locked, run_auto
from weekly import POSITIONS, ET, parse_timestamp

UTC = timezone.utc
EVENT_TYPE = "christmas_bowl"
CHRISTMAS_BOWL_SCHEMA_VERSION = 2
EXPECTED_2026 = {frozenset(("GB", "CHI")), frozenset(("BUF", "DEN")), frozenset(("LAR", "SEA"))}


def christmas_games(event, schedule):
    games = [g for g in schedule if parse_timestamp(g.get("kickoff_at"))
             and parse_timestamp(g["kickoff_at"]).astimezone(ET).date().isoformat() == str(event["game_date"])]
    matchups = {frozenset((normalize_team(g.get("home_team")), normalize_team(g.get("away_team")))) for g in games}
    if (len(games) != 3 or matchups != EXPECTED_2026
        or len({g.get("provider_event_id") for g in games if str(g.get("provider_event_id") or "").isdigit()}) != 3
        or min(parse_timestamp(g["kickoff_at"]) for g in games) < parse_timestamp(event["locks_at"])):
        raise TurkeyBowlError("Christmas Day's three NFL games could not be verified.")
    return sorted(games, key=lambda g: g["kickoff_at"])


def complete_bundle(bundle):
    """Complete saved fives qualify even without confirmation. Never rank partials."""
    positions = {}
    for pick in bundle["picks"]:
        positions.setdefault(str(pick["lineup_id"]), set()).add(pick["position"])
    complete = {lid for lid, pos in positions.items() if pos == set(POSITIONS)}
    return dict(bundle, lineups=[r for r in bundle["lineups"] if str(r["id"]) in complete],
                picks=[r for r in bundle["picks"] if str(r["lineup_id"]) in complete])


class ChristmasBowlService(TurkeyBowlService):
    event_type = EVENT_TYPE
    eligible_games = staticmethod(christmas_games)

    def save_pick(self, event, player_id, pos, starter):
        if not is_open(event) or pos not in POSITIONS:
            raise TurkeyBowlError("Christmas Bowl selections are closed or invalid.")
        self.store.client.rpc("save_christmas_pick", {"p_event_id": str(event["id"]),
            "p_player_id": str(player_id), "p_position": pos, "p_starter": str(starter)}).execute()
        _, picks = self.lineup(str(event["id"]), player_id)
        if not any(p["position"] == pos and str(p["pool_player_id"]) == str(starter) for p in picks):
            raise TurkeyBowlError("Selection could not be verified. Reload and try again.")

    def confirm(self, event, player_id):
        if not is_open(event):
            raise TurkeyBowlError("Christmas Bowl lineups are closed.")
        self.store.client.rpc("confirm_christmas_lineup", {"p_event_id": str(event["id"]),
            "p_player_id": str(player_id)}).execute()
        lineup, picks = self.lineup(str(event["id"]), player_id)
        if not lineup or not lineup.get("confirmed_at") or {p["position"] for p in picks} != set(POSITIONS):
            raise TurkeyBowlError("Confirmation could not be verified.")

    def leaderboard(self, event):
        return build_weekly_leaderboard(complete_bundle(self.public_bundle(event)))

    def publish(self, event, **kwargs):
        if is_locked(event):
            raise TurkeyBowlError("Christmas pool cannot be published after lock.")
        return super().publish(event, **kwargs)

    def scoring_schedule(self, event, previous, *, espn, nflverse=None):
        # Once live, use the exact three persisted, verified ESPN IDs. A failure
        # of nflverse/scoreboard should not prevent working CDN box scores.
        now = datetime.now(UTC)
        return [dict(g, game_status=("FINAL" if g["game_status"] == "FINAL" else
                    "LIVE" if now >= parse_timestamp(g["kickoff_at"]) else "SCHEDULED"))
                for g in self.eligible_games(event, previous)]

    def refresh_injuries(self, event, **kwargs):
        games = self.games(str(event["id"]))
        if games and all(datetime.now(UTC) >= parse_timestamp(g["kickoff_at"]) for g in games):
            return 0
        return super().refresh_injuries(event, **kwargs)

    def reconcile_final_scores(self, event):
        cutoff = parse_timestamp(event["locks_at"]).astimezone(ET) + timedelta(days=1)
        return datetime.now(UTC) >= cutoff.replace(hour=9, minute=0, second=0, microsecond=0)

    def validate_scoring_summary(self, game, summary, observed):
        header = summary.get("header") or {}
        competition = (header.get("competitions") or [{}])[0] or {}
        for marker in (header.get("id"), competition.get("id")):
            if marker and str(marker) != str(game["provider_event_id"]):
                raise TurkeyBowlError("Christmas box score event ID mismatch.")
        status = competition.get("status") or header.get("status") or {}
        name = str((status.get("type") or {}).get("name") or "").upper()
        if "CANCEL" in name or "POSTPON" in name or "SUSPEND" in name:
            raise TurkeyBowlError("Christmas game did not complete normally.")
        competitors = {normalize_team((c.get("team") or {}).get("abbreviation"))
                       for c in competition.get("competitors") or []}
        expected = {normalize_team(game["home_team"]), normalize_team(game["away_team"])}
        if competitors and competitors != expected:
            raise TurkeyBowlError("Christmas box score matchup mismatch.")
        if observed == "FINAL":
            # A game header or defensive-only table is not a complete final
            # fantasy box. Real completed ESPN boxes include both offenses.
            offensive = {}
            for block in (summary.get("boxscore") or {}).get("players") or []:
                team = normalize_team((block.get("team") or {}).get("abbreviation"))
                names = {str(c.get("name") or c.get("displayName") or "").lower()
                         for c in block.get("statistics") or [] if c.get("athletes") and c.get("labels")}
                offensive[team] = names
            if any(not all(any(part in n for n in offensive.get(t, set()))
                           for part in ("passing", "rushing", "receiving")) for t in expected):
                raise TurkeyBowlError("Christmas final offensive box score is incomplete.")

    def correct_score(self, event, pool_id, score, note):
        if not is_locked(event) or not str(note or "").strip() or (score is not None and not -100 <= score <= 250):
            raise TurkeyBowlError("Christmas corrections require the lock, a reason, and a valid score.")
        rows = None
        if event.get("finalized_at"):
            # Compute hypothetical rankings using the exact shared Python
            # scorer. Commit the correction and replacement awards together.
            bundle = complete_bundle(self.public_bundle(event))
            pool = [dict(r, manual_score_override=score) if str(r["id"]) == str(pool_id) else r
                    for r in bundle["pool"]]
            if not any(str(r["id"]) == str(pool_id) for r in pool):
                raise TurkeyBowlError("Player is not in the Christmas pool.")
            rows = self.award_rows(event, build_weekly_leaderboard(dict(bundle, pool=pool)))
        self.store.client.rpc("correct_christmas_score", {
            "p_event_id": str(event["id"]), "p_pool_id": str(pool_id),
            "p_score": score, "p_note": str(note), "p_rows": rows}).execute()

    def archive_special(self, event, awards, leaderboard):
        self.store.client.rpc("archive_christmas_results", {"p_event_id": str(event["id"]),
            "p_rows": awards}).execute()
        return {"players": len(awards),
                "champions": [a["nickname_snapshot"] for a in awards if a["is_champion"]]}

    def archive(self, event):
        if event.get("event_type") != EVENT_TYPE:
            raise TurkeyBowlError("Invalid Christmas event.")
        return super().archive(event)


def christmas_award_ids(rows):
    rows = list(rows)
    if not rows:
        return set(), set()
    low = min(float(r["weekly_score"]) for r in rows)
    return ({str(r["player_id"]) for r in rows if r.get("is_champion")},
            {str(r["player_id"]) for r in rows if abs(float(r["weekly_score"]) - low) < .0005})


@contextmanager
def event_lease(service, event, *, force=False):
    token = str(uuid4())
    eid = str(event["id"])
    acquired = service.store.client.rpc("claim_christmas_refresh", {
        "p_event_id": eid, "p_token": token, "p_force": force}).execute().data
    try:
        yield bool(acquired)
    finally:
        if acquired:
            try:
                service.store.client.rpc("release_christmas_refresh", {
                    "p_event_id": eid, "p_token": token}).execute()
            except Exception:
                logging.getLogger(__name__).warning("Christmas refresh lease release failed; expires automatically")


def refresh_christmas(store, *, force=False):
    service = ChristmasBowlService(store)
    now = datetime.now(UTC)
    event = service.event(2026)
    if (not event or event.get("finalized_at") or now < parse_timestamp(event["opens_at"])
        or (not force and now > parse_timestamp(event["locks_at"]) + timedelta(days=5))):
        return {"status": "outside active event"}
    with event_lease(service, event, force=force) as acquired:
        if not acquired:
            return {"status": "already refreshing or recently refreshed"}
        # Provider sessions are isolated and closed after every attempt.
        with provider_scope():
            return run_auto(store, now=now, service=service, event=event, allow_late=force)


# One background task per Streamlit process, only when the Christmas page is open.
# The database lease coordinates with Actions and all other app instances.
_guard = Lock()
_last_attempt = 0.0
_worker = None


def maybe_refresh_christmas(store, event):
    from time import monotonic
    global _last_attempt, _worker
    now = datetime.now(UTC)
    if (event.get("finalized_at") or now < parse_timestamp(event["opens_at"])
        or now > parse_timestamp(event["locks_at"]) + timedelta(days=5)):
        return
    with _guard:
        if (_worker and _worker.is_alive()) or monotonic() - _last_attempt < 60:
            return
        _last_attempt = monotonic()
        def work():
            worker_store = None
            try:
                worker_store = store.new_refresh_store() if hasattr(store, "new_refresh_store") else store
                refresh_christmas(worker_store)
            except Exception as exc:
                logging.getLogger(__name__).warning("Christmas refresh failed (%s)", type(exc).__name__)
            finally:
                if worker_store is not None and worker_store is not store:
                    worker_store.close_refresh_store()
        _worker = Thread(target=work, daemon=True, name="christmas-bowl-refresh")
        _worker.start()
