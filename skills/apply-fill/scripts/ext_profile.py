#!/usr/bin/env python3
"""Build the AutoInternship extension's profile from standing-answers.yaml and push it. Standard library only.

  ext_profile.py --out profile.json [--answers PATH]
  ext_profile.py --push [--answers PATH] [--ext-dir DIR] [--ext-id ID] [--port 9333]

Only stated facts go in: whatever standing answers don't say stays empty, so the form audit and the agent
handle it. No resume, documents, agreements or passwords. Field names and value formats are the
extension's (shared.js, autofill.js).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parent.parent
ANSWERS = "~/.job-agent/profile/standing-answers.yaml"
EXT_DIR = "~/.job-agent/autointernship"

TEXT_KEYS = """firstName lastName preferredName email phone street city state postalCode country linkedin github portfolio
website expectedGraduation classStanding enrolled returningToSchool relevantCoursework internshipTerm availableFrom
availableUntil workAuthDetails summary skills yearsExperience workAuthorized authCountry needsSponsorship
needsSponsorshipForInternship willingToRelocate governmentEmployee governmentRelative atLeast18 salary startDate
workPreference gender pronouns hispanicLatino race veteranStatus disabilityStatus lgbtq transgender sexualOrientation
writingStyle extraRules roleTypes skipCompanies skipSites""".split()

# (pattern on the screener's question, the phrases the extension looks for in a form's question). A screener with
# no row here is not saved: a phrase has to be narrow enough that the same answer is true wherever it appears.
SCREENER_PHRASES = [
    (r"felony", ["convicted of a felony"]),
    (r"ever held a security clearance", ["held a security clearance"]),
    (r"willing to obtain .*security clearance",
     ["willing to obtain a security clearance", "willing to obtain a u.s. government security clearance"]),
    (r"citizen of another country", ["citizen of another country", "dual citizenship"]),
    (r"permanent resident in any other", ["permanent resident in any other country"]),
    (r"outside the us for 12", ["outside the us for 12 consecutive months",
                                "outside the u.s. for 12 consecutive months"]),
    (r"related to anyone who works", ["related to anyone who works",
                                      "relationship with a current employee"]),
    (r"fully contribute in support of", ["reasons why you would not be able to fully contribute"]),
    (r"accepting business courtesies", ["accepting business courtesies"]),
    (r"SAT score", ["sat score", "act score"]),
]
CONDITION = re.compile(r"\b(only|when|if|unless|otherwise|except|depends?)\b", re.I)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _text(v) -> str:
    return "" if v is None else str(v).strip()


def _yn(v) -> str:
    """"yes", "no" or "" (the YAML reader turns a bare yes/no into a bool)."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    t = _text(v).lower()
    return t if t in ("yes", "no") else ""


def _date(v, fmt="%b %Y") -> str:
    """"2025-11" -> "Nov 2025" (with fmt); anything else is kept as written."""
    t = _text(v)
    for pattern in ("%Y-%m-%d", "%Y-%m"):
        try:
            d = time.strptime(t, pattern)
        except ValueError:
            continue
        return time.strftime(fmt, d).replace(" 0", " ")
    return t


def _code(v, table) -> str:
    """The extension's code for a self-identification answer; "" when it can't be told for sure."""
    if isinstance(v, bool):
        v = _yn(v)
    t = _text(v).lower()
    if re.search(r"\bdecline\b|prefer not|(don't|do not) wish", t):
        return "decline"
    return next((code for pattern, code in table if re.search(pattern, t)), "")


def plain_answer(answer) -> str:
    """The answer without its "(set by the user ...)" provenance; "" when it holds a condition."""
    if isinstance(answer, bool):
        return "Yes" if answer else "No"
    t = re.sub(r"[.;]?\s*\b(set|confirmed) by the user\b[^()]*$", "", _text(answer), flags=re.I)
    t = re.sub(r"\s*\([^()]*\b(user|confirms|set by)\b[^()]*\)", "", t, flags=re.I).strip(" .;")
    return "" if "(" in t or CONDITION.search(t) else t


