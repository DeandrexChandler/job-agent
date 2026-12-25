"""apply-fill ext_report.js: reads AutoInternship's button and report, under node with a made-up page."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "skills" / "apply-fill" / "scripts" / "ext_report.js"

SAVED = """AutoInternship report: filled 3, left 2, tidied 1. Profile: 12 saved answers.

Check: the site filled these differently from the profile:
- First Name = Ad (profile: Ada)

Left for you or Claude (* = required):
- Why us?* (text box)
- Gender (dropdown: Female | Male)

Tidied (put in badly by the site or the browser):
- Role Description: joined 2 broken lines

Filled: Email = ada@example.com · Phone = 5550100 · City = London

Already filled: Last Name = Lovelace · Country = UK"""

# A made-up page: {report, shown, disabled, frame} -> what the script reads from it.
FAKE = """
const c = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const els = c.report === null ? {} : {
  '#autointernship-fill-button': {disabled: !!c.disabled},
  '#autointernship-report': {style: {display: c.shown ? 'block' : 'none'}},
  '#autointernship-report-text': {shadowRoot: {textContent: c.report}},
};
const doc = (map, frames) => ({documentElement: {}, querySelector: (s) => map[s] || null, querySelectorAll: () => frames});
global.location = {href: 'https://x.example/apply'};
global.document = c.frame === 'same' ? doc({}, [{contentDocument: doc(els, [])}])
  : c.frame ? doc({}, [{contentDocument: null, src: c.frame, offsetHeight: 900}]) : doc(els, []);
process.stdout.write(JSON.stringify(eval('(' + c.js + ')')()));
"""


@unittest.skipUnless(shutil.which("node"), "node is not on PATH")
class ExtReport(unittest.TestCase):
    def read(self, **page):
        page = {"report": SAVED, "shown": True, "js": JS.read_text(encoding="utf-8"), **page}
        got = subprocess.run(["node", "-e", FAKE], input=json.dumps(page), capture_output=True, text=True, check=True)
        return json.loads(got.stdout)

    def test_saved_report(self):
        out = self.read()
        self.assertEqual(out["button"], "ready")
        self.assertEqual(out["report"], {
            "filled": 3, "saved_answers": 12,
            "left": ["Why us?* (text box)", "Gender (dropdown: Female | Male)"],
            "check": ["First Name = Ad (profile: Ada)"],
            "already": ["Last Name = Lovelace", "Country = UK"],
            "tidied": ["Role Description: joined 2 broken lines"],
        })

    def test_states(self):
        self.assertIsNone(self.read(report=None)["button"])
        self.assertIsNone(self.read(shown=False)["report"])
        busy = self.read(report="AutoInternship report: still filling this page.", disabled=True)
        self.assertEqual((busy["button"], busy["report"]), ("filling", None))
        err = "AutoInternship couldn't fill this page: no profile"
        self.assertEqual(self.read(report=err)["report"], {"error": err})

    def test_frames(self):
        self.assertEqual(self.read(frame="same")["report"]["filled"], 3)
        src = "https://job-boards.greenhouse.io/embed/job_app?token=1"
        self.assertEqual(self.read(frame=src)["open_frame"], [src])
        self.assertNotIn("open_frame", self.read(frame="https://www.google.com/recaptcha"))

    def test_never_writes_to_the_page(self):
        js = JS.read_text(encoding="utf-8")
        for bad in (".click(", ".focus(", "dispatchEvent", "innerHTML =", "textContent =", "setAttribute(", ".value ="):
            self.assertNotIn(bad, js)


if __name__ == "__main__":
    unittest.main()
