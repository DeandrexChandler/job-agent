#!/usr/bin/env python3
"""Read job postings from public, documented job data and screen them against the user's profile.

  fetch_posting.py URL [URL...] --out-dir DIR [--standing standing-answers.yaml]
                   [--prefs preferences.yaml] [--key JOB_KEY ...]

One --key per URL (optional; the default key comes from the URL). Sources, public endpoints only:
Greenhouse Job Board API, Lever Postings API, Ashby Posting API, SmartRecruiters Posting API, and any
page with schema.org JobPosting JSON-LD (many Workday and company sites). Not used on purpose: Ashby's
non-user-graphql and Workday's /wday/cxs/ (undocumented). LinkedIn is never fetched.

Writes each description to DIR/<key>.txt and prints {"postings": [...]}. screen is "skip" when the text
plainly rules the user out (start before term_window.start, a required length longer than the window,
graduate-only, an active clearance now, part-time or school-year only, citizenship or sponsorship for
a non-citizen), "check" for wording a person should judge, else "ok"; screen_why quotes the sentences.
Exit 0 all read, 2 some need the browser, 1 bad input.

Parsers and screen patterns adapted from pqthangv/AutoInternshipClaude, MIT.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import html
import http.client
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prefs_yaml  # noqa: E402

UA = "Mozilla/5.0 (compatible; job-agent; reads public job postings)"
UUID = r"([0-9a-fA-F-]{36})"


@lru_cache(maxsize=None)  # one Ashby board download per company per run
def get(url: str, accept: str = "application/json") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def plain(fragment) -> str:
    """Job-description HTML as plain text: bullets and paragraphs, one per line."""
    s = str(fragment or "")
    if "&lt;" in s and "<" not in s:  # Greenhouse sends its HTML escaped
        s = html.unescape(s)
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"(?i)<br\s*/?>|</?(p|div|ul|ol|li|tr|table|section|h[1-6])\b[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", x).strip() for x in s.split("\n")]
    out = []
    for line in lines:
        if out and out[-1] == "-" and line:
            out[-1] = "- " + line
        elif line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def day(v) -> str:
    """ISO date from an ISO string or epoch milliseconds."""
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)):
        return dt.datetime.fromtimestamp(v / 1000, dt.timezone.utc).date().isoformat()
    return str(v)[:10]


def money(lo, hi=None, cur="USD", unit="") -> str:
    def f(n):
        n = float(n)
        return f"${n:,.0f}" if n == int(n) else f"${n:,.2f}"
    text = f(lo) + ("" if hi in (None, "", lo) or float(hi) <= 0 else " - " + f(hi))
    return text + ("" if cur in (None, "", "USD") else f" {cur}") + (f" per {unit}" if unit else "")


def mode_of(*texts) -> str:
    t = " ".join(str(x or "") for x in texts).lower()
    if "hybrid" in t:
        return "hybrid"
    if "remote" in t or "telecommute" in t:
        return "remote"
    if re.search(r"on-?site|in[- ]office|in[- ]person", t):
        return "onsite"
    return ""


def route(url: str):
    """(site, ids) for a link. site is greenhouse, ashby, lever, smartrecruiters, linkedin or other."""
    u = urllib.parse.urlparse(url.strip())
    host, path, q = u.netloc.lower(), u.path, urllib.parse.parse_qs(u.query)
    if "linkedin.com" in host:
        return "linkedin", {}
    if host.endswith("greenhouse.io"):
        m = re.match(r"/([^/]+)/jobs/(\d+)", path)
        if m and m.group(1) != "embed":
            return "greenhouse", {"board": m.group(1), "id": m.group(2)}
    jid = (q.get("gh_jid") or q.get("token") or [""])[0]
    if jid.isdigit() and (host.endswith("greenhouse.io") or "gh_jid" in q):
        return "greenhouse", {"board": (q.get("for") or [None])[0], "id": jid}
    if host == "jobs.ashbyhq.com":
        m = re.match(r"/([^/]+)/" + UUID, path)
        if m:
            return "ashby", {"org": urllib.parse.unquote(m.group(1)), "id": m.group(2).lower()}
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        m = re.match(r"/([^/]+)/" + UUID, path)
        if m:
            api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
            return "lever", {"company": m.group(1), "id": m.group(2), "api": api}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        m = re.match(r"/([^/]+)/(\d+)", path)
        if m:
            return "smartrecruiters", {"company": m.group(1), "id": m.group(2)}
    return "other", {}


def from_slug(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


# ---- parsers: decoded JSON or HTML in, the same dict out ----

def greenhouse(d: dict) -> dict:
    pay = [money(r["min_cents"] / 100, (r.get("max_cents") or 0) / 100, r.get("currency_type"))
           for r in d.get("pay_input_ranges") or [] if r.get("min_cents") is not None]
    questions = []
    for q in d.get("questions") or []:
        types = [f.get("type") for f in q.get("fields") or []]
        if types and not all(t == "input_hidden" for t in types):
            questions.append({"label": " ".join(str(q.get("label") or "").split()),
                              "required": bool(q.get("required")), "type": types[0]})
    loc = (d.get("location") or {}).get("name") or ""
    text = plain(d.get("content"))
    rid = str(d.get("requisition_id") or "").strip()  # some boards put "See Opening ID" here
    return {"title": d.get("title") or "", "company": d.get("company_name") or "", "location": loc,
            "work_mode": mode_of(loc), "pay_text": "; ".join(pay),
            "employer_published": day(d.get("first_published") or d.get("updated_at")),
            "req_id": rid if rid and " " not in rid else str(d.get("id") or ""), "description": text,
            "questions": questions}


def ashby(board: dict, job_id: str, org: str):
    j = next((x for x in board.get("jobs") or [] if str(x.get("id", "")).lower() == job_id.lower()), None)
    if not j:
        return None
    comp = j.get("compensation") or {}
    locs = [j.get("location")] + [x.get("location") for x in j.get("secondaryLocations") or []]
    return {"title": j.get("title") or "", "company": from_slug(org), "location": "; ".join(x for x in locs if x),
            "work_mode": mode_of(j.get("workplaceType"), "remote" if j.get("isRemote") else ""),
            "pay_text": comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary") or "",
            "employer_published": day(j.get("publishedAt")), "req_id": job_id,
            "description": j.get("descriptionPlain") or plain(j.get("descriptionHtml")), "questions": []}


def lever(d: dict, company: str) -> dict:
    cats = d.get("categories") or {}
    s = d.get("salaryRange") or {}
    pay = money(s["min"], s.get("max"), s.get("currency"), str(s.get("interval") or "").replace("-", " ").replace("per ", "", 1)) \
        if s.get("min") is not None else ""
    parts = [d.get("descriptionPlain") or plain(d.get("description"))]
    parts += [f"{x.get('text', '')}\n{plain(x.get('content'))}" for x in d.get("lists") or []]
    parts.append(d.get("additionalPlain") or plain(d.get("additional")))
    loc = " / ".join(cats.get("allLocations") or [cats.get("location") or ""])
    return {"title": d.get("text") or "", "company": from_slug(company), "location": loc,
            "work_mode": mode_of(d.get("workplaceType"), loc), "pay_text": pay,
            "employer_published": day(d.get("createdAt")), "req_id": str(d.get("id") or ""),
            "description": "\n\n".join(x for x in parts if x), "questions": []}


def smartrecruiters(d: dict) -> dict:
    loc = d.get("location") or {}
    where = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
    secs = (d.get("jobAd") or {}).get("sections") or {}
    parts = [f"{(secs.get(k) or {}).get('title') or ''}\n{plain((secs.get(k) or {}).get('text'))}".strip()
             for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
             if (secs.get(k) or {}).get("text")]
    return {"title": d.get("name") or "", "company": (d.get("company") or {}).get("name") or "", "location": where,
            "work_mode": "remote" if loc.get("remote") else "hybrid" if loc.get("hybrid") else mode_of(where),
            "pay_text": "", "employer_published": day(d.get("releasedDate")),
            "req_id": str(d.get("refNumber") or d.get("id") or ""), "description": "\n\n".join(parts), "questions": []}


def json_ld_posting(body: str):
    """The first schema.org JobPosting in a page's ld+json scripts, or None."""
    for m in re.finditer(r'(?is)<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', body):
        try:
            stack = [json.loads(m.group(1).strip())]
        except json.JSONDecodeError:
            continue
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                kind = x.get("@type")
                if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                    return x
                stack.extend(v for v in (x.get("@graph"),) if v)
    return None


