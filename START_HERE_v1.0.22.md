# TEAL'S SUNDAY PICK’EM — FOOTBALL APP
## v1.0.22 Christmas Bowl — Phase 3 audited release

**STOP: Repository verification.** The only destination is
https://github.com/TealMichael/teals-sunday-pickem (owner TealMichael, repo teals-sunday-pickem, branch main).
Do not upload anything to yahtzee-coach. Check the repository breadcrumb and URL again before committing.

Base: uploaded teals-sunday-pickem-main(5).zip (v1.0.21; Phase 1 audit identified commit 34b6e9487d8a2fe4031d7c246b82354d769d3f47). If main changed since the base, compare changes before installing; do not overwrite unrelated updates.

## Status
This package supersedes the earlier Phase 2 candidate. Do not mix files between packages.

- Local Python 3.12 regression suite: **651 passed**, 40 dependency deprecation warnings. Compilation and release guard passed.
- Isolated PostgreSQL integration: **39 checks passed**, including migration replay, unchanged Turkey results, privileges, locking, confirmation, eligibility, leases, archive idempotence and atomic score corrections. Uses PGlite, not production Supabase.
- Actual NFL game IDs, schedule and pregame provider availability verified against ESPN, nflverse and Sleeper. Generated the eligible 46-player pool, including 25 visible choices.
- Touch-enabled Chromium at 390×844: five taps persisted, confirmation and reload passed, edit required re-confirmation, final dual awards at 18 CSS pixels and no horizontal overflow. System dark preference checked; current app uses its own light theme. Test used synthetic records, not production players.
- Actual Christmas live/final box scores cannot be tested before the games. Production Supabase, real iPhone and hosted GitHub Quality Gate remain post-install checks. No production changes made.
- Live scoring uses verified saved game IDs and rejects incomplete final summaries; final scoring is fetched again before Saturday archive. Manual late recovery remains available, with an event-specific timed lease to prevent concurrent work.

## Rules
December 25 2026 local Eastern date only: GB @ CHI 1 PM, BUF @ DEN 4:30 PM, LAR @ SEA 8:15 PM.
Pool opens Dec 22 at midnight Eastern when published; locks Friday at 12:55 PM Eastern.
Five starters, no emergency backups. Each tap saves and reads back. Complete saved fives qualify with or without confirmation; incomplete fives are excluded. Existing scoring and season rank points. Ties share full rank points; all tied last receive coal. Christmas awards displayed in 2026 and 2027, alongside Turkey awards. Saturday Dec 26 at 9 AM ET earliest finalization, after all final box scores. Final standings available in History.
Source: NFL Week 16 finalized schedule December 14, 2026, https://www.nfl.com/news/nfl-week-16-schedule-begals-colts-commanders-vikings-saturday-doubleheader (NFL official release).

## Install (controlled deployment)
1. Confirm repo breadcrumb and URL as above. Back up current main and existing Supabase database (especially special_events, special_results, special_lineups, special_picks).
2. In the **existing Supabase project that hosts the Football App's pickem schema**, open SQL Editor > new query. The original app may share a Supabase project with Yahtzee; verify by running the read-only preflight below, not by guessing from the project name. Confirm migration 018 is already installed and the Turkey results exist; save the preflight output. If that is not true, STOP. Run ONLY the separately supplied 019_christmas_bowl_AUDITED.sql (identical to db/019_christmas_bowl.sql in the audited archive). It is additive and safe to rerun. Never rerun 018, reset the project or change Yahtzee data.
3. Run the read-only SQL check below: expected one Turkey 2026 row and one Christmas 2026 row; normal Turkey published/finalized timestamps unchanged.
4. Unzip the AUDITED_BROWSER_UPDATE archive on your Mac; upload its contents, preserving directory paths. In GitHub, Add file > Upload files at repo root. Ensure hidden .github/workflows/christmas-bowl.yml is included (Finder Command+Shift+Period toggles hidden files). If GitHub's upload does not accept hidden paths, create the new workflow through Add file > Create new file with this exact path and paste its contents. Merge only changed files, including updated regression tests and db file. Do not upload the full ZIP itself.
5. Verify every changed filename appears in the commit preview, then commit to main (or a temporary branch and merge after Quality Gate). Commit message:
   Add audited Christmas Bowl using shared holiday scoring and reliable autosave
