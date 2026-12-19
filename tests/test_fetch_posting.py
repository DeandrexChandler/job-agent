"""fetch_posting.py: URL routing, site parsers on saved fixtures, the eligibility screen, GenAI detection. No network."""

import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "skills" / "job-gate" / "scripts"))

import fetch_posting as fp  # noqa: E402

FIX = REPO / "tests" / "fixtures" / "postings"
ST = {"start": dt.date(2027, 5, 12), "end": dt.date(2027, 8, 23), "undergrad": True, "citizen": True, "sponsor": False}


def fixture(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text


def verdict(text, title="Software Engineer Intern", st=ST):
    return fp.screen(title, text, st)[0]


class Route(unittest.TestCase):
    def test_sites_and_ids(self):
        cases = {
            "https://job-boards.greenhouse.io/acme/jobs/4012345": ("greenhouse", {"board": "acme", "id": "4012345"}),
            "https://boards.greenhouse.io/acme/jobs/4012345?gh_src=x": ("greenhouse", {"board": "acme", "id": "4012345"}),
            "https://acme.com/careers/job?gh_jid=4012345": ("greenhouse", {"board": None, "id": "4012345"}),
            "https://jobs.ashbyhq.com/Acme%20AI/AAAAAAAA-bbbb-cccc-dddd-eeeeeeeeeeee/application":
                ("ashby", {"org": "Acme AI", "id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}),
            "https://jobs.lever.co/acme/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0":
                ("lever", {"company": "acme", "id": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "api": "api.lever.co"}),
            "https://jobs.eu.lever.co/acme/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0/apply":
                ("lever", {"company": "acme", "id": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "api": "api.eu.lever.co"}),
            "https://jobs.smartrecruiters.com/Globex/744000012345678-software-developer-intern":
                ("smartrecruiters", {"company": "Globex", "id": "744000012345678"}),
            "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Seattle/Intern_JR-1": ("other", {}),
            "https://www.linkedin.com/jobs/view/123": ("linkedin", {}),
        }
        for url, want in cases.items():
            self.assertEqual(fp.route(url), want, url)

    def test_linkedin_never_fetched(self):
        with mock.patch.object(fp, "get", side_effect=AssertionError("fetched")), tempfile.TemporaryDirectory() as d:
            rec = fp.posting("https://www.linkedin.com/jobs/view/123", "", Path(d), ST)
        self.assertEqual((rec["ok"], rec["need_browser"], rec["error"]), (False, True, "linkedin"))

    def test_private_endpoints_unused(self):
        src = (REPO / "skills" / "job-gate" / "scripts" / "fetch_posting.py").read_text()
        code = src.split('"""', 2)[2]  # the docstring names them to say they're excluded
        self.assertNotIn("non-user-graphql", code)
        self.assertNotIn("/wday/cxs/", code)


class Parsers(unittest.TestCase):
    def test_greenhouse(self):
        p = fp.greenhouse(fixture("greenhouse.json"))
        self.assertEqual(p["title"], "Software Engineer Intern, Summer 2027")
        self.assertEqual(p["company"], "Acme Robotics")
        self.assertEqual(p["req_id"], "REQ-1042")
        self.assertEqual(p["work_mode"], "hybrid")
        self.assertEqual(p["pay_text"], "$45 - $55")
        self.assertEqual(p["employer_published"], "2026-12-17")
        self.assertIn("- Pursuing a Bachelor's in CS", p["description"])
        self.assertEqual([q["label"] for q in p["questions"]], ["First Name", "Why Acme?", "Resume"])
        self.assertEqual(p["questions"][1], {"label": "Why Acme?", "required": True, "type": "textarea"})

    def test_ashby_picks_job_by_id(self):
        board = fixture("ashby.json")
        p = fp.ashby(board, "AAAAAAAA-bbbb-cccc-dddd-eeeeeeeeeeee", "acme-ai")
        self.assertEqual(p["title"], "Software Engineering Intern (Summer 2027)")
        self.assertEqual(p["company"], "Acme Ai")
        self.assertEqual(p["location"], "New York, NY; Boston, MA")
        self.assertEqual((p["work_mode"], p["pay_text"], p["employer_published"]), ("hybrid", "$50 - $60 per hour", "2026-12-18"))
        self.assertIsNone(fp.ashby(board, "99999999-0000-0000-0000-000000000000", "acme"))

    def test_lever(self):
        p = fp.lever(fixture("lever.json"), "acme-labs")
        self.assertEqual((p["title"], p["company"], p["work_mode"]), ("Backend Engineer Intern", "Acme Labs", "remote"))
        self.assertEqual(p["location"], "Austin, TX / Remote - US")
        self.assertEqual(p["pay_text"], "$40 - $48 per hour wage")
        self.assertEqual(p["employer_published"], "2026-12-19")
        self.assertIn("Requirements\n- Active TS/SCI clearance required.", p["description"])

    def test_smartrecruiters(self):
        p = fp.smartrecruiters(fixture("smartrecruiters.json"))
        self.assertEqual((p["title"], p["company"], p["req_id"]), ("Software Developer Intern", "Globex Corporation", "SR-77"))
        self.assertEqual((p["location"], p["employer_published"]), ("Denver, CO, us", "2026-12-16"))
        self.assertIn("Job Description\nThis is a part-time position", p["description"])

    def test_json_ld(self):
        j = fp.json_ld_posting(fixture("jsonld.html"))
        p = fp.from_json_ld(j, "https://www.initech.com/careers/1")
        self.assertEqual((p["title"], p["company"], p["req_id"]), ("Software Engineer Intern (January - May)", "Initech", "JR-5521"))
        self.assertEqual((p["location"], p["pay_text"]), ("Seattle, WA, US", "$30 - $35 per hour"))
        self.assertEqual(p["employer_published"], "2026-12-15")
        self.assertIn("Ability to obtain a security clearance.", p["description"])
        self.assertIsNone(fp.json_ld_posting("<html>no data</html>"))


class Screen(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(fp.screen("Software Engineer Intern", "Build things.\nStart date: June 1, 2027.", ST), ("ok", []))

    def test_early_start_date(self):
        v, why = fp.screen("SWE Intern", "Start date: May 4, 2027.", ST)
        self.assertEqual(v, "skip")
        self.assertIn('"Start date: May 4, 2027."', why[0])

    def test_hedged_start_is_check(self):
        self.assertEqual(verdict("Internships typically start on May 4, 2027."), "check")
        self.assertEqual(verdict("Interns may start as early as May 4, 2027."), "ok")

    def test_months_in_title(self):
        self.assertEqual(verdict("", title="Software Engineer Intern (January - May)"), "skip")
        self.assertEqual(verdict("", title="Software Engineer Intern (May - August 2027)"), "ok")

    def test_too_long(self):
        self.assertEqual(verdict("Candidates must be available for 6 months."), "skip")
        self.assertEqual(verdict("Requires 6 months of experience with Python."), "ok")
        self.assertEqual(verdict("This 12-week internship requires full-time availability."), "ok")

    def test_graduate_only(self):
        text = "Minimum Qualifications\n- Currently pursuing a Master's or PhD in Computer Science"
        self.assertEqual(verdict(text), "skip")
        self.assertEqual(verdict("Currently pursuing a Master's degree is preferred."), "ok")
        self.assertEqual(verdict("Preferred Qualifications\n- Currently pursuing a Master's or Ph.D. in CS"), "ok")
        self.assertEqual(verdict("Currently pursuing a Bachelor's, Master's or PhD in CS."), "ok")
        self.assertEqual(verdict("", title="PhD Research Intern"), "skip")
        self.assertEqual(verdict(text, st={**ST, "undergrad": False}), "ok")

    def test_clearance(self):
        self.assertEqual(verdict("Active TS/SCI clearance required."), "skip")
        self.assertEqual(verdict("Ability to obtain a security clearance."), "ok")
        self.assertEqual(verdict("Must be able to obtain a Secret clearance."), "ok")

    def test_part_time_and_school_year(self):
        self.assertEqual(verdict("This is a part-time position during the school year."), "skip")
        self.assertEqual(verdict("This is a year-round internship."), "skip")
        self.assertEqual(verdict("", title="Software Engineer Intern - Part-Time"), "skip")
        self.assertEqual(verdict("Interns may continue part-time during the school year."), "ok")

    def test_citizenship_only_for_non_citizens(self):
        text = "Must be a US citizen."
        self.assertEqual(verdict(text), "ok")
        self.assertEqual(verdict(text, st={**ST, "citizen": False}), "skip")
        self.assertEqual(verdict("We will not sponsor visas."), "ok")
        self.assertEqual(verdict("We will not sponsor visas.", st={**ST, "citizen": False, "sponsor": True}), "skip")

    def test_eeo_ignored(self):
        self.assertEqual(verdict("We hire without regard to citizenship, clearance required status or age."), "ok")

    def test_status_from_yaml(self):
        import prefs_yaml
        prefs = prefs_yaml.loads("term_window:\n  start: 2027-05-12\n  end: 2027-08-23\n")
        standing = prefs_yaml.loads(
            'work_authorization:\n  us_citizen: "Yes"\n  needs_sponsorship_now_or_future: "No"\n'
            "education:\n  - school: X\n    degree: Bachelor of Science\n    currently_enrolled: \"Yes\"\n")
        self.assertEqual(fp.status(prefs, standing), ST)
        self.assertEqual(fp.status({}, {})["start"], None)


class GenAI(unittest.TestCase):
    def test_detects_and_quotes(self):
        text = "About us.\nPlease do not use generative AI tools to write your application answers."
        self.assertEqual(fp.genai_rule(text), "Please do not use generative AI tools to write your application answers.")
        self.assertTrue(fp.genai_rule("The use of AI tools during interviews is strictly prohibited."))

    def test_ignores_other_ai_mentions(self):
        self.assertEqual(fp.genai_rule("You will build generative AI tools for our customers."), "")
        self.assertEqual(fp.genai_rule("We do not use AI tools to screen applications."), "")


class EndToEnd(unittest.TestCase):
    def run_main(self, args, pages):
        out = io.StringIO()
        with mock.patch.object(fp, "get", side_effect=lambda url, accept="": pages[url]), contextlib.redirect_stdout(out):
            code = fp.main(args)
        return code, json.loads(out.getvalue())

    def test_greenhouse_and_json_ld(self):
        gh = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345?questions=true&pay_transparency=true"
        page = "https://www.initech.com/careers/1"
        pages = {gh: (FIX / "greenhouse.json").read_text(), page: fixture("jsonld.html")}
        with tempfile.TemporaryDirectory() as d:
            prefs = Path(d, "preferences.yaml")
            prefs.write_text("term_window:\n  start: 2027-05-12\n  end: 2027-08-23\n")
            code, res = self.run_main(["https://job-boards.greenhouse.io/acme/jobs/4012345", page, "--out-dir", d,
                                       "--prefs", str(prefs),
                                       "--key", "Acme|REQ-1042|link", "--key", "initech-1"], pages)
            a, b = res["postings"]
            self.assertEqual(code, 0)
            self.assertEqual((a["site"], a["key"], a["term_text"], a["screen"]), ("greenhouse", "Acme|REQ-1042|link", "Summer 2027", "ok"))
            self.assertTrue(a["genai_restricted"])
            self.assertIn("generative AI", a["genai_quote"])
            self.assertEqual(Path(a["jd_path"]).name, "Acme_REQ-1042_link.txt")
            self.assertIn("Build robot software.", Path(a["jd_path"]).read_text())
            self.assertEqual((b["site"], b["screen"]), ("other", "skip"))

    def test_need_browser_exit_2_and_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            code, res = self.run_main(["https://www.linkedin.com/jobs/view/1", "--out-dir", d], {})
            self.assertEqual((code, res["postings"][0]["need_browser"]), (2, True))
            code, res = self.run_main(["https://a.com/1", "https://a.com/2", "--out-dir", d, "--key", "one"], {})
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
