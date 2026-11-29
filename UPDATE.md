# Daily dashboard update (for the morning check-in)

> Once the GitHub Action "Sync Strava and WHOOP" is connected (state/tokens.enc exists and
> recent commits say "Auto update"), it adds rides and WHOOP mornings by itself every 30 minutes.
> Then skip steps 1–2 below: only do step 3 (plan rows), run build.py, commit if anything
> changed, and do step 6 (sync to the Claude dashboard).

The site is `index.html`, built by `python3 build.py` from `template.html` and `data/*.json`.
Netlify publishes the repository root on every push. There is no build step on Netlify, so
`index.html` must be rebuilt and committed.

## Each morning

1. **Rides.** From Strava `get-recent-activities`, take every Ride or VirtualRide dated after
   the last date in `data/rides.json`. Skip runs and other sports. For each ride:
   - `get-activity-details` → moving time, distance, average watts, average and max HR.
   - `get-activity-streams` with `types: ["time","watts"]`, `resolution: "medium"`,
     `summary_only: true` → `statistics.watts.normalized_power` (np) and `statistics.watts.max` (max_w).
   - Append to `data/rides.json`:
     `{"date","strava_id","name","indoor" (true for VirtualRide),"moving_h","np","avg_w","avg_hr","max_hr","max_w","km"}`
   - Do not add a ride that has no power data; note it in the check-in instead.
   - **Sweet-spot efforts:** call `get-activity-laps` for each new ride. Every lap of 8–40 min
     with average power 215–250 W is a sweet-spot effort. Append one row per effort to
     `data/sweet_spot_extra.json`:
     `{"key": "YYYY-MM-DD #n","date","session": "Planned session, outdoor" (or "Planned session, indoor"; "Unplanned, outdoor" if the plan had no sweet spot that day),"effort": n,"minutes","avg_w","avg_hr","max_hr","terrain": "Climb" if the lap gained ≥ 60 m else "Flat","in_band": 224 <= avg_w <= 240}`
2. **WHOOP.** Use the structured daily summary (timezone Asia/Singapore), plus `whoop_list_sleeps`
   in structured mode for in-bed and awake milliseconds. Append one row per new morning
   to `data/whoop.json`:
   `{"date" (wake date, local),"recovery","rhr","hrv","bedtime" ("HH:MM" local),"bed_h" (hours after midnight, negative before midnight),"asleep_h" ((in_bed - awake)/3.6e6),"sleep_perf","consistency"}`
   Leave `load_day_before` out; `build.py` fills it.
3. **Plan.** If the coach changes the plan, edit or add rows in `data/week.json`
   (`date, dow, type ("ride"|"rest"), short (a 2–5 word title), plan, planned_h_max, indoor`,
   other fields null/"" and `status: "upcoming"`). Actuals for dates after 20 Nov are filled by
   `build.py` from rides. The plan card is a month calendar (arrows switch month, tap a day for details) built from all rows in `data/week.json`; it opens on the month of the next planned day. For a new week, add its 7 rows and a short summary keyed by its Monday in `data/week_notes.json` (under 70 characters, e.g. "Target 250–290 TSS · FTP test Thu"). The "Form and forecast" section projects fitness from the planned rows (NP cap in the plan text × planned hours), so keep "NP ≤N W" in each ride plan. Keep `short` titles to 2–5 words.
4. Run `python3 build.py`. It prints CTL, ATL and TSB. It must finish without errors.
5. Commit `data/`, `out/` and `index.html` with message `Daily update YYYY-MM-DD` and push to `main`.
6. **Sync the Claude dashboard** (artifact https://claude.ai/artifact/XGAw1RAm8FtV3hmRTzFhkn, the
   same data shown inside Claude). `build.py` writes `out/fitness_daily.json`, `out/whoop.json`,
   `out/week.json` and `out/sweet_spot.json`.
   - Upload each file with the Artifact tool: `url` = the artifact URL, `asset: true`,
     `file_path` = the file (one file per call). Each result gives a `/_blob/<id>` url.
   - `ArtifactData` `get` on collection `datasets`, doc ids `fitness_daily`, `whoop`, `week`,
     `sweet_spot`, to read each document's current `version`.
   - One `ArtifactData` `batch` of four `update` writes (each with its `if_version`) setting
     `source: {"kind":"file","name":"<name>.json","url":"/_blob/<id>","format":"json"}` and
     `updated: {"at": "<now, ISO UTC>", "by": "Claude, daily update"}`. `format: "json"` is required.
   - Never change `files/index.html` or any other dataset. If this step fails, say
     "Claude dashboard not updated: <reason>"; the GitHub page is still fine.

## Rules
- Only real numbers from Strava and WHOOP. Never invent a value; leave a day out if data is missing.
- No GPS data and no raw WHOOP mode.
- FTP is set in `build.py` (`FTP = 255`). Change it only when the athlete confirms a new FTP. After changing it, also bump `VERSION` in `scripts/metrics.py` so the sync job re-analyses every ride with the new FTP (zones, IF and TSS depend on it). The Power zones section follows FTP automatically.
- `data/static.json` (power curve, durability, sweet spot, weight and so on) is a snapshot from
  20 Nov 2026. It is refreshed by hand in a coaching chat, not here.
