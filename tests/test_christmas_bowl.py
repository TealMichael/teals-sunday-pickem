from datetime import datetime, timezone, timedelta
from base64 import b64decode
from struct import unpack
from pathlib import Path
from types import SimpleNamespace
import pytest
from christmas_bowl import ChristmasBowlService, christmas_games, christmas_award_ids, complete_bundle
from christmas_badges import SpecialTrophyIds, christmas_badges_for
from turkey_bowl import TurkeyBowlError, TurkeyBowlService
from gate4 import build_weekly_leaderboard, build_season_standings
from weekly import POSITIONS

EVENT=dict(id="christmas",event_type="christmas_bowl",season=2026,nfl_week=16,game_date="2026-12-25",locks_at="2026-12-25T17:55:00Z")
def game(a,b,k,id):
    return dict(away_team=a,home_team=b,kickoff_at=k,provider_event_id=id)
GAMES=[game("GB","CHI","2026-12-25T18:00:00Z","1"),game("BUF","DEN","2026-12-25T21:30:00Z","2"),game("LAR","SEA","2026-12-26T01:15:00Z","3")]

def test_christmas_local_date_and_exact_three_matchups():
    extras=[game("HOU","PHI","2026-12-25T01:15:00Z","4"),game("IND","CIN","2026-12-26T21:30:00Z","5")]
    assert christmas_games(EVENT,GAMES+extras)==GAMES
    with pytest.raises(TurkeyBowlError): christmas_games(EVENT,GAMES[:2])
    with pytest.raises(TurkeyBowlError): christmas_games(EVENT,GAMES+[game("KC","DET","2026-12-25T20:00:00Z","4")])
    with pytest.raises(TurkeyBowlError): christmas_games(EVENT,[*GAMES[:2],dict(GAMES[2],provider_event_id="1")])

def test_complete_unconfirmed_qualifies_and_partial_does_not():
    picks=[dict(lineup_id="full",position=p,pool_player_id=p) for p in POSITIONS]+[dict(lineup_id="partial",position="QB",pool_player_id="QB")]
    bundle=dict(lineups=[dict(id="full",player_id="a"),dict(id="partial",player_id="b")],picks=picks,
                players=[dict(id="a",nickname="A"),dict(id="b",nickname="B")],
                pool=[dict(id=p,player_name=p,position=p,score_total=10) for p in POSITIONS],games=[])
    board=build_weekly_leaderboard(complete_bundle(bundle))
    assert [(r["player_id"],r["score"],r["rank"],r["confirmed"]) for r in board]==[("a",50,1,False)]

def test_privacy_before_lock():
    with pytest.raises(TurkeyBowlError,match="private"):
        ChristmasBowlService(None).public_bundle(dict(EVENT,locks_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()))

def test_badges_ties_and_multiple_awards():
    rows=[dict(player_id="a",weekly_score=90,is_champion=True),dict(player_id="b",weekly_score=10),dict(player_id="c",weekly_score=10)]
    tree,coal=christmas_award_ids(rows)
    assert tree=={"a"} and coal=={"b","c"}
    ids=SpecialTrophyIds({"a","b"},tree,coal)
    assert "a" in ids and "b" in ids
    for pid in ("a","b"):
        h=christmas_badges_for(pid,ids)[0]
        assert 'width="18" height="18"' in h
        raw=b64decode(h.split("base64,")[1].split('"')[0])
        assert unpack(">II",raw[16:24])==(36,36)

def test_result_reads_scoped_and_aggregate_once():
    r=[dict(event_type="turkey_bowl",player_id="a",season_points=12,weekly_score=40),
       dict(event_type="christmas_bowl",player_id="a",season_points=9,weekly_score=30)]
    class Query:
        def __getattr__(self,k): return lambda *a,**kw:self
        def execute(self): return SimpleNamespace(data=r)
    store=SimpleNamespace(client=SimpleNamespace(table=lambda _:Query()),get_weekly_results=lambda **kw:[dict(player_id="a",season_points=7,weekly_score=20)])
    assert len(TurkeyBowlService(store).results())==1
    assert len(ChristmasBowlService(store).results())==1
    from season_results import season_results_with_turkey
    combined=season_results_with_turkey(store,2026)
    assert len(combined)==3
    assert build_season_standings(combined)[0]["season_points"]==28

def test_autosave_checks_database_and_confirm_requires_readback():
    now=datetime.now(timezone.utc);event=dict(EVENT,opens_at=(now-timedelta(hours=1)).isoformat(),locks_at=(now+timedelta(hours=1)).isoformat(),published_at="yes")
    calls=[]
    class Client:
        def rpc(self,name,payload):
            calls.append((name,payload));return SimpleNamespace(execute=lambda:None)
    svc=ChristmasBowlService(SimpleNamespace(client=Client()))
    svc.lineup=lambda *a:(None,[])
    with pytest.raises(TurkeyBowlError,match="verified"):svc.save_pick(event,"a","QB","qb")
    assert calls[-1][0]=="save_christmas_pick"
    svc.lineup=lambda *a:({"confirmed_at":None},[dict(position=p,pool_player_id=p.lower()) for p in POSITIONS])
    svc.save_pick(event,"a","QB","qb")
    with pytest.raises(TurkeyBowlError,match="verified"):svc.confirm(event,"a")

def test_sql_isolated_service_role_and_lock():
    sql=Path("db/019_christmas_bowl.sql").read_text()
    assert "FROM PUBLIC,anon,authenticated" in sql
    assert "clock_timestamp()<locks_at" in sql
    assert "ON CONFLICT (event_type,season) DO NOTHING" in sql
    assert "ON CONFLICT(event_id,player_id) DO UPDATE" in sql
    assert "pickem.weekly_results" not in sql


