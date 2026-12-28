# firerisk-la

For each 1 km cell in Los Angeles County: how likely is a VIIRS fire detection tomorrow?
Contract and layout: `BRIEF.md`. Choices: `DECISIONS.md`. Numbers: `RESULTS.md`. Known problems: `REVIEW.md`.
If `context/HANDOFF.md` exists (private, gitignored), read it first.

## Commands
- Install: `uv sync`. Tests: `uv run pytest -q` (baseline: 82 passed, 1 strict xfail for REVIEW.md finding 1).
- App: `uv run uvicorn --factory firerisk.api:create_app`, map at http://127.0.0.1:8000, API docs at /docs.
- Screens: follow `.claude/skills/verify-firerisk/SKILL.md` after any change to the API or the page, then look at the pictures.
- Fire spread: `uv run python -m firerisk.hourly` (hourly wind), then `uv run python -m firerisk.backtest` (scores, about 2 minutes).

## Rules
- The owner must be able to defend every choice. Explain each in plain words, log it in `DECISIONS.md` as
  `status: proposed`, and mark it confirmed only when the owner says so.
- No leakage: weather for day D comes from a forecast issued on D-1. LF2024 fuels leak for dates before 2025.
- Never print, log or copy the key in `.env`. Load it with `set -a; . ./.env; set +a`.
- Raw data stays unmodified, with a sidecar (`firerisk.provenance`).
- Prefer existing libraries. Unit tests use small synthetic data.
- Ask before: new dataset downloads (say size and source), commits, pushes, deploys, account sign-ups.
- Claim only what was measured. Three days of one event is not evidence of skill.
- Nothing from `context/` goes into commits, the app or the README.
