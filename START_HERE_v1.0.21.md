# Teal's Sunday Pick'em v1.0.21 — Season standings consistency

Base: supplied v1.0.20 full source. The cumulative browser update also includes the v1.0.20 changes, so it can be installed on the supplied v1.0.19 or v1.0.20 repository without SQL changes. Back up the current repository first. Do not use this update over a newer or independently modified version without reconciling differences.

## Browser installation
1. Extract the browser ZIP. Upload the contents of `teals-sunday-pickem-main` to the root of the existing GitHub repository using Add file → Upload files; preserve the `tests` folder. Do not replace or delete the rest of the repo.
2. Commit: `v1.0.21 - Unify ticker and newsletter season standings`
3. Check Actions → Pickem Quality Gate; verify Build 1.0.21 in the app (reboot Streamlit if needed).
4. Open Commish → Newsletter. Confirm the latest finalized Sunday is Week 13 and the next lineup is Week 14 (for Dec 12, 2026). Click **Regenerate from data** and compare Season Top 5 to the Season tab. Copy the newsletter after reviewing the story and link. If a data read fails, the newsletter now shows a retry error instead of silently generating incomplete standings.
5. For the clock, open Commish → Clock → Refresh Clock Preview and inspect the season standings in Preview automatic rotation. The physical display changes at its configured season slot.

No database migration, AWTRIX reinstall, NFL calls, schedule change, or scoring changes. Newsletter uses the same finalized Sunday + Turkey Bowl input as the Season tab and v1.0.20 ticker, with the same tiebreaker and approved-player inclusion. Week 12 Sunday and Thanksgiving remain separate rounds; a newsletter is an as-of-Sunday recap, so future rounds are excluded. The story compares the Sunday results against the standings just before that Sunday (including Thanksgiving if in the same week). A Turkey Bowl win cannot create a false Sunday winning streak. New source fingerprint invalidates old generated drafts. The newsletter adds one holiday-results read and one registered-player read (cached in Store), on the commissioner newsletter screen only.

## Audit scope
Season tab, ticker, newsletter and year-end champion calculation include Turkey Bowl awards. History already displays Thanksgiving separately. The profile's primary points totals already include Thanksgiving; its separate Sunday-only personal season story and weekly recap rank-movement calculation remain Sunday-only and may not match the overall championship rank. These were not altered in this urgent, focused release; their historical semantics deserve a separate review. Pulse uses Sunday scoring goals, not championship totals, and is unchanged.

## Verification
30 focused tests passed (6 new tests); broader run: 400 passed, 14 subtests passed; 3 failed and 16 collection errors caused by missing local Streamlit, Supabase/PostgREST dependencies. Entire-tree Python compilation and release guard passed. GitHub Quality Gate and live verification remain necessary. No live data was accessed or changed. Revert the update commit to roll back; no SQL to reverse.
