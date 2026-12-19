"""job-scan JobRight helpers: ObjectId first-seen, __NEXT_DATA__, the 24h checkpoint window."""

import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "job-scan" / "scripts"))

import jobright_meta as jm  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 6, 18, 0, tzinfo=UTC)


class FirstSeen(unittest.TestCase):
    def test_objectid_time(self):
        t = dt.datetime(2026, 8, 5, 12, 0, tzinfo=UTC)
        self.assertEqual(jm.first_seen(f"{int(t.timestamp()):08x}abcdef0123456789"), t)
        self.assertIsNone(jm.first_seen("8072713"))
        self.assertIsNone(jm.first_seen(""))


class NextData(unittest.TestCase):
    def test_reads_publish_time_and_original_url(self):
        blob = {"props": {"pageProps": {"job": {"publishTime": "2026-11-06 14:05:00",
                                                "originalUrl": "https://boards.example.com/acme/jobs/123?gh_src=x&a=b"}}}}
        html = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(blob)}</script></html>'
        got = jm.next_data(html)
        self.assertEqual(got["publish_time"], "2026-11-06 14:05:00")
        self.assertEqual(got["original_url"], "https://boards.example.com/acme/jobs/123?gh_src=x&a=b")

    def test_regex_fallback_and_missing(self):
        html = '<script id="__NEXT_DATA__">{"publishTime":"2026-11-06 01:00:00","originalUrl":"https:\\/\\/x.example\\/j?a=1\\u0026b=2"'
        html += "</script>"
        got = jm.next_data(html)
        self.assertEqual(got["original_url"], "https://x.example/j?a=1&b=2")
        self.assertEqual(jm.next_data("<html></html>"),
                         {"publish_time": "", "original_url": "", "match_score": None, "match_label": ""})

    def test_match_score(self):
        data = {"props": {"pageProps": {"dataSource": {"displayScore": 95.5758, "rankDesc": "Strong Match",
                                                       "jobResult": {"publishTime": "2026-11-20 02:47:00"}}}}}
        got = jm.next_data('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + "</script>")
        self.assertEqual((got["match_score"], got["match_label"]), (95.6, "Strong Match"))

    def test_bare_json_block(self):
        # What evaluate_script returns when it reads the script tag's text: the JSON, no <script> wrapper.
        data = {"props": {"pageProps": {"dataSource": {"displayScore": 77.76, "rankDesc": "Good Match",
                                                       "jobResult": {"publishTime": "2026-11-20 17:47:43",
                                                                     "originalUrl": "https://x.example/jobs/1"}}}}}
        got = jm.next_data("\n" + json.dumps(data))
        self.assertEqual((got["publish_time"], got["original_url"], got["match_score"]),
                         ("2026-11-20 17:47:43", "https://x.example/jobs/1", 77.8))


def _tag(data):
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + "</script>"


# The same pages the NextData tests read, plus rounding ties and the regex fallback's score.
NEXT_DATA_CASES = [
    _tag({"props": {"pageProps": {"job": {"publishTime": "2026-11-06 14:05:00",
                                          "originalUrl": "https://boards.example.com/acme/jobs/123?gh_src=x&a=b"}}}}),
    '<script id="__NEXT_DATA__">{"publishTime":"2026-11-06 01:00:00","originalUrl":"https:\\/\\/x.example\\/j?a=1\\u0026b=2"'
    "</script>",
    "<html></html>",
    _tag({"props": {"pageProps": {"dataSource": {"displayScore": 95.5758, "rankDesc": "Strong Match",
                                                 "jobResult": {"publishTime": "2026-11-20 02:47:00"}}}}}),
    "\n" + json.dumps({"props": {"pageProps": {"dataSource": {"displayScore": 77.76, "rankDesc": "Good Match",
                                                             "jobResult": {"publishTime": "2026-11-20 17:47:43",
                                                                           "originalUrl": "https://x.example/jobs/1"}}}}}),
    _tag({"props": {"pageProps": {"dataSource": {"displayScore": 77.25, "rankDesc": "Good Match"}}}}),
    _tag({"props": {"pageProps": {"dataSource": {"displayScore": 0.15}}}}),
    '{"props":{"pageProps":{"dataSource":{"displayScore":88.06,"originalUrl":"https://y.example/a"',
]


@unittest.skipUnless(shutil.which("node"), "node is not on PATH")
class CardsScriptMatchesPython(unittest.TestCase):
    """skills/job-scan/scripts/jobright_cards.js parses __NEXT_DATA__ the same way as next_data()."""

    def test_same_fields_as_next_data(self):
        js = (Path(jm.__file__).parent / "jobright_cards.js").read_text(encoding="utf-8")
        parse = js.split("// parse:start", 1)[1].split("// parse:end", 1)[0]
        prog = (parse + "\nconst cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
                "process.stdout.write(JSON.stringify(cases.map(parseNextData)));\n"
                # The whole file must still be one function expression for evaluate_script.
                "new Function('return (' + " + json.dumps(js) + " + ')');\n")
        got = subprocess.run(["node", "-e", prog], input=json.dumps(NEXT_DATA_CASES), capture_output=True,
                             text=True, check=True).stdout
        self.assertEqual(json.loads(got), [jm.next_data(h) for h in NEXT_DATA_CASES])

    def test_bare_json_block(self):
        # What evaluate_script returns when it reads the script tag's text: the JSON, no <script> wrapper.
        data = {"props": {"pageProps": {"dataSource": {"displayScore": 77.76, "rankDesc": "Good Match",
                                                       "jobResult": {"publishTime": "2026-11-20 17:47:43",
                                                                     "originalUrl": "https://x.example/jobs/1"}}}}}
        got = jm.next_data("\n" + json.dumps(data))
        self.assertEqual((got["publish_time"], got["original_url"]),
                         ("2026-11-20 17:47:43", "https://x.example/jobs/1"))


class Window(unittest.TestCase):
    def test_fresh_checkpoint_stops_at_its_id(self):
        cp = {"job_key": "abc", "publish_time": "2026-11-06 12:00:00"}
        w = jm.window(cp, NOW)
        self.assertEqual((w["stop_at"], w["full_window"]), ("abc", False))
        new, reached = jm.cut_at_checkpoint(["n1", "n2", "n1", "abc", "old"], w["stop_at"])
        self.assertEqual((new, reached), (["n1", "n2"], True))

    def test_old_or_missing_checkpoint_scans_full_24h(self):
        w = jm.window({"job_key": "abc", "publish_time": "2026-11-04 12:00:00"}, NOW)
        self.assertTrue(w["full_window"])
        self.assertIsNone(w["stop_at"])
        self.assertIn("older than 24h", w["reason"])
        self.assertTrue(jm.window(None, NOW)["full_window"])
        self.assertEqual(jm.window(None, NOW)["since"], "2026-11-05T18:00:00+00:00")

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state" / "jobright-checkpoint.json"
            jm.save_checkpoint(path, "top", "2026-11-06 17:00:00", "SWE Intern", "Acme", now=NOW)
            cp = jm.load_checkpoint(path)
            self.assertEqual(cp["job_key"], "top")
            self.assertFalse(jm.window(cp, NOW)["full_window"])
            path.write_text("not json")
            self.assertIsNone(jm.load_checkpoint(path))


if __name__ == "__main__":
    unittest.main()