def _place(loc) -> str:
    if isinstance(loc, str):
        return loc
    a = (loc or {}).get("address") or {} if isinstance(loc, dict) else {}
    if isinstance(a, str):
        return a
    c = a.get("addressCountry")
    c = c.get("name") if isinstance(c, dict) else c
    return ", ".join(str(x) for x in (a.get("addressLocality"), a.get("addressRegion"), c) if x)


def from_json_ld(j: dict, url: str) -> dict:
    org = j.get("hiringOrganization")
    company = str((org.get("name") if isinstance(org, dict) else org) or "").strip()
    locs = j.get("jobLocation") or []
    places = [_place(x) for x in (locs if isinstance(locs, list) else [locs])]
    remote = "TELECOMMUTE" in str(j.get("jobLocationType", "")).upper()
    s = j.get("baseSalary") or {}
    v = s.get("value") if isinstance(s, dict) else None
    pay = ""
    if isinstance(v, dict) and (v.get("minValue") or v.get("value")):
        try:
            pay = money(v.get("minValue") or v.get("value"), v.get("maxValue"), s.get("currency"),
                        str(v.get("unitText") or "").lower())
        except (TypeError, ValueError):
            pay = ""
    ident = j.get("identifier")
    ident = ident.get("value") if isinstance(ident, dict) else ident
    loc = "; ".join(dict.fromkeys(p for p in places + (["Remote"] if remote else []) if p))
    host = urllib.parse.urlparse(url).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return {"title": html.unescape(str(j.get("title") or "")), "company": company or host.split(".")[0].title(),
            "location": loc, "work_mode": "remote" if remote else mode_of(loc), "pay_text": pay,
            "employer_published": day(j.get("datePosted")), "req_id": str(ident or ""),
            "description": html.unescape(plain(j.get("description"))), "questions": []}


