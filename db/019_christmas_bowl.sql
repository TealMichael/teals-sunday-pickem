-- TEAL'S SUNDAY PICK'EM — FOOTBALL APP. Additive Christmas extension.
-- Requires 018_turkey_bowl.sql already installed.
BEGIN;
ALTER TABLE pickem.special_events DROP CONSTRAINT IF EXISTS special_events_event_type_check;
ALTER TABLE pickem.special_events ADD CONSTRAINT special_events_event_type_check
  CHECK (event_type IN ('turkey_bowl','christmas_bowl'));
ALTER TABLE pickem.special_events ADD COLUMN IF NOT EXISTS refresh_token uuid;
ALTER TABLE pickem.special_events ADD COLUMN IF NOT EXISTS refresh_lease_until timestamptz;
ALTER TABLE pickem.special_events ADD COLUMN IF NOT EXISTS refresh_attempt_at timestamptz;
ALTER TABLE pickem.special_results ADD COLUMN IF NOT EXISTS event_type text NOT NULL DEFAULT 'turkey_bowl';
INSERT INTO pickem.special_events(event_type,season,nfl_week,game_date,opens_at,locks_at)
VALUES ('christmas_bowl',2026,16,'2026-12-25','2026-12-22 00:00:00-05','2026-12-25 12:55:00-05')
ON CONFLICT (event_type,season) DO NOTHING;

CREATE OR REPLACE FUNCTION pickem.guard_christmas_publish()
RETURNS trigger LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
BEGIN
  IF NEW.event_type='christmas_bowl' AND OLD.published_at IS NULL AND NEW.published_at IS NOT NULL
     AND clock_timestamp()>=NEW.locks_at THEN
    RAISE EXCEPTION 'Christmas pool publication has closed.';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_guard_christmas_publish ON pickem.special_events;
CREATE TRIGGER trg_guard_christmas_publish BEFORE UPDATE ON pickem.special_events
FOR EACH ROW EXECUTE FUNCTION pickem.guard_christmas_publish();

