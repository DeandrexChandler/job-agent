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

    def test_replaced_password_is_kept(self):
        kr = FakeKeyring()
        pc.store("a.com", "me@x.com", "first", kr)
        pc.store("a.com", "me@x.com", "second", kr)
        self.assertEqual(pc.lookup("a.com", kr), ("me@x.com", "second"))
        self.assertEqual(kr.get_password("job-agent:a.com", "me@x.com (previous)"), "first")

    def test_record_confirms_and_keeps_created(self):
        pc.store("a.com", "me@x.com", "pw", FakeKeyring())
        self.assertIn("not confirmed", pc.describe("a.com", pc.load_index()["a.com"]))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pc.main(["record", "a.com", "--method", "password", "--email", "me@x.com"]), 0)
        self.assertNotIn("not confirmed", pc.describe("a.com", pc.load_index()["a.com"]))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pc.main(["record", "a.com", "--method", "google", "--email", "m", "--url", "https://b.com/"]), 1)

    def test_pick_copies_without_printing(self):
        kr = FakeKeyring()
        pc.store("a.com", "me@x.com", "s3cret-value", kr)
        shown = []

        def ask(script, *args):
            shown.append(args)
            return args[0]

        out = io.StringIO()
        with mock.patch.object(pc, "copy_to_clipboard") as copy, mock.patch.object(pc.subprocess, "run") as run, \
                contextlib.redirect_stdout(out):
            self.assertEqual(pc.pick(ask, kr), 0)
        copy.assert_called_once_with("s3cret-value", 60)
        self.assertEqual(run.call_args[0][0], ["open", "https://a.com/"])
        self.assertNotIn("s3cret-value", out.getvalue() + repr(shown))

    def test_known_tracker_hit_is_exact_host(self):
        tracker = self.write_tracker("https://Acme.wd5.myworkdayjobs.com/en-US/careers/job/R1", "not a url")
        self.assertEqual(pc.known("acme.wd5.myworkdayjobs.com", tracker, kr=FakeKeyring()),
                         {"known": True, "source": "tracker", "has_password": False})
        self.assertEqual(pc.known("other.wd5.myworkdayjobs.com", tracker, kr=FakeKeyring()), {"known": False})

    def test_known_index_and_keychain(self):
        kr = FakeKeyring()
        pc.store("acme.example.com", "user@example.com", "S3cret-Value-123", kr=kr)
        self.assertEqual(pc.known("acme.example.com", kr=kr),
                         {"known": True, "source": "keychain", "has_password": True, "method": "password", "confirmed": False})
        kr.store.clear()
        self.assertEqual(pc.known("acme.example.com", kr=kr),
                         {"known": True, "source": "index", "has_password": False, "method": "password", "confirmed": False})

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
        self.assertEqual(out, [{"known": True, "source": "index", "has_password": False, "method": "password", "confirmed": False},
                               {"known": True, "source": "tracker", "has_password": False}])
        self.assertNotIn("S3cret", buf.getvalue())

    SECRET = "S3cret-Value-123"

    def run_type(self, url, field="password", domain="acme.example.com", **fake):
        kr = FakeKeyring()
        pc.store("acme.example.com", "user@example.com", self.SECRET, kr=kr)
        pc.new_answers("acme.example.com", kr=kr)
        cdp = FakeCDP(url, **fake)
        out = io.StringIO()
        with mock.patch.dict(sys.modules, {"keyring": kr, "cdp": cdp}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = pc.main(["type", domain, "--field", field, "--selector", "input", "--tab", "example"])
        for secret in kr.store.values():
            self.assertNotIn(secret, out.getvalue())
            self.assertNotIn(secret, "".join(cdp.expressions))
        return code, cdp, out.getvalue()

    def test_type_password_email_and_answer(self):
        for url in ("https://acme.example.com/login", "https://sso.acme.example.com/x"):
            code, cdp, _ = self.run_type(url)
            self.assertEqual((code, cdp.typed), (0, [self.SECRET]))
        code, cdp, _ = self.run_type("https://acme.example.com/", field="email", box="email")
        self.assertEqual((code, cdp.typed), (0, ["user@example.com"]))
        code, cdp, _ = self.run_type("https://acme.example.com/", field="answer:2", box="text")
        self.assertEqual(code, 0)
        self.assertRegex(cdp.typed[0], r"^[a-z]{12}$")

    def test_type_refuses_other_hosts(self):
        for url in ("https://other.example.com/", "https://example.com/", "https://evilacme.example.com/",
                    "https://acme.example.com.evil.test/example", "http://acme.example.com/",
                    "https://acme.example.com@evil.test/example"):
            code, cdp, _ = self.run_type(url)
            self.assertEqual((code, cdp.typed), (1, []), url)

    def test_type_rechecks_host_before_typing(self):
        code, cdp, _ = self.run_type("https://acme.example.com/", moved_to="https://evil.test/")
        self.assertEqual((code, cdp.typed), (1, []))

    def test_type_refuses_bad_box(self):
        for fake in ({"box": "text"}, {"count": 2}, {"count": 0, "cross": ["https://frames.test/a"]}, {"tabs": 2}):
            code, cdp, out = self.run_type("https://acme.example.com/", **fake)
            self.assertEqual((code, cdp.typed), (1, []), fake)
        self.assertIn("cross-origin frame (frames.test)", self.run_type(
            "https://acme.example.com/", count=0, cross=["https://frames.test/a"])[2])

    def test_type_hides_browser_errors(self):
        code, _, out = self.run_type("https://acme.example.com/", boom=True)
        self.assertEqual(code, 1)
        self.assertIn("details withheld", out)

    def test_new_answers_keeps_existing(self):
        kr = FakeKeyring()
        self.assertEqual(pc.new_answers("acme.example.com", kr=kr), 3)
        first = dict(kr.store)
        self.assertEqual(pc.new_answers("acme.example.com", kr=kr), 0)
        self.assertEqual(kr.store, first)
        self.assertEqual(pc.new_answers("acme.example.com", replace=True, kr=kr), 3)
        self.assertNotEqual(kr.store, first)


class FakeCDP:
    """Stands in for the cdp module and its Page."""

    def __init__(self, url, box="password", count=1, cross=(), tabs=1, moved_to=None, boom=False):
        self.url, self.box, self.count, self.cross = url, box, count, list(cross)
        self.tabs, self.moved_to, self.boom = tabs, moved_to, boom
        self.typed, self.expressions = [], []

    def pages(self, port):
        return [{"type": "page", "url": self.url, "webSocketDebuggerUrl": "ws://127.0.0.1/x"}] * self.tabs

    def Page(self, ws_url):
        return contextlib.nullcontext(self)

    def send(self, method, params):
        if method == "Input.insertText":
            if self.boom:
                raise RuntimeError("failed to insert " + params["text"])
            self.typed.append(params["text"])

    def evaluate(self, expression):
        self.expressions.append(expression)
        if expression.startswith(pc.FIND_JS):
            allowed = json.loads(expression[expression.rindex(", [") + 2:-1])
            return {"count": self.count, "ok": self.box in allowed, "cross": self.cross}
        if expression == pc.CHECK_JS:
            return {"href": self.moved_to or self.url, "focused": True, "type": self.box}
        return len(self.typed[-1])


if __name__ == "__main__":
    unittest.main()