# ---- term and GenAI ----

TERM = re.compile(r"\b(summer|fall|autumn|spring|winter)\s*(?:of\s*)?'?(20\d\d)\b|\b(20\d\d)\s+(summer|fall|autumn|spring|winter)\b", re.I)


def term_text(title: str, text: str) -> str:
    m = TERM.search(title or "") or TERM.search(text or "")
    if not m:
        return ""
    season, year = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
    return f"{season.title()} {year}"


AI = r"(generative ai|gen ?ai|ai[- ](tools?|assistants?|generated|writing)|chat ?gpt|large language models?|llms?|artificial intelligence( tools?)?)"
GENAI = re.compile(
    rf"\b(do not|don'?t|please (do not|refrain from|avoid)|must not|should not|may not|not (permitted|allowed) to|"
    rf"refrain from|without (the )?(use|help|assistance) of)\b[^.]{{0,80}}\b{AI}"
    rf"|\b(use of|using)\b[^.]{{0,40}}\b{AI}[^.]{{0,80}}\b(prohibited|not (permitted|allowed)|disqualif\w*|forbidden|strictly)\b", re.I)
APPLICANT = re.compile(r"\b(appl\w*|candidates?|interview\w*|responses?|answers?|submi\w*|resumes?|cover letters?|"
                       r"assessments?|essays?|questions?)\b", re.I)


def genai_rule(text: str) -> str:
    for s, _, _ in sentences(text):
        if GENAI.search(s) and APPLICANT.search(s) and not re.search(r"\bwe (do not|don'?t|never) use\b", s, re.I):
            return s
    return ""


# ---- eligibility screen ----

def undotted(s: str) -> str:
    s = re.sub(r"(?i)\bph\.\s?d\.?", "PhD", s)
    s = re.sub(r"(?i)\bu\.s\.(a\.)?", "US", s)
    return re.sub(r"(?i)\b(e\.g|i\.e|etc|vs)\.", lambda m: m.group(1).replace(".", ""), s)


PREF_HEAD = re.compile(r"\b(prefer\w*|nice to have|bonus|pluses|desired|ideal\w*)\b", re.I)
REQ_HEAD = re.compile(r"\b(required|requirements|minimum|basic|must have|what you need|eligibility)\b", re.I)
HEAD_WORDS = re.compile(r"\b(qualifications?|requirements?|skills|about|what you|who you|you will|looking for|eligibility|"
                        r"responsibilities|benefits|details|nice to have)\b", re.I)


