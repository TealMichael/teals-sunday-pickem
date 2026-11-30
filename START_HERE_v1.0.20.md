# Teal's Sunday Pick'em v1.0.20 — Clock season standings

**Base:** supplied v1.0.19 Turkey Badges Everywhere full source.

This browser update contains only changed/new files; upload the contents of the enclosed `teals-sunday-pickem-main` folder into the existing GitHub repository on `main`. Keep the existing repository and all other files. Upload the five Python files, the `tests` folder, and this note together. Do not upload the enclosing folder or the ZIP itself. No SQL, secrets, workflows, or AWTRIX changes required.

Commit: `v1.0.20 - Fix Turkey Bowl season standings on AWTRIX`

1. Record your current GitHub commit and download its ZIP before updating.
2. Upload the files via Add file → Upload files. Check `season_results.py` is at the root and the test files are under `tests/`.
3. Commit to main and check Actions → Pickem Quality Gate. Reboot Streamlit from Manage app if necessary; verify Build 1.0.20.
4. Commissioner → AWTRIX Clock → Refresh Clock Preview → Preview automatic rotation. Compare the Season standings message with the app's Season tab. The physical clock will display the corrected message on its next eligible season slot, not necessarily immediately. The regular Sunday round counts only once archived.
5. If the preview fails to update, inspect snapshot age and hosted logs for `Clock snapshot refresh failed for week`. The last good snapshot is preserved. Do not change SQL or reset clock settings.

## Changes
- Common finalized season results helper used by the season screen, recap, profile, and ticker. Sunday-only story and stats inputs remain separate. Week 12 Sunday and Thanksgiving remain distinct rounds. Existing year-end champion archive already includes Turkey Bowl results and is unchanged.
- Clock snapshot refresh logs failure class/week ID without raw exception text; retains best-effort operation and revision fencing.
- New build key and warm-module guards. No change to schedules, NFL provider calls, points, badges, privacy, or saved data. One additional season-filtered `special_results` read per snapshot build.

## Verification
59 focused tests passed, including 5 new regression tests; 14 subtests passed. Entire-tree compile and release guard passed. Broader test run: 394 passed, 3 failed and 16 collection errors due to unavailable Streamlit/Supabase/PostgREST dependencies (including incomplete Streamlit test import). Pinned dependencies could not be installed here. Hosted quality gate and live preview remain required. No live data was read or written.

Rollback: revert the update commit (no database migration to reverse), then reboot Streamlit if necessary.
