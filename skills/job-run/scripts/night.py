#!/usr/bin/env python3
"""Night runner: drive job-run as a chain of short `claude -p` processes. Standard library only.

  night.py --workspace ~/.job-agent [--stop 09:00] [--claude /opt/homebrew/bin/claude]
           [--dry-run] [--max-jobs N] [--model claude-sonnet-5-6] [--effort medium]

Flow:
  1. Start the dedicated Chrome (launch_chrome.py, browser.port) when browser.mode is dedicated.
     Then, when <workspace>/autointernship exists, ext_profile.py --push loads the
     profile into the AutoInternship extension (60 s limit; a failure is only logged).
  2. `/job-agent:run scan`: scan, gate, write state/queue.json.
  3. `/job-agent:run one` again and again while all hold:
       - now is before --stop, or the queue has an IN PROGRESS entry (one run after
         the stop time, to finish a job already started);
       - the queue has a QUEUED or IN PROGRESS entry;
       - submissions today (RESULT: submitted lines in today's log) are under
         caps.daily_submit_cap;
       - --max-jobs is not reached.
     A `one` that prints `RESULT: none` ends the loop.
  4. `/job-agent:run wrapup`: receipts, status sync, outreach, morning summary.

Every process runs on Sonnet 5.6 at medium effort (--model, --effort) with cwd =
workspace, `--output-format json` and `--permission-mode auto`; the tailoring and
writer subagents inside `one` pick Opus.

Usage limit: when a process stops on the limit, its reset time is read from the
output. Reset before the stop time: sleep until reset + 2 minutes and rerun the
same mode (a `one` cut off mid-job resumes its IN PROGRESS entry). Reset at or
after the stop time, a limit during wrapup, or any limit after the stop time:
stop (wrapup is skipped; the next night does it). A limit message with no time
we can read: sleep 30 minutes and retry, while that is before the stop time.

Log: one JSON line per process in state/night-<YYYY-MM-DD>.jsonl, and a short
line per process on stdout (launchd sends it to state/nightly.log). Before
wrapup, `pmset -g log` is checked for sleeps since the start (best effort).

macOS blocks launchd from running anything under ~/Documents, so the nightly
script lives in the workspace and calls the installed plugin. Intended
~/.job-agent/run.sh:

  #!/bin/bash
  export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
  PLUGIN="$(ls -d ~/.claude/plugins/cache/job-agent/job-agent/*/ | tail -1)"
  exec caffeinate -s -i python3 "$PLUGIN/skills/job-run/scripts/night.py" --workspace ~/.job-agent

and ~/Library/LaunchAgents/com.job-agent.nightly.plist (load with
`launchctl bootstrap gui/$(id -u) <plist>`):

  <plist version="1.0"><dict>
    <key>Label</key><string>com.job-agent.nightly</string>
    <key>ProgramArguments</key><array><string>/bin/bash</string><string>/Users/YOU/.job-agent/run.sh</string></array>
    <key>StartCalendarInterval</key><dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>0</integer></dict>
    <key>StandardOutPath</key><string>/Users/YOU/.job-agent/state/nightly.log</string>
    <key>StandardErrorPath</key><string>/Users/YOU/.job-agent/state/nightly.log</string>
  </dict></plist>
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parent.parent
LAUNCH_CHROME = SKILLS / "job-setup" / "scripts" / "launch_chrome.py"
EXT_PROFILE = SKILLS / "apply-fill" / "scripts" / "ext_profile.py"
EXT_TIMEOUT_S = 60
PROC_TIMEOUT_S = 2 * 3600  # a hung process must not eat the whole night
RESET_PAD = dt.timedelta(minutes=2)
UNKNOWN_RETRY = dt.timedelta(minutes=30)
MAX_FAILS = 2  # `one` runs in a row with no RESULT line and no limit: something is broken, stop

LIMIT_RE = re.compile(r"usage limit|limit reached|hit your (?:[\w-]+ )?limit|limit will reset|\bresets? at \d", re.I)
EPOCH_RE = re.compile(r"limit reached\|(\d{9,})", re.I)
CLOCK_RE = re.compile(r"\bresets?(?: at)?\s+(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?(?:\s*\(([A-Za-z_]+(?:/[A-Za-z_+-]+)+)\))?", re.I)
RESULT_RE = re.compile(r"^\s*RESULT:\s*(\w+).*$", re.M)
SLEEP_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4})\s+Sleep\s", re.M)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prefs_yaml = _load("prefs_yaml", SKILLS / "job-gate" / "scripts" / "prefs_yaml.py")
run_state = _load("run_state", HERE / "run_state.py")


def local_now() -> dt.datetime:
    return dt.datetime.now().astimezone().replace(microsecond=0)


def next_clock(now: dt.datetime, hour: int, minute: int, tz=None) -> dt.datetime:
    """The next time the wall clock (in tz, default now's zone) shows hour:minute, in now's zone."""
    base = now.astimezone(tz) if tz else now
    t = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if t <= base:
        t += dt.timedelta(days=1)
    return t.astimezone(now.tzinfo)


def parse_limit(text: str, now: dt.datetime):
    """None: no usage-limit message. "unknown": a limit with no readable time. Else the reset as a datetime."""
    if not text or not LIMIT_RE.search(text):
        return None
    m = EPOCH_RE.search(text)
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)), now.tzinfo)
    m = CLOCK_RE.search(text)
    if not m:
        return "unknown"
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    ampm = (m.group(3) or "").lower()[:1]
    if ampm:
        if not 1 <= hour <= 12:
            return "unknown"
        hour = hour % 12 + (12 if ampm == "p" else 0)
    if hour > 23 or minute > 59:
        return "unknown"
    tz = None
    if m.group(4):
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(m.group(4))
        except Exception:  # unknown zone name or no tz database: use local time
            tz = None
    return next_clock(now, hour, minute, tz)


def result_line(text: str) -> tuple[str, str]:
    """(kind, full line) of the last `RESULT: <kind> ...` line, or ("", "")."""
    found = list(RESULT_RE.finditer(text or ""))
    if not found:
        return "", ""
    return found[-1].group(1).lower(), found[-1].group(0).strip()


def queue_flags(queue: dict) -> tuple[bool, bool]:
    """(has IN PROGRESS, has QUEUED)."""
    states = [e.get("state") or "" for e in queue.get("entries", [])]
    return any(s.startswith("IN PROGRESS") for s in states), any(s == "QUEUED" for s in states)


def should_start(now, stop, queue, submitted, cap, jobs_run, max_jobs, runs_after_stop=0) -> tuple[bool, str]:
    """May another `one` start? After the stop time only one run, and only to finish an IN PROGRESS job."""
    in_progress, queued = queue_flags(queue)
    if max_jobs and jobs_run >= max_jobs:
        return False, f"max jobs ({max_jobs}) reached"
    if cap is not None and submitted >= cap:
        return False, f"daily submit cap ({cap}) reached"
    if now >= stop:
        if in_progress and runs_after_stop == 0:
            return True, "finishing the IN PROGRESS job after the stop time"
        return False, "stop time reached"
    if in_progress or queued:
        return True, "queue has a job"
    return False, "queue empty"


def after_limit(now, stop, reset, mode) -> tuple[str, dt.datetime | None, str]:
    """("wait", until, why) or ("stop", None, why) after a process hit the usage limit."""
    if mode == "wrapup":
        return "stop", None, "usage limit during wrapup"
    if now >= stop:
        return "stop", None, "usage limit after the stop time"
    if reset == "unknown":
        until = now + UNKNOWN_RETRY
        if until >= stop:
            return "stop", None, "usage limit with no reset time, too close to the stop time"
        return "wait", until, "usage limit with no reset time: retry in 30 minutes"
    until = reset + RESET_PAD
    if until >= stop:
        return "stop", None, f"usage limit resets at {reset.isoformat()}, not before the stop time"
    return "wait", until, f"usage limit resets at {reset.isoformat()}"


def sleeps_since(pmset_log: str, start: dt.datetime) -> list[dt.datetime]:
    out = []
    for m in SLEEP_RE.finditer(pmset_log or ""):
        t = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S %z")
        if t >= start:
            out.append(t)
    return out


def subprocess_runner(cmd: list[str], cwd: Path, env: dict, timeout: int = PROC_TIMEOUT_S) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return -1, out, f"timed out after {timeout}s"
    except OSError as exc:
        return -2, "", str(exc)


class Night:
    def __init__(self, workspace: Path, stop_hhmm: str = "09:00", claude: str = "claude", dry_run: bool = False,
                 max_jobs: int = 0, runner=subprocess_runner, clock=local_now, sleep=time.sleep, out=print,
                 model: str = "claude-sonnet-5-6", effort: str = "medium"):
        self.ws = workspace
        self.state = workspace / "state"
        self.claude, self.dry_run, self.max_jobs = claude, dry_run, max_jobs
        self.model, self.effort = model, effort
        self.runner, self.clock, self.sleep, self.out = runner, clock, sleep, out
        self.start = clock()
        h, m = (int(x) for x in stop_hhmm.split(":"))
        self.stop = next_clock(self.start, h, m)
        self.log_path = self.state / f"night-{self.start.date().isoformat()}.jsonl"
        self.env = dict(os.environ, JOB_AGENT_HOME=str(workspace))
        prefs_file = workspace / "profile" / "preferences.yaml"
        self.prefs = prefs_yaml.load(prefs_file) if prefs_file.exists() else {}

    def cap(self):
        cap = (self.prefs.get("caps") or {}).get("daily_submit_cap")
        return int(cap) if isinstance(cap, (int, float)) and not isinstance(cap, bool) else None

    def queue(self) -> dict:
        try:
            return json.loads((self.state / "queue.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"entries": []}

    def submitted_today(self) -> int:
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        n = 0
        for line in lines:
            try:
                n += (json.loads(line).get("result_line") or "").lower().startswith("result: submitted")
            except ValueError:
                pass
        return n

    def log(self, record: dict) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

    def say(self, text: str) -> None:
        self.out(f"{self.clock().strftime('%H:%M')} {text}")

    def run_mode(self, mode: str) -> dict:
        prompt = f"/job-agent:run {mode}" + (" dry-run" if self.dry_run else "")
        cmd = [self.claude, "-p", prompt, "--model", self.model, "--effort", self.effort, "--output-format", "json", "--permission-mode", "auto"]
        t0 = self.clock()
        code, stdout, stderr = self.runner(cmd, self.ws, self.env)
        now = self.clock()
        try:
            data = json.loads(stdout)
            if not isinstance(data, dict):
                data = {}
        except ValueError:
            data = {}
        text = str(data.get("result") or "")
        kind, line = result_line(text)
        reset = None
        if code != 0 or data.get("is_error") or not line:
            reset = parse_limit("\n".join([text, "" if data else stdout, stderr]), now)
        if code == -1:  # timed out: the killed process cannot release its run lock
            run_state.release_lock(self.state / "run.lock")
        usage = data.get("usage") or {}
        rec = {"ts": now.isoformat(), "mode": mode, "exit": code,
               "duration_s": round((now - t0).total_seconds(), 1),
               "cost_usd": data.get("total_cost_usd"),
               "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
               "cache_read_tokens": usage.get("cache_read_input_tokens"),
               "limit_hit": reset is not None,
               "reset_at": reset.isoformat() if isinstance(reset, dt.datetime) else reset,
               "result_line": line}
        if not line:  # keep why a run ended without a RESULT line
            rec["error_text"] = " ".join("\n".join([text, "" if data else stdout, stderr]).split())[-300:]
        self.log(rec)
        cost = f"${rec['cost_usd']:.2f}" if isinstance(rec["cost_usd"], (int, float)) else "cost unknown"
        self.say(f"{mode}: exit {code}, {rec['duration_s']:.0f}s, {cost}, "
                 + (f"usage limit (reset {rec['reset_at']})" if reset is not None else (line or "no RESULT line")))
        return dict(rec, kind=kind, reset=reset)

    def run_with_limit(self, mode: str) -> dict | None:
        """Run a mode, waiting out usage limits that reset before the stop time. None: stop the night."""
        while True:
            rec = self.run_mode(mode)
            if rec["reset"] is None:
                return rec
            action, until, why = after_limit(self.clock(), self.stop, rec["reset"], mode)
            self.say(why)
            if action == "stop":
                return None
            self.sleep(max(0.0, (until - self.clock()).total_seconds()))

    def check_sleep(self) -> None:
        try:
            text = subprocess.run(["pmset", "-g", "log"], capture_output=True, text=True, timeout=60).stdout
            for t in sleeps_since(text, self.start):
                self.say(f"Mac slept at {t.isoformat()}")
                self.log({"ts": self.clock().isoformat(), "mode": "sleep", "slept_at": t.isoformat()})
        except Exception:  # best effort only
            pass

    def check_power(self) -> None:
        # a Mac on battery can sleep mid-run and carry a process past the stop time
        try:
            text = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=60).stdout
        except Exception:  # best effort only
            return
        if "Battery Power" in text:
            self.say("warning: on battery power, the Mac may sleep mid-run")
            self.log({"ts": self.clock().isoformat(), "mode": "power", "warning": "on battery power"})

    def push_ext_profile(self, port) -> None:
        ext_dir = self.ws / "autointernship"
        if not ext_dir.is_dir():
            return
        code, out, err = self.runner([sys.executable, str(EXT_PROFILE), "--push", "--answers",
                                      str(self.ws / "profile" / "standing-answers.yaml"),
                                      "--ext-dir", str(ext_dir), "--port", str(port)],
                                     self.ws, self.env, timeout=EXT_TIMEOUT_S)
        lines = (out.strip() or err.strip()).splitlines()
        line = lines[-1][-300:] if lines else ""
        self.log({"ts": self.clock().isoformat(), "mode": "extension", "exit": code, "result_line": line})
        self.say(line or f"ext profile: exit {code}")

    def main(self) -> int:
        self.say(f"night start, stop at {self.stop.isoformat()}" + (", dry run" if self.dry_run else ""))
        self.check_power()
        browser = self.prefs.get("browser") or {}
        if browser.get("mode") == "dedicated":
            port = browser.get("port") or 9333
            code, out, err = self.runner([sys.executable, str(LAUNCH_CHROME), "--port", str(port)], self.ws, self.env)
            note = (err or out).strip()[-300:]
            self.log({"ts": self.clock().isoformat(), "mode": "chrome", "exit": code, "result_line": note})
            if code != 0:
                self.say(f"dedicated Chrome did not start: {note}")
                return 1
            self.push_ext_profile(port)
        if self.run_with_limit("scan") is None:
            return 0
        jobs = fails = after_stop = 0
        while True:
            ok, why = should_start(self.clock(), self.stop, self.queue(), self.submitted_today(), self.cap(),
                                   jobs, self.max_jobs, after_stop)
            if not ok:
                self.say(f"loop done: {why}")
                break
            if self.clock() >= self.stop:
                after_stop += 1
            rec = self.run_with_limit("one")
            if rec is None:
                return 0
            jobs += 1
            if rec["kind"] == "none":
                self.say("loop done: nothing to do")
                break
            fails = 0 if rec["kind"] else fails + 1
            if fails >= MAX_FAILS:
                self.say(f"loop done: {MAX_FAILS} runs in a row ended with no RESULT line")
                break
        self.check_sleep()
        self.run_with_limit("wrapup")
        self.say("night done")
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=os.environ.get("JOB_AGENT_HOME", "~/.job-agent"))
    ap.add_argument("--stop", default="09:00", help="HH:MM local; no new job starts after it")
    ap.add_argument("--claude", default=shutil.which("claude") or "claude")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-jobs", type=int, default=0, help="0 means no limit")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    args = ap.parse_args(argv)
    night = Night(Path(args.workspace).expanduser(), args.stop, args.claude, args.dry_run, args.max_jobs,
                  out=lambda s: print(s, flush=True), model=args.model, effort=args.effort)
    return night.main()


if __name__ == "__main__":
    sys.exit(main())