def sentences(text):
    """(sentence, under a Preferred heading, under a Required heading) for each sentence of the text."""
    pref = req = False
    for raw in str(text or "").split("\n"):
        line = undotted(raw.strip())
        if not line:
            continue
        bullet = line.startswith(("-", "*"))
        if not bullet and len(line) <= 70 and not re.search(r"[.!?]$", line) and HEAD_WORDS.search(line):
            pref = bool(PREF_HEAD.search(line))
            req = not pref and bool(REQ_HEAD.search(line))
            continue
        if not bullet and len(line) > 100:  # a paragraph ends the list above it
            pref = req = False
        for s in re.split(r"(?<=[.!?;])\s+", re.sub(r"^[\s*-]+", "", line)):
            if s.strip():
                yield s.strip(), pref, req


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DATE = re.compile(rf"\b{MONTH}\.?(?:\s+(\d{{1,2}})(?:st|nd|rd|th)?\b)?(?:,?\s+(20\d\d))?\b|\b(\d{{1,2}})/(\d{{1,2}})/(20\d\d)\b", re.I)
MONTH_OK_BEFORE = re.compile(r"(\b(in|on|of|from|by|early|mid|late|beginning|end|starting|through|until)|[:(])\s*-?\s*$")
RANGE_NEXT = re.compile(rf"\s*(-|–|—|\bto\b|\bthrough\b|\bthru\b)\s*{MONTH}\b", re.I)


def dates_in(text: str, year: int):
    """(position, first day, last day) of each date in the text. A month alone spans the whole month; a bare
    month counts only after a word that puts a date there or at the start of a range ("may" is also a verb)."""
    out = []
    for m in DATE.finditer(text):
        if m.group(4):
            mo, d, yr = int(m.group(4)), int(m.group(5)), int(m.group(6))
        else:
            mo = MONTHS.index(m.group(1)[:3].lower()) + 1
            d, yr = (int(m.group(2)) if m.group(2) else None), int(m.group(3) or year)
            listed = out and m.start() - out[-1][0] <= 24 and re.search(r"(-|–|—|/|\bto|\bthrough|\bthru|\bor|\band)\s*$", text[:m.start()])
            if d is None and not m.group(3) and not (MONTH_OK_BEFORE.search(text[:m.start()]) or listed
                                                      or RANGE_NEXT.match(text, m.end())):
                continue
            if d is None and m.group(1).lower() == "may" and re.match(r"\s+(vary|be|change|depend|start|begin)\b", text[m.end():]):
                continue
        if not 1 <= mo <= 12:
            continue
        last = calendar.monthrange(yr, mo)[1]
        if d is not None and not 1 <= d <= last:
            continue
        out.append((m.start(), dt.date(yr, mo, d or 1), dt.date(yr, mo, d or last)))
    return out


START = re.compile(r"\b(start(s|ing)?|begin(s|ning)?|commenc\w*|first day|report(ing)? date|runs? from|time ?frame|"
                   r"(program|internship|position) (runs|dates?|period)|work (period|dates?)|dates?:|duration:)", re.I)
NOT_START = re.compile(r"\b(appl(y|ied|ying|ications?)|deadline|posted|interview\w*|clos(e|es|ing)|graduat\w*|offers?|"
                       r"decisions?|enroll\w*|semester|classes|coursework|benefits?|fridays?|holidays?)\b", re.I)
ANY_LATER = re.compile(r"\b(as early as|or later|or after|no earlier than|at the earliest)\b", re.I)
HEDGE = re.compile(r"\b(typically|usually|generally|tentative\w*|approximately|around|roughly|flexib\w*|prefer\w*|ideal\w*|"
                   r"may|might|expected|estimated|anticipated|tbd|subject to change|var(y|ies)|depending|negotiable)\b", re.I)


def early_start(s: str, st: dict):
    """'skip' or 'check' when the sentence sets a start before term_window.start, else None. Every start it
    offers has to be early ("May or June" passes a June 10 start); in a range only the first date counts."""
    first = st.get("start")
    word = START.search(s)
    if not first or not word or NOT_START.search(s) or ANY_LATER.search(s):
        return None
    found = [x for x in dates_in(s, first.year) if x[0] >= word.start()]
    if not found:
        return None
    options = [found[0]] + [x for x in found[1:] if re.search(r"(/|\bor|\band)\s*$", s[:x[0]])]
    if any(last >= first for _, _, last in options):
        return None
    rest = s
    for pos, _, _ in reversed(dates_in(s, first.year)):  # "in May" is not the hedge "may"
        rest = rest[:pos] + " " + rest[pos + 3:]
    return "check" if HEDGE.search(rest) else "skip"