def saved_answers(screeners) -> list:
    out = []
    for s in screeners or []:
        question, answer = _text(s.get("question")), plain_answer(s.get("answer"))
        if not answer:
            continue
        for pattern, phrases in SCREENER_PHRASES:
            if re.search(pattern, question, re.I):
                out += [{"match": p, "answer": answer} for p in phrases]
    return out


def build(answers: dict) -> dict:
    contact, links = answers.get("contact") or {}, answers.get("links") or {}
    auth, eeo = answers.get("work_authorization") or {}, answers.get("eeo") or {}
    p = dict.fromkeys(TEXT_KEYS, "")
    p.update(work=[], projects=[], education=[], savedAnswers=saved_answers(answers.get("screeners")))

    first, _, last = _text(contact.get("full_name")).partition(" ")
    preferred = _text(contact.get("preferred_name"))
    p.update(firstName=first, lastName=last.strip(), preferredName="" if preferred == first else preferred,
             email=_text(contact.get("email")), phone=_text(contact.get("phone")),
             postalCode=_text(contact.get("zip")))
    place = [x.strip() for x in _text(contact.get("location")).split(",")]
    if len(place) == 3:
        usa = place[2].upper() in ("USA", "US", "UNITED STATES")
        p.update(city=place[0], state=place[1], country="United States" if usa else place[2])
    address = _text(contact.get("address"))
    if "," in address:
        p["street"] = address.split(",")[0].strip()
    for key in ("linkedin", "github", "website"):
        p[key] = _text(links.get(key))

    p["workAuthorized"] = _yn(auth.get("authorized_to_work"))
    p["needsSponsorship"] = _yn(auth.get("needs_sponsorship_now_or_future"))
    if p["needsSponsorship"] == "no":  # never needing it covers the internship too
        p["needsSponsorshipForInternship"] = "no"
    if _yn(auth.get("us_citizen")) == "yes":
        p.update(authCountry="United States", workAuthDetails="U.S. citizen")
    p["willingToRelocate"] = _yn(auth.get("willing_to_relocate"))
    p["availableFrom"] = _date(auth.get("available_from"), "%B %d, %Y")
    p["availableUntil"] = _date(auth.get("available_until"), "%B %d, %Y")

    # GPA: a policy of "empty unless required" means the Fill button never types it; the agent decides.
    policy = _text(answers.get("gpa_policy")).lower()
    hide_gpa = "empty unless required" in policy
    schools = sorted(answers.get("education") or [], key=lambda e: _yn(e.get("currently_enrolled")) != "yes")
    p["education"] = [{"school": _text(e.get("school")), "degree": _text(e.get("degree")),
                       "field": _text(e.get("major")), "minor": _text(e.get("minor")),
                       "start": _date(e.get("start")), "end": _date(e.get("end")),
                       "gpa": "" if hide_gpa else _text(e.get("gpa"))} for e in schools]
    if schools and _yn(schools[0].get("currently_enrolled")) == "yes":
        p["enrolled"] = "yes"
        p["expectedGraduation"] = p["education"][0]["end"]
    p["work"] = [{"title": _text(w.get("title")), "company": _text(w.get("employer")),
                  "location": _text(w.get("location")), "start": _date(w.get("start")), "end": _date(w.get("end")),
                  "highlights": ""} for w in answers.get("work_history") or []]

    p["gender"] = _code(eeo.get("gender"), [(r"^female\b", "female"), (r"^male\b", "male"),
                                            (r"non-?binary", "nonbinary")])
    p["pronouns"] = _code(eeo.get("pronouns"), [(r"^she\b", "she"), (r"^he\b", "he"), (r"^they\b", "they")])
    p["hispanicLatino"] = _code(eeo.get("hispanic_or_latino"), [(r"^yes\b", "yes"), (r"^no\b", "no")])
    p["race"] = _code(eeo.get("race_ethnicity"), [
        (r"^two or more", "two-or-more"), (r"^american indian|^alaska", "american-indian"), (r"^asian", "asian"),
        (r"^black|^african", "black"), (r"^native hawaiian|^pacific", "pacific-islander"), (r"^white", "white")])
    p["veteranStatus"] = _code(eeo.get("veteran_status"), [
        (r"not a (protected )?veteran", "no"), (r"protected veteran", "protected")])
    p["disabilityStatus"] = _code(eeo.get("disability_status"), [(r"^no\b", "no"), (r"^yes\b", "yes")])
    for key, source in (("lgbtq", "lgbtq"), ("transgender", "transgender")):
        p[key] = _code(eeo.get(source), [(r"^yes\b", "yes"), (r"^no\b", "no")])
    p["sexualOrientation"] = _code(eeo.get("sexual_orientation"), [
        (r"straight|heterosexual", "straight"), (r"^gay\b", "gay"), (r"lesbian", "lesbian"),
        (r"bisexual", "bisexual"), (r"pansexual", "pansexual"), (r"asexual", "asexual"), (r"queer", "queer")])
    # `extension:` in standing answers holds anything else, under the extension's own field names.
    for key, value in (answers.get("extension") or {}).items():
        if key in TEXT_KEYS:
            p[key] = _yn(value) or _text(value)
    return p