6. Wait for Pickem Quality Gate to pass (GitHub Actions). Reboot Streamlit app to ensure changed modules use the new build. Build should read 1.0.22.
7. In GitHub Actions, select **Pickem Christmas Bowl** > Run workflow > main. Existing SUPABASE_URL and SUPABASE_SECRET_KEY secrets are reused; never enter them into source files. The worker should publish the holiday pool once then refresh it. Commissioner > Week > Christmas Bowl controls has manual refresh and participation counts.
8. On iPhone, open Sunday tab and Christmas card, test with existing account (do not create fake production awards). Verify real selections persist after closing/reopening, confirm, edit and see confirmation reset, confirm again. Do not test deadline by changing production timestamps or manually finalizing fake scores.
9. Check Sunday still opens, PIN/remembered account still works, Turkey final standings and badges are unchanged, season standings and ticker/Tuesday newsletter still agree. Verify Sunday pool and emergency backups remain independent.
10. Before Friday lock, make sure participants can enter and commissioner shows counts but not picks. At 12:55 PM ET, verify locked visibility; live provider refresh should occur on scheduled jobs or nonblocking holiday page recovery. Verify no partial lineups rank. Check latest update time. After Saturday 9 AM ET and complete final boxes, check awards exactly once, season totals, badges, final results/history and separate Christmas newsletter recap.
11. If an error occurs, stop before attempting DB reset. Roll back the GitHub app to v1.0.21 if necessary, but leave new additive database objects intact and seek recovery guidance. Do not delete players or special-event records.

## Read-only SQL preflight (before migration)

```sql
SELECT to_regclass('pickem.special_events') AS event_table,
       to_regclass('pickem.special_results') AS result_table;
-- Only continue if both exist:
SELECT e.event_type,e.season,e.published_at,e.finalized_at,
       count(r.id) AS result_rows,sum(r.season_points) AS awarded_points
FROM pickem.special_events e
LEFT JOIN pickem.special_results r ON r.event_id=e.id
WHERE e.season=2026
GROUP BY e.id,e.event_type,e.season,e.published_at,e.finalized_at
ORDER BY e.event_type;
```
Expected: existing Turkey Bowl with its finalized result rows. Record the count and awarded points for comparison.

## Read-only SQL verification (after migration)
```sql
SELECT event_type, season, nfl_week, game_date,
       opens_at AT TIME ZONE 'America/New_York' AS opens_et,
       locks_at AT TIME ZONE 'America/New_York' AS locks_et,
       published_at, finalized_at
FROM pickem.special_events WHERE season=2026 ORDER BY game_date;

SELECT event_type, count(*) AS result_rows, sum(season_points) AS awarded_points
FROM pickem.special_results WHERE season=2026 GROUP BY event_type;

SELECT e.event_type, g.away_team, g.home_team, g.kickoff_at, g.game_status
FROM pickem.special_games g JOIN pickem.special_events e ON e.id=g.event_id
WHERE e.event_type='christmas_bowl' ORDER BY g.kickoff_at;

SELECT p.position,count(*) FILTER (WHERE p.is_visible) AS visible,
       count(*) AS candidates
FROM pickem.special_pool p JOIN pickem.special_events e ON e.id=p.event_id
WHERE e.event_type='christmas_bowl' AND e.season=2026
GROUP BY p.position ORDER BY p.position;
```
The Christmas games query will be empty until publishing. After publishing, expect exactly the three Christmas games and five visible players per position. No Christmas result rows before finalization. Compare Turkey count and awarded points with the preflight.

## Design boundary
The six existing special-event tables and scoring/pool methods are reused. Added Christmas-specific RPCs for atomic selection, confirmation, event lease and archive. No Sunday emergency, scoring, or provider implementation changes. Existing AWTRIX schedule is unchanged; season totals use both archived bowls. A separate Christmas ticker mode is intentionally deferred. GitHub scheduling is best effort, not a five-minute delivery guarantee. App fallback only runs on Christmas page while active. If the scheduled job is delayed, the commissioner can refresh manually or dispatch the workflow; a crashed worker lease may take up to 15 minutes to expire. Actual hosted deployment and Christmas game-day results still need verification.
