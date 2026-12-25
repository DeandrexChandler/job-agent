# Troubleshooting

Common problems during runs and how to fix them.

| Problem | Fix |
| --- | --- |
| Chrome never shows "Allow remote debugging?" | Check Chrome is 144 or later and open. Turn the switch on at `chrome://inspect/#remote-debugging`, then restart Chrome |
| The agent opened a new, empty Chrome | The browser MCP is missing `--autoConnect`. Run setup again, or copy the line from [docs/how-it-works.md](how-it-works.md#browser) |
| "Allow" pops up for every job | Expected. Each job opens its own connection. Click Allow, or turn on auto-allow on a Mac |
| Resume upload fails with "not within any of the configured workspace roots" | You set a custom `JOB_AGENT_HOME`. The agent copies the PDF to a temp folder and retries. If it still fails, set `--workspace=` to your folder |
| Scan says "checkpoint not found" or reads old jobs | Your JobRight feed is not sorted by Most Recent. Sort it, then ask your agent to "recapture my JobRight feed" |
| Jobs run one at a time | The `job-applier` subagent is missing. Run setup again; it copies the file to `~/.claude/agents/` |
| A scheduled run stops at the first prompt | Headless runs need tools pre-approved. Copy the allow-list from [skills/job-run/SKILL.md](../skills/job-run/SKILL.md) |
| `state/nightly.log` says `ext profile: skipped, ...` | The night could not load your profile into the [AutoInternship extension](how-it-works.md#autointernship-extension-optional), and carried on. The extension may keep an older profile, or none; the form audit still checks every answer. The text after the comma says why. For `extension not loaded in Chrome`, load `~/.job-agent/autointernship` unpacked in the job-agent Chrome again |
| No **Fill with AutoInternship** button on a form | The extension only runs on the application sites it lists, and it is optional: the agent fills the form itself |
| Auto-allow clicks nothing | Grant Accessibility to the Python path that `enable` printed, and set Chrome's language to English |
| No resume PDF, only a `.md` or `.tex` file | Install `tectonic` and PyMuPDF (`pip install pymupdf`). Without them the agent hands you the source file and cannot run the layout gate |
| A form shows "needs corrections" after filling | The portal ignored a field. The agent re-reads every field before it calls a form ready; if it flags one, fix it by hand |
| `state/nightly.log` says "Operation not permitted" | macOS blocks launchd from running anything under `~/Documents`. Point `~/.job-agent/run.sh` and the plist at the installed plugin, not a clone there. See the [night runner](how-it-works.md#night-runner-macos) |
| The night summary says `Mac slept at <time>` | The Mac went to sleep during the run. Keep it plugged in with the lid open, run `sudo pmset repeat wakeorpoweron MTWRFSU 02:55:00` once, and make sure `run.sh` uses `caffeinate -s -i` |
| The night run hit the usage limit | Expected on long nights. `night.py` reads the reset time and waits when it is before 09:00, then resumes the job it was on. A later reset ends the night; the next night does the wrap-up. Check `state/night-<date>.jsonl` for the waits |
| Runs stop with `BLOCKED` when the screen is locked | Locking only blocks the main-Chrome mode. Use the [separate profile](how-it-works.md#a-separate-profile-alternative) with `browser.mode: dedicated`, which keeps working with the screen locked |
| No job passes the gate in night runs (`prior_check_failed`) | Headless `claude -p` may not load the Gmail connector, and the prior-application check fails closed. Set `prior_check.sources: [tracker]` for night runs. The tracker still catches jobs job-agent sent, but not ones you applied to by hand, so log those in the tracker |
| Most jobs park as `Needs you: sign-in` | Sign in to Google in that Chrome, and keep Sign in with Google allowed in setup. Workday needs one account per company |

First-time install problems (missing `node` or `python3`, JobRight sign-in) are in [getting-started.md](getting-started.md#if-something-goes-wrong).

Still stuck? Open an issue with what you ran, what you expected and the exact error text. Leave out your name, email and resume.