def extension_id(ext_dir) -> str:
    """Chrome's ID for an unpacked extension with no `key`: its folder path, hashed, spelled a-p."""
    digest = hashlib.sha256(os.path.realpath(os.path.expanduser(str(ext_dir))).encode()).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


class Skip(Exception):
    """A reason safe to print: no personal values."""


def push(profile: dict, ext_id: str, port: int, cdp, wait_s: float = 5.0) -> None:
    """Write profile to the extension's storage from its own options page, in a tab this opens and closes."""
    url = f"chrome-extension://{ext_id}/options.html"
    tab = cdp.new_page(url, port)
    try:
        with cdp.Page(tab["webSocketDebuggerUrl"]) as page:
            check = ("location.href === %s && document.readyState === 'complete' && "
                     "chrome.runtime.getManifest().name === 'AutoInternship'" % json.dumps(url))
            end = time.monotonic() + wait_s
            while True:
                try:
                    if page.evaluate(check) is True:
                        break
                except cdp.CDPError:  # still loading, or an error page
                    pass
                if time.monotonic() >= end:
                    raise Skip("extension not loaded in Chrome")
                time.sleep(0.2)
            page.evaluate("chrome.storage.local.set({profile: %s}).then(() => true)" % json.dumps(profile))
            if page.evaluate("chrome.storage.local.get('profile').then((r) => r.profile)") != profile:
                raise Skip("read-back did not match")
    finally:
        cdp.close_page(tab["id"], port)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--answers", default=ANSWERS)
    ap.add_argument("--out", help="write the profile JSON here")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--ext-dir", default=EXT_DIR)
    ap.add_argument("--ext-id")
    ap.add_argument("--port", type=int, default=9333)
    args = ap.parse_args(argv)
    if not (args.out or args.push):
        ap.error("give --out or --push")
    try:
        prefs_yaml = _load("prefs_yaml", SKILLS / "job-gate" / "scripts" / "prefs_yaml.py")
        profile = build(prefs_yaml.load(args.answers))
        if args.out:
            Path(args.out).expanduser().write_text(json.dumps(profile, indent=2), encoding="utf-8")
        if args.push:
            if not args.ext_id and not Path(args.ext_dir).expanduser().is_dir():
                raise Skip("extension folder not found")
            cdp = _load("cdp", SKILLS / "job-setup" / "scripts" / "cdp.py")
            push(profile, args.ext_id or extension_id(args.ext_dir), args.port, cdp)
            print(f"ext profile: pushed, {len(profile['savedAnswers'])} saved answers")
    except Skip as exc:
        print(f"ext profile: skipped, {exc}")
        return 1
    except Exception as exc:  # the message could carry profile values: name the error only
        print(f"ext profile: skipped, {type(exc).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
