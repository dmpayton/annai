# annai — handoff (2026-12-09)

**State:** design and plan written and committed; nothing built yet.
Owner approved the design. Plan not yet started.

## Read first
- `docs/specs/2026-12-09-annai-design.md`: the approved design.
- `docs/plans/2026-12-09-annai.md`: 7 tasks, ready to execute.

## To resume
Start a session in `~/dev/annai` and say:
> Execute `docs/plans/2026-12-09-annai.md` subagent-driven.

## Decisions (owner)
- Python Playwright (sync API), not JS.
- No MoviePy. Frames never pass through Python; ffmpeg joins clips.
  MoviePy only if music or picture-in-picture are ever wanted.
- Separate `record` (all scenes or named ones) and `build` steps, plus `status`.
- Captions, cards, highlights, fades, and blur are drawn in the page (overlay JS).
- Name: annai (案内, "guidance"). Free on PyPI as of 2026-12-09.
- Will serve Root Access and SJVAir via per-site settings files.

## Source material for Task 7 (keyholders example)
Copies are in `reference/` (scratchpad originals may be wiped):
- `/tmp/claude-1000/s/601058223470/scratchpad/kh-demo/run5.js` + `lib.js`: the working JS demo script.
- `/tmp/claude-1000/s/601058223470/scratchpad/kh-email/shifts.html`, `gap.html`: the rendered emails.
- Finished v5 video: `~/Videos/keyholders-demo.mp4`.
- Dev site: rootaccess keyholders worktree, container `rootaccess-web-keyholders`, http://localhost:8003. Login is a Django session for staff@test.com (no password). Dev data baseline: Shift 26, ScheduleEntry 12.

## Working rules carried over
- Orchestrator doesn't write code; agents do. Reviews: Sonnet for small diffs, Opus for the final review.
- No AI attribution in commits. Never push without being asked.
- Cached Chromium: `~/.cache/ms-playwright/chromium-1228/chrome-linux64/chrome`.
