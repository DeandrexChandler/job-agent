# Night runner: spec and plan (2026-12-19)

## Goal

Run job-agent by itself every night at 3:00 on the user's MacBook Pro and get the most applications out of each Claude subscription window:

- Keep JobRight as the job source and the current resume skills (`select_only`, `skills_mode: truthful`).
- Stop hitting the usage limit at 3 or more jobs: cut what each job costs, and run one job at a time in a fresh process.
- When a job blocks (sign-in, account, CAPTCHA), park it and go on to the next one. Nobody is awake.
- When the usage limit hits, wait for the reset and go on. No new job starts after 09:00. A job already started may finish.
- Remove the Simplify source and its backlog.

Borrowed from [pqthangv/AutoInternshipClaude](https://github.com/pqthangv/AutoInternshipClaude) (MIT): reading postings from the job sites' public job data instead of the browser, a screen for jobs the user cannot take, cheaper models for form work, and a deterministic check before Submit. Their Chrome extension is held back: measure first (see Measuring).

## Decisions (from the user, 2026-12-08 to 2026-12-19)

| Topic | Decision |
|---|---|
| Stop time | 09:00. No new job after it; a started job finishes. |
| Usage limit | Wait for the reset when it lands before 09:00, then continue. |
| Mac | MacBook Pro, plugged in, lid always open. Scheduled wake at 02:55 (`pmset repeat`, the user runs it). Stronger `caffeinate -s -i`. |
| Nightly script | Runs from `~/.job-agent` and the installed plugin, never from `~/Documents` (macOS blocks launchd there: every 3:00 run since Dec 1 failed with EPERM). |
| Accounts | Credential mode on. The agent may create portal accounts, sign in and enter email codes. Passwords only through `portal_creds.py` (keychain, clipboard paste); the agent never sees or stores one. Account email `deandrechan13@gmail.com`. CAPTCHAs always park. If Claude declines a step, the job parks and the run moves on. |
| Known accounts | Any portal host in the tracker or `state/portals.json` counts as an account the user has. |
| Models | Sonnet for scan, gate, filling and checks. Opus for tailoring and written answers. |
| Posting reader | Port it, public documented endpoints only (repo rule: no private APIs). |
| Extension | Not now. Revisit after measuring. |
| Simplify | Remove code, docs, tests, preferences entry and the two state files. Indeed stays as fallback. |
| Auto-submit | Stays on. GenAI-flagged postings are never auto-submitted. |

## Why it costs so much today (from the run logs)

1. JobRight `__NEXT_DATA__` comes back whole through `evaluate_script`: about 30 KB per card, 47 cards in run 8, 1.1 MB in run 6.
2. Every gated posting is opened and read in the browser.
3. The orchestrator re-reads every field of every form with fresh snapshots (10 to 30 KB each).
4. Every applier runs on the session's default model, and one session's context grows across all jobs.

## Design

### Night flow

`skills/job-run/scripts/night.py` (stdlib Python) drives a chain of short `claude -p` processes. Each one starts with a blank context and reads its state from the workspace.

```
launchd 03:00 -> ~/.job-agent/run.sh -> caffeinate -s -i python3 <plugin>/skills/job-run/scripts/night.py
  1. launch_chrome.py (dedicated profile, port 9333)
  2. claude -p "/job-agent:run scan"    --model sonnet   scan JobRight, gate, write queue.json, exit
  3. loop while now < 09:00, queue has a job, daily cap not reached:
       claude -p "/job-agent:run one"   --model sonnet   take one job: tailor (Opus subagent), fill,
                                                         written answers (Opus writer subagent), audit,
                                                         submit, track, exit
       on a usage-limit exit: parse the reset time; reset < 09:00 -> sleep until it and retry,
                              else stop
  4. claude -p "/job-agent:run wrapup"  --model sonnet   receipts, status sync, outreach, morning summary,
                                                         banner (skipped if the limit is hit; the next run does it)
```

- `night.py` runs each process with `--output-format json` and `--permission-mode auto`, and appends one line per process to `state/night-<date>.jsonl`: mode, job key, exit, duration, `total_cost_usd`, input and output tokens, and whether a usage limit was hit. This is the measurement for the extension decision.
- Usage-limit detection: the result text or stderr matching a limit message ("usage limit", "limit reached", "hit your limit") plus a reset time ("resets 5am", "reset at 5:30 AM"). No time found: retry in 30 minutes. Pure functions, unit tested with sample strings.
- `IN PROGRESS` queue state: `one` marks its entry `IN PROGRESS: <tab url>` before it opens a form. A `one` process that finds an `IN PROGRESS` entry continues that job first, in its tab, from its read-back file. So a job cut off by the usage limit resumes after the reset, and after 09:00 only an `IN PROGRESS` job may still run. When it cannot be finished, the next night's run continues it.
- A parked job is a normal result: the loop just runs `one` again and takes the next job. The loop counts submissions toward `caps.daily_submit_cap`, not attempts.
- Sleep detection: at the end, `night.py` checks `pmset -g log` for sleep events since it started and writes "Mac slept at <time>" to the log and the summary.

### Queue order (cheaper and fewer walls first)

`apply_queue.py next` orders `QUEUED` entries: `IN PROGRESS` first, then jobs on sites with no account wall (Greenhouse, Lever, Ashby, SmartRecruiters) or with a known account, then jobs that need a new account, each group by match score. The simplify backlog ordering goes away.

### Cheaper scan

`job-scan` runs one `evaluate_script` in the feed tab that fetches each new card's `/jobs/info/<id>` in turn (one at a time, 1 to 2 seconds apart, same session as today), parses `__NEXT_DATA__` in the page and returns only `{id, publishTime, originalUrl, match_score, match_label}` per card. The JS mirrors `jobright_meta.py next_data` (same keys: `publishTime`, `originalUrl`, `props.pageProps.dataSource.displayScore` and `rankDesc`). The JS lives in `skills/job-scan/scripts/jobright_cards.js`; the skill reads it and passes its text. `jobright_meta.py` stays for its other commands.

### Posting reader and eligibility screen

`skills/job-gate/scripts/fetch_posting.py URL... --out-dir <workspace>/state/jd --standing <standing-answers.yaml> --prefs <preferences.yaml>`

- Public endpoints only: Greenhouse Job Board API (`boards-api.greenhouse.io/v1/boards/<b>/jobs/<id>?questions=true`), Lever Postings API (`api.lever.co/v0/postings/<co>/<id>`), Ashby Posting API (`api.ashbyhq.com/posting-api/job-board/<org>?includeCompensation=true`), SmartRecruiters Posting API (`api.smartrecruiters.com/v1/companies/<co>/postings/<id>`), and any page carrying schema.org `JobPosting` JSON-LD (this covers many Workday and company sites). Anything else, or a failed fetch, reports `need_browser: true` and the gate reads it in the browser as today.
- Excluded on purpose: Ashby's `non-user-graphql` and Workday's `/wday/cxs/` endpoints (undocumented, repo rule).
- Writes the description as plain text to `state/jd/<job_key>.txt` and prints small JSON per posting: `req_id, title, company, location, work_mode, pay_text, employer_published, term_text, genai_restricted, genai_quote, questions (Greenhouse), screen, screen_why`.
- `screen`: `skip` when the posting plainly rules the user out from `standing-answers.yaml` and `preferences.yaml`: a stated start date or work months before `term_window.start`, a required length longer than the window, graduate-only (MS or PhD required) for a bachelor's student, an active clearance required now, school-year or part-time only. `check` for wording a person should judge. `ok` otherwise. Citizenship and sponsorship never skip this user (US citizen, no sponsorship). Patterns follow AutoInternship's `screen()`; credit it in the file header.
- `gate.py` treats `screen: skip` as a cut with the quoted reason.

### Cheaper fill and check

- `one` runs on Sonnet. Tailoring runs in one Opus subagent (`Agent` with `model: opus`) that only writes files. Written answers use `written_answers: writer` with one Opus writer subagent per form. The `one` session fills with its own browser connection (one process per job, so no sharing).
- `skills/apply-fill/scripts/form_audit.js`: one `evaluate_script` returning compact JSON: URL, every visible field's label, type, value (text truncated to 80 chars), required and empty flags, error texts on the page, file inputs and their shown file names, checked state of checkboxes and radios, and the final button's label. It replaces the orchestrator's field-by-field re-read in `job-run` step 4 and the extra snapshots in `apply-fill` rule 14. One `take_snapshot` per page remains for finding fields.
- The check before auto-submit becomes: `form_audit.js` shows no required empty field and no error, the resume name and size match (`upload_guard.py verify`), `resume_gate.py --verify` passes, written answers on the page match the writer's returned text, no GenAI flag, tracker has no Submitted row for this req. All of these are deterministic, so the same Sonnet session can run them.

### Accounts at night

- Preferences: `credential_mode: true`, `allow_sign_in`, `allow_create`, `allow_password_reset: true`, `email: deandrechan13@gmail.com`, email codes from Gmail. `pip install keyring`.
- `portal-auth`: before the default flow, mark a host as known when the tracker or `state/portals.json` has it. A known host with no keychain entry (the user made it by hand) tries saved login, then password reset, which stores a fresh keychain password.
- Passwords never enter chat, logs or files: `portal_creds.py new` and `copy` only, as today.
- Check once whether `keyring` entries appear in the macOS Passwords app. If not, report it; they stay in Keychain Access under `job-agent:<host>`.

### Simplify removal

Delete `skills/job-scan/scripts/simplify_source.py` and `tests/test_simplify_source.py`. Remove Simplify and backlog text and code from `skills/job-scan/SKILL.md`, `skills/job-run/SKILL.md`, `skills/job-gate/scripts/gate.py`, `skills/job-gate/scripts/apply_queue.py`, `tests/test_gate.py`, `commands/run.md`, `skills/job-setup/SKILL.md`, `skills/job-setup/assets/preferences.example.yaml`, `README.md`, `AGENTS.md`. Workspace (done by the orchestrator): drop `sources.simplify` from `preferences.yaml`, delete `state/simplify-seen.json` and `state/simplify-run2.json`.

### Things only the user can do

1. Run once: `sudo pmset repeat wakeorpoweron MTWRFSU 02:55:00`.
2. Add the `autoMode` rule (text supplied at the end) to `~/.claude/settings.json`, so the headless run's auto mode allows account creation, password paste and consent boxes on job sites. Claude cannot loosen its own permissions.
3. Watch one supervised dry run and review the filled forms (visual check is the user's).

## Tasks

Each task leaves `python3 -m unittest discover -s tests` passing. Prose follows AGENTS.md: plain words, no em dashes.

| # | Task | Files | Test | Wave |
|---|---|---|---|---|
| T1 | Remove Simplify and backlog | listed under Simplify removal (repo part) | full suite; `grep -ri simplify` finds only the Simplify *extension* lines in job-gate prior check and apply-fill | 1 |
| T2 | Posting reader and screen (script only) | new `skills/job-gate/scripts/fetch_posting.py`, `tests/test_fetch_posting.py`, `tests/fixtures/postings/*.json` | parsers and screen against saved fixtures, no network | 1 |
| T3 | Accounts | `skills/portal-auth/SKILL.md`, `skills/portal-auth/scripts/portal_creds.py` (known-host lookup from tracker) , `tests/test_portal_creds.py` | known-host test | 1 |
| T4 | Night runner | new `skills/job-run/scripts/night.py`, `tests/test_night.py`; `skills/job-run/scripts/run_state.py` (skip lock check when `browser.mode: dedicated`), `tests/test_run_state.py`; `skills/job-gate/scripts/apply_queue.py` (`IN PROGRESS`, new order), `tests/test_apply_queue.py`; `commands/run.md` (`scan`, `one`, `wrapup`); `skills/job-run/SKILL.md` (the three modes, Sonnet/Opus split, night rules) | limit parsing, stop-time and retry decisions with a fake clock, queue order, preflight | 2 (after T1) |
| T5 | Cheaper scan | new `skills/job-scan/scripts/jobright_cards.js`, `skills/job-scan/SKILL.md`, `tests/test_jobright_meta.py` (JS and Python read the same keys: a test runs the JS under `node` on the existing fixture) | node test | 2 (after T1) |
| T6 | Gate wiring | `skills/job-gate/SKILL.md` (use `fetch_posting.py` first, browser fallback), `skills/job-gate/scripts/gate.py` (`screen: skip` cut), `tests/test_gate.py` | gate cut test | 2 (after T1, T2) |
| T7 | Cheaper fill and check | new `skills/apply-fill/scripts/form_audit.js`; `skills/apply-fill/SKILL.md`; `skills/job-run/SKILL.md` step 4 read-back; `skills/job-setup/assets/job-applier.md` | e2e: run the audit JS against `tests/e2e/mock_ats.py` pages under node, or in the rig | 3 (after T4) |
| T8 | Docs | `README.md` fork section, `docs/how-it-works.md` scheduling, `docs/faq.md`, `docs/troubleshooting.md` (sleep, EPERM, usage limit) | read-through; facts match the skills | 4 |
| T9 | Ship | branch `night-runner` from `deandre-additions`, PR into `main` (it also carries the 6 unmerged commits on `deandre-additions`), merge once tests and `claude plugin validate .` pass | CI | 4 |
| T10 | Machine and workspace (orchestrator, not a subagent) | `~/.job-agent/run.sh`, `~/Library/LaunchAgents/com.job-agent.nightly.plist`, `~/.job-agent/profile/preferences.yaml`, Simplify state files, `pip install keyring`, plugin refresh (`claude plugin marketplace update job-agent`, then reinstall) | `launchctl kickstart` of the agent with a stop time 2 hours out, in dry-run mode | 5 |
| T11 | Supervised dry run | none | the user watches: scan, 2 to 3 jobs, one parked on purpose, a forced limit (fake reset string), summary; review `state/night-<date>.jsonl` costs against run 8 | 5 |

Waves run in order; tasks inside a wave run in parallel (no shared files). Subagents work on the `night-runner` branch in the main checkout.

## Measuring

After a week of nights, compare cost per submitted application (`state/night-*.jsonl`) with run 8. If filling is still most of the cost, try the AutoInternship extension for standard fields on Greenhouse first.

## Risks

- `claude -p` may not load the claude.ai Gmail connector headless. The prior-application check fails closed, so nothing would pass. T11 checks this first; fallback is `prior_check.sources: [tracker]` for night runs, with Gmail checked in the morning wrap-up.
- Auto mode may still refuse account creation or password paste. Those jobs park and the run moves on.
- A locked screen does not stop the dedicated Chrome, but macOS may throttle a background Chrome. T11 runs with the screen locked.
- Usage-limit message wording can change. Unknown wording falls back to a 30-minute retry until 09:00.
