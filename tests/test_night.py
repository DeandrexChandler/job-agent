"""night.py: usage-limit parsing, stop-time and retry rules, RESULT lines, the loop with a fake runner and clock."""

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "job-run" / "scripts"))

import night  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=-8))  # a fixed local zone keeps the tests stable
NOW = dt.datetime(2026, 12, 19, 3, 0, tzinfo=TZ)
STOP = dt.datetime(2026, 12, 19, 9, 0, tzinfo=TZ)


def at(h, m=0, day=19):
    return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)


class ParseLimit(unittest.TestCase):
    def test_wordings(self):
        cases = {
            "5-hour limit reached ∙ resets 3am": at(3, 0, 20),  # 3am already passed at 03:00: next day
            "You've hit your limit · resets 5am": at(5),
            "You've hit your 5-hour limit · resets 6:20am (America/Los_Angeles) · out of usage credits": at(6, 20),
            "You've hit your weekly limit · resets 5am": at(5),
            "Your limit will reset at 5:30 AM": at(5, 30),
            "Usage limit hit. Resets at 5:00 AM.": at(5),
            "resets at 5:00 PM": at(17),
            "USAGE LIMIT REACHED, resets 4:15am": at(4, 15),
        }
        for text, want in cases.items():
            self.assertEqual(night.parse_limit(text, NOW), want, text)

    def test_epoch(self):
        epoch = int(at(6, 10).timestamp())
        self.assertEqual(night.parse_limit(f"Claude AI usage limit reached|{epoch}", NOW), at(6, 10))

    def test_iana_zone(self):
        # 5am in New York is 2am at UTC-8, already passed at 03:00, so the next one is tomorrow
        got = night.parse_limit("You've hit your limit · resets 5am (America/New_York)", NOW)
        self.assertEqual(got, at(2, 0, 20))
        got = night.parse_limit("You've hit your limit · resets 5am (America/Los_Angeles)", NOW)
        self.assertEqual(got, at(5))

    def test_unknown_and_none(self):
        self.assertEqual(night.parse_limit("Claude usage limit reached. Try again later.", NOW), "unknown")
        self.assertIsNone(night.parse_limit("Filled Acme SWE Intern. RESULT: filled", NOW))
        self.assertIsNone(night.parse_limit("", NOW))


class Results(unittest.TestCase):
    def test_last_result_line_wins(self):
        text = "notes\nRESULT: scanned 4 passes\nmore\nRESULT: parked captcha on Workday\n"
        self.assertEqual(night.result_line(text), ("parked", "RESULT: parked captcha on Workday"))
        self.assertEqual(night.result_line("RESULT: submitted"), ("submitted", "RESULT: submitted"))
        self.assertEqual(night.result_line("no line here"), ("", ""))


def q(*states):
    return {"entries": [{"company": f"C{i}", "state": s} for i, s in enumerate(states)]}


class Decisions(unittest.TestCase):
    def test_start_rules(self):
        self.assertEqual(night.should_start(at(4), STOP, q("QUEUED"), 0, 10, 0, 0)[0], True)
        self.assertEqual(night.should_start(at(4), STOP, q("FILLED", "NEEDS YOU: captcha"), 0, 10, 0, 0),
                         (False, "queue empty"))
        # no new job after the stop time
        self.assertEqual(night.should_start(at(9), STOP, q("QUEUED"), 0, 10, 0, 0), (False, "stop time reached"))
        # an IN PROGRESS job may finish after it, once
        self.assertTrue(night.should_start(at(9, 5), STOP, q("IN PROGRESS: https://x", "QUEUED"), 0, 10, 3, 0)[0])
        self.assertFalse(night.should_start(at(9, 40), STOP, q("IN PROGRESS: https://x"), 0, 10, 4, 0, 1)[0])
        # daily cap and max jobs
        self.assertIn("cap", night.should_start(at(4), STOP, q("QUEUED"), 10, 10, 0, 0)[1])
        self.assertIn("max jobs", night.should_start(at(4), STOP, q("QUEUED"), 0, 10, 2, 2)[1])
        self.assertTrue(night.should_start(at(4), STOP, q("QUEUED"), 50, None, 0, 0)[0])

    def test_after_limit(self):
        self.assertEqual(night.after_limit(at(4), STOP, at(5), "one")[:2], ("wait", at(5, 2)))
        self.assertEqual(night.after_limit(at(4), STOP, at(9), "one")[0], "stop")
        self.assertEqual(night.after_limit(at(4), STOP, at(8, 59), "scan")[0], "stop")  # +2 min lands past 09:00
        self.assertEqual(night.after_limit(at(4), STOP, at(5), "wrapup")[0], "stop")
        self.assertEqual(night.after_limit(at(4), STOP, "unknown", "one")[:2], ("wait", at(4, 30)))
        self.assertEqual(night.after_limit(at(8, 45), STOP, "unknown", "one")[0], "stop")
        # after the stop time, never wait for a reset
        self.assertEqual(night.after_limit(at(9, 10), STOP, at(9, 20), "one")[0], "stop")

    def test_sleeps_since(self):
        log = ("2026-12-19 02:10:00 -0800 Sleep               \tEntering Sleep state due to 'Idle Sleep'\n"
               "2026-12-19 04:12:07 -0800 Sleep               \tEntering Sleep state due to 'Maintenance Sleep'\n"
               "2026-12-19 04:20:00 -0800 Wake                \tWake from Deep Idle\n")
        self.assertEqual(night.sleeps_since(log, NOW), [dt.datetime(2026, 12, 19, 4, 12, 7, tzinfo=TZ)])