TITLE_RANGE = re.compile(rf"\b{MONTH}\.?\s*(20\d\d)?\s*(?:-|–|—|to|through|thru)\s*{MONTH}\.?\s*(20\d\d)?\b", re.I)


def title_early(title: str, st: dict):
    m = TITLE_RANGE.search(title or "")
    if not m or not st.get("start"):
        return None
    a, y1, b, y2 = m.groups()
    year = int(y2 or st["start"].year)
    if not y1 and MONTHS.index(a[:3].lower()) > MONTHS.index(b[:3].lower()):
        y1 = str(year - 1)  # "September - May 2027" starts the year before
    return early_start(f"runs from {a} {y1 or year} to {b} {y2 or year}", st)


NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
LENGTH = re.compile(r"(?<![\d.])\b(\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|twelve)\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?"
                    r"(\+)?\s*-?\s*(months?|weeks?)\b", re.I)
LENGTH_NEED = re.compile(r"\+|\b(at least|minimum|available|availability|commit\w*|must|required?|requires|duration|length|lasts?)\b", re.I)
LENGTH_AFTER_NOT = re.compile(r"\s*(of|ago|after|before|prior|following|notice|old|remaining|left|until|from|post|experience)\b", re.I)
LENGTH_BEFORE_NOT = re.compile(r"\b(within|every|per|last|past|next|first|in the)\s*$", re.I)


def too_long(s: str, st: dict) -> str:
    """'6 months' when the sentence sets a required length longer than the window, else ''."""
    first, last = st.get("start"), st.get("end")
    if not first or not last or not LENGTH_NEED.search(s) or re.search(r"\bgraduat", s, re.I):
        return ""
    for m in LENGTH.finditer(s):
        if LENGTH_AFTER_NOT.match(s, m.end()) or LENGTH_BEFORE_NOT.search(s[:m.start()]):
            continue
        n = NUM.get(m.group(1).lower()) or int(m.group(1))
        months = m.group(3).lower().startswith("mo")
        if n * (30 if months else 7) > (last - first).days + 8:
            return f"{n}{'+' if m.group(2) else ''} {'months' if months else 'weeks'}"
    return ""


GRAD = re.compile(r"\b(PhD|doctoral|doctorate|master'?s|masters|mba|graduate (degree|program|student)s?)\b", re.I)
UNDERGRAD = re.compile(r"\b(bachelor\w*|undergrad\w*|bs|ba|bsc|associate'?s|juniors?|seniors?|sophomores?)\b", re.I)
ENROLLED = re.compile(r"\b(pursuing|enrolled|working towards?|candidates?|students?)\b", re.I)
REQUIRE = re.compile(r"\b(must|required?|requires|requirement|mandatory|only|need(s|ed)? to|eligib\w*|open to)\b", re.I)
MAYBE = re.compile(r"\b(prefer\w*|a plus|plus\b|desir\w*|nice to have|bonus|ideal\w*|encouraged)\b", re.I)
NOT_REQUIRED = re.compile(r"\b(not|no)\b (be )?(required|necessary|needed|a requirement)\b", re.I)
CLEARANCE = re.compile(r"\b(clearance|ts\s?/\s?sci|top secret)\b", re.I)
OBTAIN = re.compile(r"\b(obtain\w*|eligib\w*|able to (get|receive|acquire)|ability to|willing\w*|capable of|pursue|sponsor\w*|"
                    r"may|might|could|qualify for)\b", re.I)
NOW = re.compile(r"\b(active|current|existing|hold\w*|possess\w*|have)\b", re.I)
YEAR_ROUND = re.compile(r"\byear[- ]round\b|\b(during|throughout) the (school|academic) year\b|\b(during|throughout) the "
                        r"(fall|spring) (semester|term)s?\b|\b(based on|around) (your |the )?(school|class) schedules?\b", re.I)
PART_TIME_JOB = re.compile(r"\bpart[- ]?time\b[^.]{0,25}\b(position|role|job|internship|intern|basis|hours|employment)\b"
                           r"|\b(position|role|job|internship|employment type)\b[^.]{0,25}\bpart[- ]?time\b", re.I)
