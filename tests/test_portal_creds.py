import contextlib
import io
import json
import os
import string
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "portal-auth" / "scripts"))

import portal_creds as pc  # noqa: E402


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def set_password(self, service, user, pw):
        self.store[(service, user)] = pw

    def get_password(self, service, user):
        return self.store.get((service, user))


class PortalCredsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("JOB_AGENT_HOME")
        os.environ["JOB_AGENT_HOME"] = self.tmp.name

    def tearDown(self):
        if self.old is None:
            os.environ.pop("JOB_AGENT_HOME", None)
        else:
            os.environ["JOB_AGENT_HOME"] = self.old
        self.tmp.cleanup()

    def test_normalize_domain(self):
        self.assertEqual(pc.normalize_domain("https://acme.wd5.myworkdayjobs.com/en-US/careers"), "acme.wd5.myworkdayjobs.com")
        self.assertEqual(pc.normalize_domain("www.Example.com"), "example.com")
        with self.assertRaises(ValueError):
            pc.normalize_domain("")

    def test_generated_password_has_every_class(self):
        for _ in range(50):
            pw = pc.generate_password(16)
            self.assertEqual(len(pw), 16)
            self.assertTrue(any(c in string.ascii_lowercase for c in pw))
            self.assertTrue(any(c in string.ascii_uppercase for c in pw))
            self.assertTrue(any(c in string.digits for c in pw))
            self.assertTrue(any(c in pc.SYMBOLS for c in pw))
        self.assertTrue(pc.generate_password(20, symbols=False).isalnum())
        with self.assertRaises(ValueError):
            pc.generate_password(8)

    def test_store_and_lookup_keep_password_out_of_index(self):
        kr = FakeKeyring()
        pc.store("acme.example.com", "user@example.com", "S3cret-Value-123", kr=kr)
        self.assertEqual(pc.lookup("acme.example.com", kr=kr), ("user@example.com", "S3cret-Value-123"))
        index_text = pc.index_path().read_text()
        self.assertIn("user@example.com", index_text)
        self.assertNotIn("S3cret-Value-123", index_text)
        self.assertIsNone(pc.lookup("other.example.com", kr=kr))


    def write_tracker(self, *links):
        path = Path(self.tmp.name) / "tracker.csv"
        rows = "".join(f"Acme,SWE Intern,R{i},{link},2026-12-01,,Applied,,\n" for i, link in enumerate(links))
        path.write_text("company,role,req_id,link,date,resume_used,status,receipt_id,notes\n" + rows)
        return str(path)

    def test_known_tracker_hit_is_exact_host(self):
        tracker = self.write_tracker("https://Acme.wd5.myworkdayjobs.com/en-US/careers/job/R1", "not a url")
        self.assertEqual(pc.known("acme.wd5.myworkdayjobs.com", tracker, kr=FakeKeyring()),
                         {"known": True, "source": "tracker", "has_password": False})
        self.assertEqual(pc.known("other.wd5.myworkdayjobs.com", tracker, kr=FakeKeyring()), {"known": False})

    def test_known_index_and_keychain(self):
        kr = FakeKeyring()
        pc.store("acme.example.com", "user@example.com", "S3cret-Value-123", kr=kr)
        self.assertEqual(pc.known("acme.example.com", kr=kr),
                         {"known": True, "source": "keychain", "has_password": True})
        kr.store.clear()
        self.assertEqual(pc.known("acme.example.com", kr=kr),
                         {"known": True, "source": "index", "has_password": False})

    def test_known_unknown_host_exits_1(self):
        tracker = self.write_tracker("https://boards.greenhouse.io/acme/jobs/1")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = pc.main(["known", "jobs.lever.co", "--tracker", tracker])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(buf.getvalue()), {"known": False})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pc.main(["known", "missing.example.com", "--tracker", "/nonexistent.csv"]), 1)

    def test_known_without_keyring_installed(self):
        pc.store("acme.example.com", "user@example.com", "S3cret-Value-123", kr=FakeKeyring())
        tracker = self.write_tracker("https://jobs.lever.co/acme/1")
        with mock.patch.dict(sys.modules, {"keyring": None}):  # import keyring raises ImportError
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(pc.main(["known", "acme.example.com"]), 0)
                self.assertEqual(pc.main(["known", "jobs.lever.co", "--tracker", tracker]), 0)
        out = [json.loads(line) for line in buf.getvalue().splitlines()]
        self.assertEqual(out, [{"known": True, "source": "index", "has_password": False},
                               {"known": True, "source": "tracker", "has_password": False}])
        self.assertNotIn("S3cret", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
