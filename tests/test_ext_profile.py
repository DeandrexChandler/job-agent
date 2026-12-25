"""ext_profile.py: standing answers to the AutoInternship profile, and the push through a fake CDP."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "apply-fill" / "scripts"))

import ext_profile  # noqa: E402

YAML = """
contact:
  full_name: Sam Van Test
  preferred_name: Sam
  email: sam@example.com
  phone: "(555) 010-0000"
  location: Springfield, IL, USA
  address: "1 Test St, Springfield, IL 00000"
  zip: "00000"
links:
  github: https://github.com/example
  website: ""
work_authorization:
  authorized_to_work: "Yes"
  needs_sponsorship_now_or_future: "No"
  willing_to_relocate: yes
  available_from: 2030-05-02
  us_citizen: "Yes"
education:
  - school: Old College
    start: 2025-08
    end: 2026-08
    gpa: "3.10"
    currently_enrolled: "No"
  - school: New University
    degree: Bachelor of Science
    major: Physics
    start: 2026-08
    end: 2030-05
    currently_enrolled: "Yes"
gpa_policy: "leave GPA fields empty unless required"
work_history:
  - employer: Test Diner
    title: Cook
    location: Springfield, IL
    start: 2025-11
    end: 2026-10
screeners:
  - question: "Have you ever been convicted of a felony?"
    answer: "No (user chose to answer No directly, 2030-01-01)"
  - question: "Current or former US Government employees: rules on accepting business courtesies?"
    answer: "Yes (confirms compliance; user is not a government employee). Set by the user 2030-01-01 for Acme"
  - question: "Can you commit to long weeks?"
    answer: "Only when the posting pays well: then Yes (set by the user 2030-01-01)"
  - question: "Have you ever held a security clearance?"
    answer: "No, unless an internship counts"
  - question: "What is your favorite color?"
    answer: "Blue"
agreements:
  arbitration: sign
documents:
  transcript: ~/secret.pdf
eeo:
  gender: Female
  race_ethnicity: Two or more races (Asian; White)
  hispanic_or_latino: "No"
  veteran_status: I am not a protected veteran
  disability_status: No, I do not have a disability
  sexual_orientation: Heterosexual
  transgender: Decline to self-identify
  pronouns: she/her
"""


def built():
    prefs = ext_profile._load("prefs_yaml", ext_profile.SKILLS / "job-gate" / "scripts" / "prefs_yaml.py")
    return ext_profile.build(prefs.loads(YAML))


class Build(unittest.TestCase):
    def test_shape_and_formats(self):
        p = built()
        self.assertEqual(set(p), set(ext_profile.TEXT_KEYS) | {"work", "projects", "education", "savedAnswers"})
        want = {"firstName": "Sam", "lastName": "Van Test", "preferredName": "", "street": "1 Test St",
                "city": "Springfield", "state": "IL", "country": "United States", "postalCode": "00000",
                "workAuthorized": "yes", "needsSponsorship": "no", "needsSponsorshipForInternship": "no",
                "willingToRelocate": "yes", "availableFrom": "May 2, 2030", "availableUntil": "",
                "expectedGraduation": "May 2030", "enrolled": "yes", "returningToSchool": "", "atLeast18": "",
                "gender": "female", "race": "two-or-more", "hispanicLatino": "no", "veteranStatus": "no",
                "disabilityStatus": "no", "sexualOrientation": "straight", "transgender": "decline",
                "pronouns": "she", "lgbtq": "", "website": "", "linkedin": ""}
        self.assertEqual({k: p[k] for k in want}, want)
        self.assertEqual([e["school"] for e in p["education"]], ["New University", "Old College"])
        self.assertEqual([e["gpa"] for e in p["education"]], ["", ""])
        self.assertEqual(p["work"], [{"title": "Cook", "company": "Test Diner", "location": "Springfield, IL",
                                      "start": "Nov 2025", "end": "Oct 2026", "highlights": ""}])
        self.assertNotIn("secret", json.dumps(p))

    def test_only_plain_screeners_are_saved(self):
        self.assertEqual(built()["savedAnswers"], [{"match": "convicted of a felony", "answer": "No"},
                                                   {"match": "accepting business courtesies", "answer": "Yes"}])


class FakeCDP:
    class CDPError(Exception):
        pass

    def __init__(self, loaded=True):
        self.loaded, self.stored, self.closed = loaded, None, []

    def new_page(self, url, port):
        return {"id": "T1", "webSocketDebuggerUrl": "ws://fake"}

    def close_page(self, tab_id, port):
        self.closed.append(tab_id)

    def Page(self, ws_url):
        fake = self

        class Page:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def evaluate(self, js, await_promise=True):
                if js.startswith("location.href"):
                    if not fake.loaded:
                        raise fake.CDPError("chrome is not defined")
                    return True
                if js.startswith("chrome.storage.local.set"):
                    fake.stored = json.loads(js[js.index("{profile: ") + 10:js.rindex("}).then")])
                    return True
                return fake.stored

        return Page()


class Push(unittest.TestCase):
    def test_id(self):
        got = ext_profile.extension_id("/no/such/dir")
        self.assertRegex(got, "^[a-p]{32}$")
        self.assertEqual(got, ext_profile.extension_id("/no/such/dir/"))

    def test_push_and_close(self):
        cdp, p = FakeCDP(), built()
        ext_profile.push(p, "abc", 9333, cdp)
        self.assertEqual((cdp.stored, cdp.closed), (p, ["T1"]))

    def test_not_loaded_skips_and_closes_its_tab(self):
        cdp = FakeCDP(loaded=False)
        with self.assertRaises(ext_profile.Skip):
            ext_profile.push(built(), "abc", 9333, cdp, wait_s=0)
        self.assertEqual((cdp.stored, cdp.closed), (None, ["T1"]))

    def test_cli_line_has_no_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            answers = Path(tmp) / "a.yaml"
            answers.write_text(YAML, encoding="utf-8")
            real = ext_profile._load
            for loaded, code, line in ((True, 0, "ext profile: pushed, 2 saved answers"),
                                       (False, 1, "ext profile: skipped, extension not loaded in Chrome")):
                cdp, buf = FakeCDP(loaded), io.StringIO()
                load = lambda name, path: cdp if name == "cdp" else real(name, path)
                with mock.patch.object(ext_profile, "_load", load), contextlib.redirect_stdout(buf), \
                        mock.patch.object(ext_profile.time, "monotonic", side_effect=[0, 10]):
                    got = ext_profile.main(["--push", "--answers", str(answers), "--ext-dir", tmp])
                self.assertEqual((got, buf.getvalue().strip()), (code, line))


class ExtensionKeys(unittest.TestCase):
    def test_extra_fields_by_the_extensions_own_names(self):
        p = ext_profile.build({"extension": {"atLeast18": True, "classStanding": "Junior", "resume": "x"}})
        self.assertEqual((p["atLeast18"], p["classStanding"]), ("yes", "Junior"))
        self.assertNotIn("resume", p)


if __name__ == "__main__":
    unittest.main()
