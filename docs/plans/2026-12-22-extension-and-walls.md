# Fill extension, account walls, leaner fills

Date: 2026-12-22. Follows [2026-12-19-night-runner.md](2026-12-19-night-runner.md).

## Why

Four nights (Dec 19–22) of real runs:

- About $1.20–$4.00 per job; a night of 7–8 jobs used up the 5-hour window by about 03:50 on Dec 19 and Dec 20.
- Each job: about half is the Sonnet fill session (about 37 steps, mostly single clicks and typing, plus 4–6 page snapshots of 55–120 KB) and about half is the Opus tailoring.
- 8 of the 19 "Needs you" items are account walls (Workday, lifeattiktok.com, Brassring). Credential mode copies the password to the clipboard, but a Cmd+V sent through the browser tools doesn't paste in Chrome, so the agent can never type it.
- Fixed already (PR #3): the runner missed the "You've hit your 5-hour limit" message and quit instead of waiting for the reset.

## Decisions (user, 2026-12-22)

1. AutoInternship (MIT, github.com/pqthangv/AutoInternshipClaude, `autointernship/`), locked to commit `c9f6b4f`, stored in `~/.job-agent/autointernship/`, loaded unpacked once by the user. Updated only on purpose.
2. Its profile is built from `standing-answers.yaml` and the master resume and written into the extension before each night. If that fails, the night carries on without the extension.
3. No resume stored in the extension. The tailored PDF is uploaded as today; the form audit still checks every answer before Submit.
4. Trim what each job reads (4b). Tailoring stays on Opus.
5. Test: one dry run with 2 jobs, compared against $1.56 and $1.76.
6. (2026-12-25) Keep "Needs you" items to a minimum. Brassring security answers are random secrets in the keychain. Application answers stay true: no invented experience, GPA or references.
7. (2026-12-25) Atoms: apply despite its GPA minimum, stating the real GPA.

8. (2026-12-25) OK to build. Arbitration agreements and NDAs: sign (standing answers `agreements`). Transcripts on file (`documents`). Astranis dropped: 55 hours a week at $29/hr.

Still open: a writing sample, references.

## Tasks

| # | Task | Files | Test | Order |
|---|------|-------|------|-------|
| T1 | `cdp.py`: a small stdlib Chrome DevTools client (websocket handshake and frames, `send(method, params)`), for the dedicated Chrome on port 9333 | `skills/job-setup/scripts/cdp.py` | unit test of frame encode and decode; a live smoke test, skipped without Chrome | first |
| T2 | Typing secrets without the agent seeing them: `portal_creds.py type HOST --field password\|email\|answer:N --tab <url fragment>` focuses the box in the tab and types with CDP `Input.insertText`. Brassring security answers are generated, stored in the keychain and typed the same way. portal-auth SKILL: use `type`, never the clipboard | `portal_creds.py`, portal-auth SKILL, tests | fake CDP in tests; secret never printed | after T1 |
| T3 | Extension profile: `ext_profile.py` maps standing answers and resume facts to AutoInternship's profile format; `--push` writes it to the extension's storage through its options page (CDP); night.py runs it before the scan and logs ok or skip | `skills/apply-fill/scripts/ext_profile.py`, `night.py`, tests | mapping test against the template keys; night test with a fake runner | after T1 |
| T4 | apply-fill: press "Fill with AutoInternship" first on every step, read the report with one script, fill only what's left, then the form audit as now. Without the button, fill as today | apply-fill SKILL, `job-applier.md`, `skills/apply-fill/scripts/ext_report.js` | report parsing test on a saved panel | after T3 |
| T5 | Trim reads: measure what a `one` run reads, move per-site notes out of apply-fill SKILL into `references/sites/*.md`, read only the current site's | apply-fill SKILL, new references | the existing skill tests; word count before and after | after T4 |
| T5b | Models and effort: night runs pass `--effort medium` (they inherit `high` from the user's settings today) and move to Sonnet 5.6; tailoring moves to Opus 5.6. Compare resume gate results and cost before keeping it | `night.py`, job-run SKILL, tests | command test; T7 | after T5 |
| T6 | Install doc, troubleshooting, credit line | README, docs/how-it-works.md, troubleshooting.md | link check | last |
| T7 | Dry run, 2 jobs; compare cost per job and step counts | none | night log | after all |

User steps: Load unpacked once (T1 setup), and paste the `autoMode` block into `~/.claude/settings.json`. Without it, auto mode blocked Submit on C3 AI and Daikin and a click on ByteDance.