OPTIONAL = re.compile(r"\b(may|might|could|can|option\w*|opportunit\w*|possib\w*|potential\w*|extend\w*|continu\w*|prefer\w*|"
                      r"after the summer|following the summer)\b", re.I)
EEO = re.compile(r"\b(without regard|regardless of|discriminat\w*|equal (employment )?opportunity|protected veteran|"
                 r"affirmative action)\b", re.I)
CITIZEN = re.compile(r"\b(us|united states|american) citizen(ship|s)?\b", re.I)
OR_AUTH = re.compile(r"\b(permanent residen\w*|green card|authori[sz]ed to work|work authori[sz]ation)\b", re.I)
NO_SPONSOR = re.compile(r"\b(not|unable to|cannot|won'?t|will not|does not|do not)\b[^.]{0,40}\bsponsor", re.I)


def status(prefs: dict, standing: dict) -> dict:
    """What the screen needs from the two profile files."""
    def date(v):
        try:
            return dt.date.fromisoformat(str(v)[:10])
        except ValueError:
            return None

    def yes(v):
        if isinstance(v, bool):
            return v
        v = str(v or "").strip().lower()
        return True if v in ("yes", "y", "true") else False if v in ("no", "n", "false") else None

    tw = prefs.get("term_window") or {}
    wa = standing.get("work_authorization") or {}
    edu = [e for e in standing.get("education") or [] if isinstance(e, dict)]
    cur = next((e for e in edu if yes(e.get("currently_enrolled"))), edu[0] if edu else {})
    degree = str(cur.get("degree") or "")
    return {"start": date(tw.get("start") or wa.get("available_from")),
            "end": date(tw.get("end") or wa.get("available_until")),
            "undergrad": bool(re.search(r"bachelor|associate|\bb\.?s\b|\bb\.?a\b", degree, re.I)),
            "citizen": yes(wa.get("us_citizen")), "sponsor": yes(wa.get("needs_sponsorship_now_or_future"))}


def screen(title: str, text: str, st: dict):
    """('skip' | 'check' | 'ok', quoted reasons)."""
    hits = []
    t = undotted(title or "")
    if st.get("undergrad") and GRAD.search(t) and not UNDERGRAD.search(t):
        hits.append(("skip", "graduate-only role", t))
    v = title_early(t, st)
    if v:
        hits.append((v, "starts before the term window", t))
    if re.search(r"\bpart[- ]?time\b|\byear[- ]round\b", t, re.I):
        hits.append(("skip", "part-time or year-round", t))
    for s, pref, req in sentences(text):
        if EEO.search(s):
            continue
        before = len(hits)
        needed = (REQUIRE.search(s) or req) and not NOT_REQUIRED.search(s)
        soft = MAYBE.search(s) or pref
        v = early_start(s, st)
        if v:
            hits.append((v, "starts before the term window", s))
        n = too_long(s, st)
        if n:
            hits.append(("check" if soft or HEDGE.search(s) else "skip", f"lasts {n}, longer than the term window", s))
        if st.get("undergrad") and GRAD.search(s) and ENROLLED.search(s) and not UNDERGRAD.search(s) and not soft:
            sure = needed or re.match(r"(currently |actively )?(pursuing|enrolled)\b", s, re.I)
            hits.append(("skip" if sure else "check", "graduate students only", s))
        if CLEARANCE.search(s) and not NOT_REQUIRED.search(s) and not OBTAIN.search(s) and not soft:
            if needed and (NOW.search(s) or re.search(r"\bclearance (is )?required\b", s, re.I)):
                hits.append(("skip", "active clearance required", s))
            elif needed:
                hits.append(("check", "clearance", s))
        if (YEAR_ROUND.search(s) or PART_TIME_JOB.search(s)) and not OPTIONAL.search(s):
            flexible = re.search(r"\b(summer|full[- ]time|flexib\w*)\b", s, re.I)
            hits.append(("check" if flexible else "skip", "part-time or school-year work", s))
        if st.get("citizen") is not True and CITIZEN.search(s) and needed and not OR_AUTH.search(s) and not soft:
            hits.append(("skip" if st.get("citizen") is False else "check", "US citizenship required", s))
        if st.get("sponsor") and NO_SPONSOR.search(s):
            hits.append(("skip", "no visa sponsorship", s))
        if pref:  # under a Preferred heading nothing plainly rules the user out
            hits[before:] = [("check",) + h[1:] for h in hits[before:]]
    if not hits:
        return "ok", []
    why = []
    for v, rule, s in sorted(hits, key=lambda h: h[0] != "skip"):
        line = f'{rule}: "{s[:200]}"'
        if line not in why:
            why.append(line)
    return ("skip" if any(h[0] == "skip" for h in hits) else "check"), why[:4]


