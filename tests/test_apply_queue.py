"""apply_queue: IN PROGRESS state and the night order (in progress, no wall or known account, the rest)."""

import json
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "job-gate" / "scripts"))

import apply_queue as aq  # noqa: E402


def entry(company, url, state=aq.QUEUED, **kw):
    return dict({"company": company, "title": "SWE Intern", "req_id": company, "apply_url": url, "state": state}, **kw)


class InProgressState(unittest.TestCase):
    def test_check_state(self):
        self.assertEqual(aq.check_state("IN PROGRESS"), "IN PROGRESS")
        self.assertEqual(aq.check_state("IN PROGRESS: https://x.test/apply"), "IN PROGRESS: https://x.test/apply")
        with self.assertRaises(ValueError):
            aq.check_state("IN PROGRESS: ")


class NextOrder(unittest.TestCase):
    def queue(self):
        return {"entries": [
            entry("Workday", "https://acme.wd5.myworkdayjobs.com/x/job/1", match_score=99),
            entry("Known", "https://careers.known.com/apply/2", match_score=50),
            entry("Lever", "https://jobs.lever.co/lev/3", match_score=70),
            entry("Flagged", "https://icims.example.com/4", account_known=True, match_score=60),
            entry("Started", "https://other.example.com/5", state="IN PROGRESS: https://other.example.com/5/form"),
            entry("Filled", "https://boards.greenhouse.io/f/6", state=aq.FILLED),
            entry("Greenhouse", "https://job-boards.greenhouse.io/gh/7", match_score=70),
        ], "removed": []}

    def test_groups_then_score_then_queue_order(self):
        order = [e["company"] for e in aq.next_batch(self.queue(), 10, ["careers.known.com"])]
        self.assertEqual(order, ["Started", "Lever", "Greenhouse", "Flagged", "Known", "Workday"])

    def test_unknown_host_goes_last_and_limit_applies(self):
        order = [e["company"] for e in aq.next_batch(self.queue(), 3)]
        self.assertEqual(order, ["Started", "Lever", "Greenhouse"])
        self.assertEqual([e["company"] for e in aq.next_batch(self.queue(), 10)[-2:]], ["Workday", "Known"])

    def test_cli_known_host(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "queue.json"
            aq.save(path, self.queue())
            with mock.patch("sys.stdout", new=StringIO()) as out:
                aq.main(["--queue", str(path), "next", "--limit", "1", "--known-host", "careers.known.com"])
            self.assertEqual(json.loads(out.getvalue())[0]["company"], "Started")


if __name__ == "__main__":
    unittest.main()