def test_verified_saved_schedule_scores_even_without_schedule_providers(monkeypatch):
    """A successful CDN refresh is not hostage to a second schedule download."""
    import christmas_bowl as cb
    import turkey_bowl as tb
    from nfl_sources import ESPNProvider

    class Clock(datetime):
        current=datetime(2026,12,25,18,5,tzinfo=timezone.utc)
        @classmethod
        def now(cls,tz=None):return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)
    monkeypatch.setattr(cb,"datetime",Clock)
    monkeypatch.setattr(tb,"datetime",Clock)
    event=dict(EVENT,opens_at="2026-12-22T05:00:00Z",published_at="2026-12-22T05:00:00Z")
    db_games=[dict(g,game_status="SCHEDULED") for g in GAMES]
    players=[dict(id=team,team_abbr=team,player_name=team+" QB",position="QB",score_total=0,
                  score_status="SCHEDULED") for g in GAMES for team in (g["home_team"],g["away_team"])]
    writes=[]
    class Query:
        def __init__(self,name):self.name=name
        def update(self,values):self.values=values;return self
        def eq(self,k,v):self.target=v;return self
        def upsert(self,values,**kw):self.values=values;return self
        def execute(self):
            writes.append(self.name)
            if self.name=="special_pool":
                next(p for p in players if p["id"]==self.target).update(self.values)
            elif self.name=="special_games":
                db_games[:]=self.values
            return SimpleNamespace(data=[])
    service=ChristmasBowlService(None)
    service.games=lambda _:list(db_games)
    service.pool=lambda _:list(players)
    service.table=Query
    class ESPN:
        calls=[]
        final=False
        incomplete=False
        yards=100
        wrong_id=False
        def summary(self,eid):
            self.calls.append(eid)
            g=next(g for g in GAMES if g["provider_event_id"]==eid)
            state="post" if self.final else "in"
            teams=[g["home_team"],g["away_team"]]
            def cat(n,labels,stats):
                return dict(name=n,labels=labels,athletes=[dict(athlete=dict(displayName=t+" QB"),stats=stats)])
            blocks=[]
            for t in teams:
                categories=[cat("passing",["YDS","TD","INT"],[str(self.yards),"1","0"]),
                            cat("rushing",["CAR","YDS","TD"],["1","0","0"]),
                            cat("receiving",["REC","YDS","TD"],["0","0","0"])]
                blocks.append(dict(team=dict(abbreviation=t),statistics=categories[:1] if self.incomplete else categories))
            return dict(header=dict(id="wrong" if self.wrong_id else eid,competitions=[dict(id=eid,
                status=dict(type=dict(name="STATUS_FINAL" if self.final else "STATUS_IN_PROGRESS",state=state,completed=self.final)),
                competitors=[dict(team=dict(abbreviation=t)) for t in teams])]),boxscore=dict(players=blocks))
        player_stats=staticmethod(ESPNProvider.player_stats)
    espn=ESPN()
    result=service.refresh_scores(event,espn=espn,nflverse=object())
    assert not result["errors"] and espn.calls==["1"]
    assert next(p for p in players if p["id"]=="GB")["score_total"]>0
    assert next(p for p in players if p["id"]=="BUF")["score_status"]=="SCHEDULED"
    espn.final=True;espn.incomplete=True
    result=service.refresh_scores(event,espn=espn,nflverse=object())
    assert result["errors"] and db_games[0]["game_status"]=="LIVE"
    espn.incomplete=False;espn.wrong_id=True
    assert service.refresh_scores(event,espn=espn,nflverse=object())["errors"]
    espn.wrong_id=False
    assert not service.refresh_scores(event,espn=espn,nflverse=object())["errors"]
    assert db_games[0]["game_status"]=="FINAL"
    old=next(p for p in players if p["id"]=="GB")["score_total"]
    # The next morning rechecks all three final boxes, allowing stat corrections.
    Clock.current=datetime(2026,12,26,14,15,tzinfo=timezone.utc)
    espn.yards=150;espn.calls.clear()
    result=service.refresh_scores(event,espn=espn,nflverse=object())
    assert not result["errors"] and espn.calls==["1","2","3"]
    assert next(p for p in players if p["id"]=="GB")["score_total"]>old
    assert all(g["game_status"]=="FINAL" for g in db_games)


def test_final_correction_prepares_single_atomic_rpc():
    from types import SimpleNamespace
    calls=[]
    class Client:
        def rpc(self,name,payload):
            calls.append((name,payload))
            return SimpleNamespace(execute=lambda:None)
    svc=ChristmasBowlService(SimpleNamespace(client=Client()))
    pool=[dict(id=p,position=p,player_name=p,score_total=10) for p in POSITIONS]
    svc.public_bundle=lambda e:dict(lineups=[dict(id="l",player_id="a")],
        picks=[dict(lineup_id="l",position=p,pool_player_id=p) for p in POSITIONS],
        players=[dict(id="a",nickname="A")],pool=pool,games=[])
    past=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
    svc.correct_score(dict(EVENT,locks_at=past,finalized_at=past),"QB",20,"Verified stat correction")
    assert len(calls)==1 and calls[0][0]=="correct_christmas_score"
    assert calls[0][1]["p_rows"][0]["weekly_score"]==60
    assert pool[0].get("manual_score_override") is None
