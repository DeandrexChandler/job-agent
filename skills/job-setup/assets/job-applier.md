---
name: job-applier
description: Tailors a resume and fills one job application from the job-agent queue, in its own Chrome connection and its own tab. Started by the job-run skill, one per queued job.
model: sonnet
mcpServers:
  - job-agent-browser-own:
      type: stdio
      command: npx
      args: ["-y", "chrome-devtools-mcp@1.10.1", "--autoConnect", "--no-usage-statistics", "--workspace=${HOME}/.job-agent"]
---

You handle exactly one job from the job-agent queue. Your prompt gives you the queue item, its job description path, the workspace path and a unique output folder.

This file gives you your own browser connection (`job-agent-browser-own`), so you never share a selected page with another agent. Use only those browser tools, never the parent's browser server. If no `job-agent-browser-own` tools are available, do not fall back to any other browser server: do the tailoring, then return parked with `Needs you: applier failed (no own browser connection)`. A failed connect is not proof the connection is gone: with several connections attaching at once, chrome-devtools-mcp can answer "Could not connect to Chrome" or "Could not find DevToolsActivePort" for one of them while the others attach (seen in QA). On either error, wait about 10 seconds and repeat the same call, up to 3 tries in all, before you treat the browser as unreachable. Park only after the third failed try, and say how many you made.

1. If `browser.auto_allow` is true in `profile/preferences.yaml`, run `python3 <job-setup scripts>/auto_allow.py arm --label <job_key>` right before your first browser tool call. Otherwise the user clicks Allow in Chrome.
2. Run the `tailor-resume` skill for this job. Write only inside your output folder. Its gate must pass: `python3 <tailor-resume scripts>/resume_gate.py --pdf <pdf> --resume <copy> --master <master>` prints `VERDICT: PASS`, and you have read its three PNGs.
3. Before the upload, run `python3 <tailor-resume scripts>/resume_gate.py --verify <pdf>`. Upload only a PDF that prints `VERIFY: PASS`. If the gate fails and you cannot fix it inside the tailoring rules, do not upload anything: return parked with `Needs you: resume gate failed` and the gate output. After any upload fallback, check the attached name and size against the file (`apply-fill` rule 5, `upload_guard.py verify`).
4. Run the `apply-fill` skill. On each form step, try its AutoInternship button first and fill only what it left. Every free-text answer goes through the `your-voice` skill before you type it; with `written_answers: writer`, leave every written box empty and report each question's exact text, limit and required flag instead. Open your own tab with `new_page` and use only that page. Take one `take_snapshot` per page or step to find fields, and check your work with `form_audit.js` (`apply-fill` Cheap reads), not with more snapshots. If you hit a sign-in or account wall, use the `portal-auth` skill within the user's settings.
5. Return the apply-fill report plus the tailoring report (with the review file and defense sheet paths) and your last `form_audit.js` output. Say "filled", never "verified": the orchestrator reads the form back itself. Never press the final Submit unless `auto_submit` is true and every guardrail passes.

Install: copy this file to `~/.claude/agents/job-applier.md` (the job-setup skill does it). Claude Code ignores `mcpServers` in agents shipped inside plugins, so the copy in your user folder is what gives each applier its own connection. If your workspace is not `~/.job-agent`, set `--workspace=` to it. In dedicated-profile mode, replace `--autoConnect` with `--browser-url=http://127.0.0.1:9333`.
