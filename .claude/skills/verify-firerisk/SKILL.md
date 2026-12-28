---
name: verify-firerisk
description: Drive the firerisk-la web app like a user and prove each screen works. Use after any change to the API, the map page or the fire spread simulator, before opening a pull request.
---

# Verify firerisk-la

**Launch.** `uv run uvicorn --factory firerisk.api:create_app --port 8017`. Ready when `curl -s localhost:8017/health` says `"status":"ok"`.
Needs `data/processed/` (not in git). Stop only the server you started.

**Drive.** `node .claude/skills/verify-firerisk/drive.mjs http://localhost:8017 OUTDIR`
It needs Playwright with Chromium: `npm i --no-save playwright`, or any copy already in the npx cache. It opens a real browser, clicks as a
user would, compares what the page shows with what the API returns, and exits 1 on the first false claim or page error.

**Evidence.** One PNG per screen in OUTDIR. Look at them: the script checks numbers, not layout.

| Screen | What proves it |
|---|---|
| Hour by hour | legend counts add up to every square; play moves the clock; a clicked square shows the API's number |
| Daily data | legend counts add up; a day without weather says so and draws no zero |
| Fire spread | a clicked fire returns; area grows with the slider; a city click is refused in words |
| Scorecard | the ranking table shows the API's numbers; test predictions can be drawn on the map |
| Town edge | the four classes add up to every square |
| Phone width | nothing scrolls sideways |

**Gotchas.** Check first that the port is free (`lsof -iTCP:8017`): an old server there answers with old code.  The first simulation after a start takes about 12 s (workers load). A city or lake click is refused on purpose.