# ---- fetching ----

def read(site: str, ids: dict, url: str):
    """Parsed posting dict, or None when the page has no job data. Network errors propagate."""
    if site == "greenhouse" and ids.get("board"):
        api = f"https://boards-api.greenhouse.io/v1/boards/{ids['board']}/jobs/{ids['id']}?questions=true&pay_transparency=true"
        return greenhouse(json.loads(get(api)))
    if site == "ashby":
        org = urllib.parse.quote(ids["org"], safe="")
        board = json.loads(get(f"https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true"))
        return ashby(board, ids["id"], ids["org"])
    if site == "lever":
        return lever(json.loads(get(f"https://{ids['api']}/v0/postings/{ids['company']}/{ids['id']}")), ids["company"])
    if site == "smartrecruiters":
        return smartrecruiters(json.loads(get(f"https://api.smartrecruiters.com/v1/companies/{ids['company']}/postings/{ids['id']}")))
    j = json_ld_posting(get(url, "text/html,application/xhtml+xml"))
    p = j and from_json_ld(j, url)
    if p and ids.get("id") and not p["req_id"]:
        p["req_id"] = ids["id"]  # a company page with ?gh_jid=
    return p


def default_key(site: str, ids: dict, url: str) -> str:
    if ids.get("id"):
        return f"{site}-{ids.get('board') or ids.get('org') or ids.get('company') or 'job'}-{ids['id']}"
    u = urllib.parse.urlparse(url)
    return (u.netloc + u.path).strip("/")


def posting(url: str, key: str, out_dir: Path, st: dict) -> dict:
    site, ids = route(url)
    key = key or default_key(site, ids, url)
    rec = {"url": url, "key": key, "ok": False, "need_browser": False, "error": "", "site": site, "req_id": "",
           "title": "", "company": "", "location": "", "work_mode": "", "pay_text": "", "employer_published": "",
           "term_text": "", "genai_restricted": False, "genai_quote": "", "questions": [], "jd_path": "",
           "screen": "", "screen_why": []}
    if site == "linkedin":
        return {**rec, "need_browser": True, "error": "linkedin"}
    try:
        p = read(site, ids, url)
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        code = getattr(e, "code", None)
        return {**rec, "need_browser": True, "error": f"HTTP {code}" if code else f"{type(e).__name__}: {e}"[:200]}
    if not p:
        why = "not on the public job board" if site == "ashby" else "no JobPosting data on the page"
        return {**rec, "need_browser": True, "error": why}
    text = p.pop("description")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("._")[:120] + ".txt")
    path.write_text(text + "\n", encoding="utf-8")
    quote = genai_rule(text)
    verdict, why = screen(p["title"], text, st)
    return {**rec, **p, "ok": True, "term_text": term_text(p["title"], text), "genai_restricted": bool(quote),
            "genai_quote": quote, "jd_path": str(path), "screen": verdict, "screen_why": why}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--standing")
    ap.add_argument("--prefs")
    ap.add_argument("--key", action="append", default=[])
    a = ap.parse_args(argv)
    if a.key and len(a.key) != len(a.urls):
        print(json.dumps({"error": f"{len(a.key)} --key values for {len(a.urls)} URLs"}))
        return 1
    try:
        st = status(prefs_yaml.load(a.prefs) if a.prefs else {}, prefs_yaml.load(a.standing) if a.standing else {})
    except (OSError, ValueError) as e:
        print(json.dumps({"error": f"cannot read profile: {e}"}))
        return 1
    keys = a.key or [""] * len(a.urls)
    out = [posting(u, k, Path(a.out_dir).expanduser(), st) for u, k in zip(a.urls, keys)]
    print(json.dumps({"postings": out}, indent=1))
    return 0 if all(p["ok"] for p in out) else 2


if __name__ == "__main__":
    sys.exit(main())