class FakeClock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += dt.timedelta(seconds=seconds)


def out(result, cost=0.5, is_error=False, code=0):
    return code, json.dumps({"result": result, "is_error": is_error, "total_cost_usd": cost,
                             "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 300}}), ""


class Loop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / "profile").mkdir()
        (self.ws / "profile" / "preferences.yaml").write_text(
            "caps:\n  daily_submit_cap: 2\nbrowser:\n  mode: main\n", encoding="utf-8")
        (self.ws / "state").mkdir()
        self.set_queue("QUEUED", "QUEUED", "QUEUED")
        self.clock = FakeClock(NOW)
        self.calls = []
        for name in ("check_sleep", "check_power"):
            patcher = mock.patch.object(night.Night, name, lambda self: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def set_queue(self, *states):
        (self.ws / "state" / "queue.json").write_text(json.dumps(q(*states)), encoding="utf-8")

    def run_night(self, script, **kw):
        """script: a list of (mode, reply, minutes it takes, queue states after or None)."""
        steps = list(script)

        def runner(cmd, cwd, env):
            mode = cmd[2].split()[1]
            self.calls.append(cmd[2])
            self.assertEqual(cwd, self.ws)
            self.assertEqual(cmd[3:7], ["--model", "claude-sonnet-5-6", "--effort", "medium"])
            want, reply, minutes, after = steps.pop(0)
            self.assertEqual(mode, want)
            self.clock.t += dt.timedelta(minutes=minutes)
            if after is not None:
                self.set_queue(*after)
            return reply

        n = night.Night(self.ws, "09:00", "claude", runner=runner, clock=self.clock, sleep=self.clock.sleep,
                        out=lambda s: None, **kw)
        rc = n.main()
        self.assertEqual(steps, [], "script not used up")
        return rc, [json.loads(l) for l in n.log_path.read_text(encoding="utf-8").splitlines()]

    def test_cap_stops_the_loop_and_logs_each_process(self):
        rc, recs = self.run_night([
            ("scan", out("RESULT: scanned 3 passes"), 10, None),
            ("one", out("RESULT: submitted Acme"), 20, ("SUBMITTED", "QUEUED", "QUEUED")),
            ("one", out("RESULT: parked captcha"), 20, ("SUBMITTED", "NEEDS YOU: captcha", "QUEUED")),
            ("one", out("RESULT: submitted Globex"), 20, ("SUBMITTED", "NEEDS YOU: captcha", "SUBMITTED")),
            ("wrapup", out("NOTHING READY"), 5, None),
        ])
        self.assertEqual(rc, 0)
        self.assertEqual([r["mode"] for r in recs], ["scan", "one", "one", "one", "wrapup"])
        first = recs[1]
        self.assertEqual((first["exit"], first["cost_usd"], first["input_tokens"], first["output_tokens"],
                          first["cache_read_tokens"], first["limit_hit"], first["result_line"]),
                         (0, 0.5, 10, 20, 300, False, "RESULT: submitted Acme"))
        self.assertEqual(first["duration_s"], 1200)

    def test_limit_waits_for_the_reset_and_reruns_the_same_mode(self):
        _, recs = self.run_night([
            ("scan", out("RESULT: scanned 1 passes"), 5, None),
            ("one", out("You've hit your limit · resets 5am", is_error=True, code=1), 30, None),
            ("one", out("RESULT: filled Acme"), 20, ("FILLED", "DROPPED: x", "DROPPED: x")),
            ("wrapup", out("READY: Acme"), 5, None),
        ])
        self.assertEqual(recs[1]["limit_hit"], True)
        self.assertEqual(recs[1]["reset_at"], at(5).isoformat())
        self.assertEqual(recs[2]["ts"], at(5, 22).isoformat())  # slept to 05:02, then 20 minutes of work

    def test_limit_past_the_stop_time_ends_the_night_without_wrapup(self):
        _, recs = self.run_night([
            ("scan", out("RESULT: scanned 1 passes"), 5, None),
            ("one", ("", "", "Claude AI usage limit reached|%d" % int(at(10).timestamp())), 1, None),
        ])
        self.assertEqual([r["mode"] for r in recs], ["scan", "one"])

    def test_stop_time_lets_the_in_progress_job_finish_then_stops(self):
        self.clock.t = at(8, 30)
        _, recs = self.run_night([
            ("scan", out("RESULT: scanned 0 passes"), 10, None),
            ("one", out("RESULT: parked sign-in"), 25, ("IN PROGRESS: https://x", "QUEUED")),  # ends 09:05
            ("one", out("RESULT: submitted Acme"), 30, ("SUBMITTED", "QUEUED")),
            ("wrapup", out("NOTHING READY"), 5, None),
        ])
        self.assertEqual([r["mode"] for r in recs], ["scan", "one", "one", "wrapup"])

    def test_max_jobs_and_result_none(self):
        self.run_night([
            ("scan", out("RESULT: scanned 3 passes"), 5, None),
            ("one", out("RESULT: dropped closed"), 5, None),
            ("wrapup", out("NOTHING READY"), 5, None),
        ], max_jobs=1)
        self.calls.clear()
        self.run_night([
            ("scan", out("RESULT: scanned 3 passes"), 5, None),
            ("one", out("RESULT: none"), 5, None),
            ("wrapup", out("NOTHING READY"), 5, None),
        ], dry_run=True)
        self.assertEqual(self.calls[1], "/job-agent:run one dry-run")

    def test_runs_with_no_result_line_stop_the_loop(self):
        self.run_night([
            ("scan", out("RESULT: scanned 3 passes"), 5, None),
            ("one", out("crashed"), 5, None),
            ("one", out("crashed again"), 5, None),
            ("wrapup", out("NOTHING READY"), 5, None),
        ])


class Preflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)
        (self.ws / "profile").mkdir()
        (self.ws / "profile" / "preferences.yaml").write_text("browser:\n  mode: dedicated\n", encoding="utf-8")

    def night(self, runner=None):
        return night.Night(self.ws, runner=runner, clock=FakeClock(NOW), out=lambda s: None)

    def records(self, n):
        return [json.loads(l) for l in n.log_path.read_text(encoding="utf-8").splitlines()]

    def test_extension_push_runs_before_the_scan_and_a_timeout_does_not_stop_the_night(self):
        (self.ws / "autointernship").mkdir()
        calls = []

        def runner(cmd, cwd, env, **kw):
            if cmd[1].endswith("launch_chrome.py"):
                return 0, "up", ""
            if cmd[1].endswith("ext_profile.py"):
                calls.append(("ext", kw["timeout"]))
                return -1, "", "timed out after 60s"
            calls.append((cmd[2].split()[1], None))
            return out("RESULT: scanned 0 passes")

        n = self.night(runner)
        with mock.patch.object(night.Night, "check_sleep", lambda s: None), \
                mock.patch.object(night.Night, "check_power", lambda s: None):
            self.assertEqual(n.main(), 0)
        self.assertEqual(calls[:2], [("ext", 60), ("scan", None)])
        ext = [r for r in self.records(n) if r["mode"] == "extension"]
        self.assertEqual([(r["exit"], r["result_line"]) for r in ext], [(-1, "timed out after 60s")])

    def test_battery_warning(self):
        for text, want in (("Now drawing from 'Battery Power'", ["power"]), ("Now drawing from 'AC Power'", [])):
            n = self.night()
            n.log_path.unlink() if n.log_path.exists() else None
            with mock.patch.object(night.subprocess, "run", return_value=mock.Mock(stdout=text)):
                n.check_power()
            self.assertEqual([r["mode"] for r in self.records(n)] if n.log_path.exists() else [], want)


if __name__ == "__main__":
    unittest.main()
