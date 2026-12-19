"""apply-fill form_audit.js: one evaluate_script function, and its pure helpers under node."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "skills" / "apply-fill" / "scripts" / "form_audit.js"

# [helper, args, expected]
CASES = [
    ["truncate", ["  a   b  "], "a b"],
    ["truncate", ["x" * 100], "x" * 77 + "..."],
    ["truncate", ["abcdef", 5], "ab..."],
    ["truncate", [None], ""],
    ["isFinalLabel", ["Submit application"], True],
    ["isFinalLabel", ["Save and Continue"], True],
    ["isFinalLabel", ["Apply"], True],
    ["isFinalLabel", ["Review"], True],
    ["isFinalLabel", ["Remove file"], False],
    ["isFinalLabel", ["Upload resume"], False],
    ["isFinalLabel", [""], False],
    ["isFinalLabel", ["Submit " + "x" * 80], False],
    ["looksLikeConfirmation", ["Apply for this job", "https://x.example/gh/acme/jobs/1"], False],
    ["looksLikeConfirmation", ["", "https://x.example/gh/acme/jobs/1/thanks"], True],
    ["looksLikeConfirmation", ["Thank you for applying to Acme", "https://x.example/apply"], True],
    ["looksLikeConfirmation", ["Your application has been received.", "https://x.example/a"], True],
    # EEO text says "thank you" too; that alone is not a confirmation.
    ["looksLikeConfirmation", ["Thank you. Voluntary self-identification", "https://x.example/a"], False],
    # Query strings carry tracking words; only the path counts.
    ["looksLikeConfirmation", ["", "https://x.example/apply?utm=thankyou"], False],
    ["looksLikeError", ["This field is required"], True],
    ["looksLikeError", ["Your form needs corrections"], True],
    ["looksLikeError", ["Please enter a valid email"], True],
    ["looksLikeError", ["First Name"], False],
    ["isRequiredLabel", ["First Name *"], True],
    ["isRequiredLabel", ["Email (required)"], True],
    ["isRequiredLabel", ["Cover letter (optional)"], False],
    ["isRequiredLabel", ["Phone"], False],
    ["fileNames", ["Ada_Lovelace_Resume.pdf Remove file"], ["Ada_Lovelace_Resume.pdf"]],
    ["fileNames", ["Attached: Resume 2027.docx (84 KB)"], ["Resume 2027.docx"]],
    ["fileNames", ["No file chosen"], []],
]


@unittest.skipUnless(shutil.which("node"), "node is not on PATH")
class FormAudit(unittest.TestCase):
    def test_whole_file_is_one_function_expression(self):
        js = JS.read_text(encoding="utf-8")
        prog = ("const f = new Function('return (' + " + json.dumps(js) + " + ')')();\n"
                "if (typeof f !== 'function') throw new Error('not a function');\n")
        subprocess.run(["node", "-e", prog], check=True, capture_output=True, text=True)

    def test_pure_helpers(self):
        js = JS.read_text(encoding="utf-8")
        pure = js.split("// pure:start", 1)[1].split("// pure:end", 1)[0]
        prog = (pure + "\nconst H = {truncate, isFinalLabel, looksLikeConfirmation, looksLikeError, isRequiredLabel, fileNames};\n"
                "const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
                "process.stdout.write(JSON.stringify(cases.map(([h, a]) => H[h](...a))));\n")
        got = subprocess.run(["node", "-e", prog], input=json.dumps(CASES), capture_output=True,
                             text=True, check=True).stdout
        for (helper, args, want), have in zip(CASES, json.loads(got)):
            self.assertEqual(have, want, f"{helper}{tuple(args)}")

    def test_never_writes_to_the_page(self):
        js = JS.read_text(encoding="utf-8")
        for bad in (".click(", ".focus(", "scrollIntoView", "dispatchEvent", "innerHTML =", "textContent =",
                    "setAttribute(", "removeAttribute(", ".submit(", "location.href ="):
            self.assertFalse(bad in js, f"form_audit.js contains {bad!r}")
        # The only .value / .checked writes allowed are on the audit's own `f` record.
        self.assertEqual(re.findall(r"(?<!\bf)\.(?:value|checked)\s*=(?!=)", js), [])


if __name__ == "__main__":
    unittest.main()
