---
description: Run the job-agent loop once (scan, gate, tailor, fill, track)
argument-hint: "[dry-run] [scan|one|wrapup]"
---

Run the `job-run` skill from this plugin. If the arguments include `dry-run`, treat `dry_run` as true for this run regardless of preferences.

If the arguments include `scan`, `one` or `wrapup`, run only that night mode from the skill's "Night modes" section (the night runner, `night.py`, calls these one process at a time). With none of them, run the full interactive loop.

Arguments: $ARGUMENTS
