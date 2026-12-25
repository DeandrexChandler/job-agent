<h1 align="center">
  <img src="assets/icon.png" alt="" width="96" height="96" align="center">
  job-agent
</h1>

<p align="center"><b>Apply while you sleep.</b></p>

<p align="center">A Claude Code plugin that finds new jobs, tailors your resume for each one and fills the application in your own Chrome.</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-E8590C"></a>
  <a href="https://github.com/azizu06/job-agent/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/azizu06/job-agent/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Built for Claude Code on macOS" src="https://img.shields.io/badge/built%20for-Claude%20Code%20on%20macOS-0F1115">
</p>

<p align="center">
  <a href="assets/demo.mp4"><img src="assets/demo.gif" alt="job-agent fills a job application in Chrome: it reads the form, types each field, uploads the tailored resume, answers the dropdowns and written questions, and reaches the Submit button." width="760"></a>
  <br>
  <sub>A live run on a real posting. <a href="assets/demo.mp4">Watch the full video</a>.</sub>
</p>

<p align="center">
  <a href="#setup">Setup</a> ·
  <a href="#usage">Usage</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="docs/faq.md">FAQ</a> ·
  <a href="docs/how-it-works.md">Docs</a>
</p>

job-agent reads new postings from your JobRight feed, builds a one-page resume for each role from your master resume, drafts the written answers from your own facts, and fills the form on Greenhouse, Ashby, Lever, Workday and other employer portals. It works in the Chrome you already use, with the logins you already have. It never invents a fact.

## This fork

Deandre's fork of [azizu06/job-agent](https://github.com/azizu06/job-agent) adds these:

- **Night runner** (macOS). A launchd job starts at 3:00 and runs `skills/job-run/scripts/night.py`: one scan, then one job per fresh `claude -p` process, so no session's context grows across jobs. A job that hits a sign-in wall, an account step or a CAPTCHA parks and the next one starts. When the usage limit hits, it waits for the reset and goes on. No new job starts after 09:00; one already started may finish. Each process's cost goes to `~/.job-agent/state/night-<date>.jsonl`. See [Scheduling](docs/how-it-works.md#scheduling).
- **Cheaper reads.** The gate reads postings from public job APIs (Greenhouse, Lever, Ashby, SmartRecruiters, JobPosting page data) before it opens a browser, and screens out postings that plainly rule you out. The scan reads only the few fields it needs from each JobRight card. One form audit call replaces field-by-field snapshot read-backs. Filling runs on Sonnet; tailoring and written answers stay on Opus. The posting reader and screen are adapted from [pqthangv/AutoInternshipClaude](https://github.com/pqthangv/AutoInternshipClaude) (MIT).
- **Resume modes.** `resume_mode: rewrite` (default) rewords your bullets toward each posting; `select_only` only picks and orders bullets you wrote and fails any reworded one. `skills_mode: stretch` (default) lets Skills rows list posting skills your master lacks and logs each to `~/.job-agent/interview-prep/skills-to-learn.md`; bullets never claim tools you have not used. Each job's before and after is in `~/.job-agent/reviews/`.
- **AutoInternship fill button** (optional). With the [AutoInternship](https://github.com/pqthangv/AutoInternshipClaude) extension (by pqthangv, MIT) loaded in the job-agent Chrome, the agent presses its Fill button on each form step and fills only what is left, which takes fewer steps. The extension is pinned to one commit, holds no resume, and its answers go through the same audit. [Install it](docs/how-it-works.md#autointernship-extension-optional).
- **Recruiter outreach drafts** (`outreach`). After each run it finds the university recruiter and an alum or engineer at each company by web search and writes LinkedIn notes and follow-up DMs to `~/.job-agent/outreach/<date>.md`. You send them yourself; it never opens LinkedIn.

Install this fork from its local folder instead of the upstream marketplace:

```bash
claude plugin marketplace add ~/Documents/code/projects/job-agent && claude plugin install job-agent@job-agent
```

## Setup

You need a Mac, [Claude Code](https://claude.com/claude-code), Google Chrome 144 or later, Node.js 20.19 or later and Python 3.9 or later. New to any of these? [Getting started](docs/getting-started.md) installs each one.

1. **Install the plugin** from your Mac's Terminal. This also gives Claude the browser connection it needs.

   ```bash
   claude plugin marketplace add azizu06/job-agent && claude plugin install job-agent@job-agent
   ```

2. **Turn on Chrome remote debugging.** Open `chrome://inspect/#remote-debugging` and switch it on. You do this once.

3. **Run setup** in Claude Code:

   ```text
   /job-agent:setup
   ```

   It takes about 10 minutes. It asks about the roles you want, your standard answers, your resume (any format), your tracker and your free [JobRight](https://jobright.ai) account. It writes nothing until you say yes.

> **Auto-submit when you trust it.** Set `auto_submit: true` and job-agent presses the final button itself, within your daily and per-company caps. It is off by default, so your first runs fill each form and leave the click to you while you check the fills. CAPTCHAs, passwords and account creation stay with you: the agent parks that tab, filled and open, and notifies you.

Optional: install `tectonic` and PyMuPDF (`pip install pymupdf`) so the agent can build the resume PDF and check its layout. Without them you get the resume source file to export yourself.

## Usage

Start with a dry run. It scans, tailors and fills, and never presses Submit:

```text
/job-agent:run dry-run
```

When Chrome asks "Allow remote debugging?", click Allow. Read a few filled forms. When they look right, run it for real, or repeat it every 4 hours while the session is open:

```text
/job-agent:run
/loop 4h /job-agent:run
```

### Run it while you're away

Setup asks about each of these, and you can change any of them later by asking your agent.

- **Auto-allow.** Chrome shows "Allow remote debugging?" every time an agent connects, and each job opens its own connection, so a run that fills three forms asks three times. The prompt is Chrome's own safety check and has no off switch. The optional auto-allow helper presses Allow for you, only in the 15 seconds before each of the agent's own connections, and macOS asks you once to give it Accessibility. Say yes in setup, or tell your agent "turn on auto-allow". If you would rather never see the prompt, use the [separate Chrome profile](docs/how-it-works.md#a-separate-profile-alternative), where you sign in to JobRight, Gmail and your portals once.
- **Auto-submit.** Set `auto_submit: true` once you trust the fills, and the agent presses Submit itself within your caps.
- **A schedule.** `/loop` repeats while the Claude Code session is open. A [local scheduled task](docs/how-it-works.md#scheduling) runs it with no session open. Keep the Mac plugged in and awake (`caffeinate -dimsu`).

Each run ends with a summary: what it submitted or filled, written answers worth a second look, and parked tabs to clear in one sitting. Every application gets a row in your tracker: a local CSV by default, or [Notion or Google Sheets](docs/how-it-works.md#trackers). Add the Gmail connector and rows move to Assessment, Interview, Offer or Rejected as replies arrive.

## How it works

```mermaid
flowchart LR
    A([Setup wizard<br>once]) --> B[Scan<br>JobRight feed]
    B --> C{Filter<br>your rules}
    C -- cut --> X[Cut report]
    C -- keep --> D[Tailor<br>resume per job]
    D --> E[Fill<br>one agent per job]
    E --> F{Auto-submit<br>on?}
    F -- no --> G[Stops at Submit<br>for review]
    F -- yes --> H[Submits within<br>your caps]
    E -. CAPTCHA or sign-in .-> P[Parked tab<br>you finish it]
    G --> T[(Tracker<br>CSV, Notion, Sheets)]
    H --> T
    T --> S[Email sync<br>receipts and replies]
    S -. every few hours .-> B

    classDef accent fill:#E8590C,stroke:#E8590C,color:#fff
    classDef ink fill:#0F1115,stroke:#0F1115,color:#fff
    class E,D accent
    class G,P ink
```

- **Scan** reads your JobRight feed, newest first, down to the last job it saw.
- **Filter** cuts jobs by title, term, pay floor, location and age, and skips roles you already applied to.
- **Tailor** builds each resume only from your master resume and asks you about keywords you lack. A checker fails any copy with a number that is not in the master.
- **Fill** runs one agent per job, each in its own tab, with real clicks and typing. It re-reads every field before it calls a form ready.
- **Answers** come from your resume and standing answers only, pass through a humanizing layer, and can match your own voice. See [Answers in your voice](docs/your-voice.md).
- **Track** records every job and finds the receipt emails.

Your profile, resumes, tracker and logs stay in `~/.job-agent/` on your computer. Full detail: [docs/how-it-works.md](docs/how-it-works.md).

## Limits

- Built for Claude Code on macOS. Your computer has to stay on, awake and signed in during runs, because the agent drives your local Chrome.
- Needs Chrome itself on the stable channel. Edge, Brave and Arc do not have the setting it uses.
- Chrome asks "Allow remote debugging?" for each new agent connection. The optional [auto-allow helper](#run-it-while-youre-away) clicks it for you on a Mac.
- It never solves a CAPTCHA, never enters an SSN or payment details, never touches a tab it did not open, and never automates LinkedIn or other social sites.
- Postings that ask applicants not to use AI tools are flagged and never auto-submitted. Set `genai_restriction: skip` to skip them.
- Automating a website may break its terms, and you are responsible for how you use it. See the [safety rules](docs/how-it-works.md#safety-rules).

Stuck? [Troubleshooting](docs/troubleshooting.md) · [FAQ](docs/faq.md)

## Roadmap

Codex, Cursor and other agents with parallel appliers, then Windows and Linux. Want one sooner? Open an issue and say which.

---

<p align="center">
  <b>If job-agent saves you an evening of copy-pasting, star the repo.</b><br>
  It helps other job seekers find it. Issues and pull requests are welcome.
  <br><br>
  <sub>MIT licensed. Made by <a href="https://github.com/azizu06">@azizu06</a>. Development: <a href="tests/e2e/README.md">tests/e2e/README.md</a>.</sub>
</p>