-- Atomic save + invalidate confirmation, with existing SQL guards on both tables.
CREATE OR REPLACE FUNCTION pickem.save_christmas_pick(p_event_id uuid,p_player_id uuid,p_position text,p_starter uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
DECLARE lid uuid; old_starter uuid;
BEGIN
  IF p_position IS NULL OR p_position NOT IN ('QB','RB','WR','TE','K') OR p_starter IS NULL THEN
    RAISE EXCEPTION 'Invalid Christmas starter.';
  END IF;
  PERFORM 1 FROM pickem.special_events WHERE id=p_event_id AND event_type='christmas_bowl'
    AND published_at IS NOT NULL AND clock_timestamp()>=opens_at AND clock_timestamp()<locks_at FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'Christmas picks are closed.'; END IF;
  INSERT INTO pickem.special_lineups(event_id,player_id) VALUES(p_event_id,p_player_id)
    ON CONFLICT(event_id,player_id) DO NOTHING;
  SELECT id INTO STRICT lid FROM pickem.special_lineups WHERE event_id=p_event_id AND player_id=p_player_id FOR UPDATE;
  SELECT pool_player_id INTO old_starter FROM pickem.special_picks WHERE lineup_id=lid AND position=p_position;
  IF old_starter IS DISTINCT FROM p_starter THEN
    INSERT INTO pickem.special_picks(lineup_id,position,pool_player_id,emergency_pool_player_id)
    VALUES(lid,p_position,p_starter,NULL) ON CONFLICT(lineup_id,position)
    DO UPDATE SET pool_player_id=excluded.pool_player_id,emergency_pool_player_id=NULL;
    UPDATE pickem.special_lineups SET confirmed_at=NULL WHERE id=lid;
  END IF;
  IF clock_timestamp()>=(SELECT locks_at FROM pickem.special_events WHERE id=p_event_id) THEN
    RAISE EXCEPTION 'Christmas picks have locked.';
  END IF;
END $$;
CREATE OR REPLACE FUNCTION pickem.confirm_christmas_lineup(p_event_id uuid,p_player_id uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
DECLARE lid uuid;
BEGIN
  PERFORM 1 FROM pickem.special_events WHERE id=p_event_id AND event_type='christmas_bowl'
    AND published_at IS NOT NULL AND clock_timestamp()>=opens_at AND clock_timestamp()<locks_at FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'Christmas picks are closed.'; END IF;
  SELECT id INTO STRICT lid FROM pickem.special_lineups WHERE event_id=p_event_id AND player_id=p_player_id FOR UPDATE;
  IF (SELECT count(*) FROM pickem.special_picks WHERE lineup_id=lid)<>5 THEN
    RAISE EXCEPTION 'Save all five starters first.';
  END IF;
  UPDATE pickem.special_lineups SET confirmed_at=clock_timestamp() WHERE id=lid;
  IF clock_timestamp()>=(SELECT locks_at FROM pickem.special_events WHERE id=p_event_id) THEN
    RAISE EXCEPTION 'Christmas picks have locked.';
  END IF;
END $$;

-- Extra Christmas-only protection: legacy Thanksgiving behavior untouched.
CREATE OR REPLACE FUNCTION pickem.guard_christmas_backup()
RETURNS trigger LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
BEGIN
  IF NEW.emergency_pool_player_id IS NOT NULL AND EXISTS(
    SELECT 1 FROM pickem.special_lineups l JOIN pickem.special_events e ON e.id=l.event_id
    WHERE l.id=NEW.lineup_id AND e.event_type='christmas_bowl') THEN
    RAISE EXCEPTION 'Christmas Bowl has no emergency backups.';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_guard_christmas_backup ON pickem.special_picks;
CREATE TRIGGER trg_guard_christmas_backup BEFORE INSERT OR UPDATE ON pickem.special_picks
FOR EACH ROW EXECUTE FUNCTION pickem.guard_christmas_backup();

-- Atomic archive: season results and badges become visible in one transaction.
CREATE OR REPLACE FUNCTION pickem.archive_christmas_results(p_event_id uuid,p_rows jsonb)
RETURNS void LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
DECLARE ev pickem.special_events%rowtype; stamp timestamptz;
BEGIN
  SELECT * INTO STRICT ev FROM pickem.special_events WHERE id=p_event_id AND event_type='christmas_bowl' FOR UPDATE;
  IF ev.published_at IS NULL OR clock_timestamp()<(((ev.game_date+1)::timestamp+interval '9 hours') AT TIME ZONE 'America/New_York')
    OR (SELECT count(*) FROM pickem.special_games WHERE event_id=ev.id AND game_status='FINAL')<>3
    OR EXISTS(SELECT 1 FROM pickem.special_pool WHERE event_id=ev.id AND (score_status<>'FINAL' OR score_updated_at IS NULL))
    OR NOT EXISTS(SELECT 1 FROM pickem.special_pool WHERE event_id=ev.id) THEN
    RAISE EXCEPTION 'Christmas results are not ready for finalization.';
  END IF;
  stamp:=coalesce(ev.finalized_at,clock_timestamp());
  IF p_rows IS NULL OR jsonb_typeof(p_rows)<>'array' THEN
    RAISE EXCEPTION 'Christmas archive requires an array of awards.';
  END IF;
  IF jsonb_array_length(p_rows)<>(SELECT count(*) FROM (
    SELECT l.id FROM pickem.special_lineups l JOIN pickem.special_picks p ON p.lineup_id=l.id
    WHERE l.event_id=ev.id GROUP BY l.id HAVING count(*)=5) q) THEN
    RAISE EXCEPTION 'Christmas archive participant count mismatch.';
  END IF;
  -- Exact qualifying IDs (not just row count) and no duplicate IDs.
  IF EXISTS (
    WITH eligible AS (
      SELECT l.player_id FROM pickem.special_lineups l JOIN pickem.special_picks p ON p.lineup_id=l.id
      WHERE l.event_id=ev.id GROUP BY l.id,l.player_id HAVING count(*)=5
    ), submitted AS (SELECT player_id FROM jsonb_to_recordset(p_rows) AS r(player_id uuid))
    (SELECT player_id FROM eligible EXCEPT SELECT player_id FROM submitted)
    UNION ALL (SELECT player_id FROM submitted EXCEPT SELECT player_id FROM eligible)
  ) THEN RAISE EXCEPTION 'Christmas archive participant identity mismatch.'; END IF;
  IF EXISTS (
    WITH totals AS (
      SELECT l.player_id,sum(coalesce(sp.manual_score_override,sp.score_total)) AS points
      FROM pickem.special_lineups l JOIN pickem.special_picks p ON p.lineup_id=l.id
      JOIN pickem.special_pool sp ON sp.id=p.pool_player_id
      WHERE l.event_id=ev.id GROUP BY l.id,l.player_id HAVING count(*)=5
    ), ranked AS (
      SELECT r.*,rank() OVER (ORDER BY weekly_score DESC) AS expected_rank
      FROM jsonb_to_recordset(p_rows) AS r(player_id uuid,weekly_score numeric,finish_rank integer,season_points integer,is_champion boolean)
    )
    SELECT 1 FROM ranked r JOIN totals t USING(player_id)
    WHERE r.weekly_score IS NULL OR abs(r.weekly_score-t.points)>0.051
      OR r.finish_rank IS DISTINCT FROM r.expected_rank
      OR r.is_champion IS DISTINCT FROM (r.expected_rank=1)
      OR r.season_points IS DISTINCT FROM (CASE r.expected_rank WHEN 1 THEN 12 WHEN 2 THEN 9 WHEN 3 THEN 7 WHEN 4 THEN 6 WHEN 5 THEN 5 WHEN 6 THEN 4 WHEN 7 THEN 3 WHEN 8 THEN 2 WHEN 9 THEN 1 ELSE 0 END)
  ) THEN RAISE EXCEPTION 'Christmas archive scoring mismatch.'; END IF;
  INSERT INTO pickem.special_results(event_id,event_type,season,nfl_week,player_id,nickname_snapshot,emoji_snapshot,
    weekly_score,finish_rank,season_points,is_champion,finalized_at)
  SELECT ev.id,ev.event_type,ev.season,ev.nfl_week,r.player_id,r.nickname_snapshot,r.emoji_snapshot,
    r.weekly_score,r.finish_rank,r.season_points,r.is_champion,stamp
  FROM jsonb_to_recordset(p_rows) AS r(player_id uuid,nickname_snapshot text,emoji_snapshot text,
    weekly_score numeric,finish_rank integer,season_points integer,is_champion boolean)
  ON CONFLICT(event_id,player_id) DO UPDATE SET event_type=excluded.event_type,weekly_score=excluded.weekly_score,
    finish_rank=excluded.finish_rank,season_points=excluded.season_points,is_champion=excluded.is_champion,
    nickname_snapshot=excluded.nickname_snapshot,emoji_snapshot=excluded.emoji_snapshot;
  UPDATE pickem.special_events SET finalized_at=stamp WHERE id=ev.id;
END $$;

-- Correct a player's score and all affected archived awards in one transaction.
CREATE OR REPLACE FUNCTION pickem.correct_christmas_score(
  p_event_id uuid,p_pool_id uuid,p_score numeric,p_note text,p_rows jsonb
) RETURNS void LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
DECLARE ev pickem.special_events%rowtype;
BEGIN
  SELECT * INTO STRICT ev FROM pickem.special_events WHERE id=p_event_id AND event_type='christmas_bowl' FOR UPDATE;
  IF clock_timestamp()<ev.locks_at OR ev.published_at IS NULL OR length(trim(coalesce(p_note,'')))<3
     OR (p_score IS NOT NULL AND (p_score<-100 OR p_score>250)) THEN
    RAISE EXCEPTION 'Invalid Christmas score correction.';
  END IF;
  UPDATE pickem.special_pool SET manual_score_override=p_score,manual_override_note=p_note
    WHERE event_id=ev.id AND id=p_pool_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'Player is not in the Christmas pool.'; END IF;
  IF ev.finalized_at IS NOT NULL THEN
    IF p_rows IS NULL OR jsonb_typeof(p_rows)<>'array' THEN RAISE EXCEPTION 'Revised Christmas awards required.'; END IF;
    PERFORM pickem.archive_christmas_results(ev.id,p_rows);
  ELSIF p_rows IS NOT NULL THEN
    RAISE EXCEPTION 'Provisional Christmas scores cannot publish awards.';
  END IF;
END $$;

-- Separate event lease: no Sunday refresh protocol changes.
CREATE OR REPLACE FUNCTION pickem.claim_christmas_refresh(p_event_id uuid,p_token uuid,p_force boolean)
RETURNS boolean LANGUAGE plpgsql SET search_path=pickem,pg_temp AS $$
BEGIN
  UPDATE pickem.special_events SET refresh_token=p_token,refresh_lease_until=clock_timestamp()+interval '15 minutes',
    refresh_attempt_at=clock_timestamp()
  WHERE id=p_event_id AND event_type='christmas_bowl'
    AND (refresh_lease_until IS NULL OR refresh_lease_until<clock_timestamp())
    AND (p_force OR refresh_attempt_at IS NULL OR refresh_attempt_at<clock_timestamp()-interval '4 minutes');
  RETURN FOUND;
END $$;
CREATE OR REPLACE FUNCTION pickem.release_christmas_refresh(p_event_id uuid,p_token uuid)
RETURNS void LANGUAGE sql SET search_path=pickem,pg_temp AS $$
  UPDATE pickem.special_events SET refresh_token=NULL,refresh_lease_until=NULL
  WHERE id=p_event_id AND event_type='christmas_bowl' AND refresh_token=p_token;
$$;
DO $$
DECLARE signature text;
BEGIN
  FOREACH signature IN ARRAY ARRAY['save_christmas_pick(uuid,uuid,text,uuid)','confirm_christmas_lineup(uuid,uuid)',
    'archive_christmas_results(uuid,jsonb)','correct_christmas_score(uuid,uuid,numeric,text,jsonb)','claim_christmas_refresh(uuid,uuid,boolean)','release_christmas_refresh(uuid,uuid)'] LOOP
    EXECUTE 'REVOKE ALL ON FUNCTION pickem.'||signature||' FROM PUBLIC,anon,authenticated';
    EXECUTE 'GRANT EXECUTE ON FUNCTION pickem.'||signature||' TO service_role';
  END LOOP;
END $$;
REVOKE ALL ON FUNCTION pickem.guard_christmas_publish(),pickem.guard_christmas_backup() FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION pickem.guard_christmas_publish(),pickem.guard_christmas_backup() TO service_role;
NOTIFY pgrst,'reload schema';
COMMIT;
