#!/usr/bin/env python3
"""Job-portal credentials in the OS keychain, for the portal-auth skill.

Passwords live only in the OS credential store through the `keyring` package
(macOS Keychain, Windows Credential Manager, Secret Service on Linux). They
are never written to files, never printed, and never passed on the command
line. The agent fills a form with `type`, which sends the secret straight to
the box over Chrome DevTools, so it never enters the chat or logs. `copy` puts
a password on the clipboard (cleared after a few seconds) for the user.

A non-secret index at <workspace>/state/portals.json records which domains
have an entry, the email used, and dates.

Commands:
  has DOMAIN                     exit 0 if an entry exists
  email DOMAIN                   print the stored email (not secret)
  new DOMAIN --email E [--length 20] [--no-symbols]
                                 generate a strong password, store it, print nothing secret
  copy DOMAIN [--clear-after 20] put the password on the clipboard, clear it later
  type DOMAIN --field password|email|answer:N --selector CSS --tab URL_FRAGMENT [--port 9333]
                                 type into the one tab whose URL has the fragment; its https
                                 host must be DOMAIN or a subdomain of it
  new-answers DOMAIN [--count 3] [--replace]
                                 store random security-question answers, print nothing secret
  list                           print the index
  known DOMAIN [--tracker CSV]   exit 0 and print {"known": true, "source", "has_password"} when
                                 the host has a keychain entry, an index entry, or a tracker row
                                 whose link has that host; else exit 1 with {"known": false}

Install: pip install keyring
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

SERVICE_PREFIX = "job-agent:"
ANSWERS_PREFIX = "job-agent-answers:"
SYMBOLS = "!#%+-=?@_"


def workspace() -> Path:
    return Path(os.environ.get("JOB_AGENT_HOME", Path.home() / ".job-agent")).expanduser()


def index_path() -> Path:
    return workspace() / "state" / "portals.json"


def normalize_domain(value: str) -> str:
    """Accept a URL or a host. Workday tenants keep their full host."""
    host = urlparse(value).hostname if "://" in value else value.split("/")[0]
    host = (host or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or " " in host:
        raise ValueError(f"not a domain: {value!r}")
    return host


def generate_password(length: int = 20, symbols: bool = True) -> str:
    """At least one lower, upper, digit (and symbol) for portal rules."""
    if length < 12:
        raise ValueError("length must be at least 12")
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits]
    if symbols:
        pools.append(SYMBOLS)
    alphabet = "".join(pools)
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(c in pool for c in pw) for pool in pools):
            return pw


def _keyring():
    try:
        import keyring  # type: ignore
    except ImportError:
        print("The keyring package is required: pip install keyring", file=sys.stderr)
        raise SystemExit(3)
    return keyring


def load_index() -> dict:
    p = index_path()
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def save_index(data: dict) -> None:
    p = index_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def store(domain: str, email: str, password: str, kr=None) -> None:
    kr = kr or _keyring()
    kr.set_password(SERVICE_PREFIX + domain, email, password)
    data = load_index()
    entry = data.get(domain, {"created": dt.date.today().isoformat()})
    entry.update({"email": email, "updated": dt.date.today().isoformat()})
    data[domain] = entry
    save_index(data)


def lookup(domain: str, kr=None) -> tuple[str, str] | None:
    kr = kr or _keyring()
    email = load_index().get(domain, {}).get("email")
    if not email:
        return None
    pw = kr.get_password(SERVICE_PREFIX + domain, email)
    return (email, pw) if pw else None


def known(domain: str, tracker: str | None = None, kr=None) -> dict:
    """Is this host one where the user already has an account? Never returns a password."""
    entry = load_index().get(domain)
    if entry:
        has_pw = False
        if kr is None:
            try:
                import keyring as kr  # type: ignore
            except ImportError:
                kr = None
        if kr is not None and entry.get("email"):
            try:
                has_pw = bool(kr.get_password(SERVICE_PREFIX + domain, entry["email"]))
            except Exception:  # no usable keyring backend: treat as no password
                has_pw = False
        return {"known": True, "source": "keychain" if has_pw else "index", "has_password": has_pw}
    if tracker and Path(tracker).exists():
        with open(tracker, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                try:
                    if normalize_domain((row.get("link") or "").strip()) == domain:
                        return {"known": True, "source": "tracker", "has_password": False}
                except ValueError:
                    continue
    return {"known": False}


def clipboard_commands() -> tuple[list[str], list[str]] | None:
    """(copy command reading stdin, clear command) for this OS."""
    if sys.platform == "darwin":
        return ["pbcopy"], ["pbcopy"]
    if sys.platform == "win32":
        ps = ["powershell", "-NoProfile", "-Command"]
        return ps + ["$input | Set-Clipboard"], ps + ["Set-Clipboard -Value ' '"]
    for tool, args in (("wl-copy", []), ("xclip", ["-selection", "clipboard"]), ("xsel", ["--clipboard", "--input"])):
        if shutil.which(tool):
            return [tool, *args], [tool, *args]
    return None


def copy_to_clipboard(secret: str, clear_after: int) -> None:
    cmds = clipboard_commands()
    if cmds is None:
        raise RuntimeError("no clipboard tool found (pbcopy, Set-Clipboard, wl-copy, xclip or xsel)")
    copy, clear = cmds
    subprocess.run(copy, input=secret, text=True, check=True)
    # Clear later in a detached process so the agent is not blocked.
    sleeper = [sys.executable, "-c", f"import time,subprocess;time.sleep({int(clear_after)});"
               f"subprocess.run({clear!r},input='',text=True)"]
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(sleeper, **kwargs)


def new_answers(domain: str, count: int = 3, replace: bool = False, kr=None) -> int:
    """Random security-question answers 1..count. Returns how many were written."""
    kr = kr or _keyring()
    written = 0
    for i in range(1, count + 1):
        if replace or not kr.get_password(ANSWERS_PREFIX + domain, str(i)):
            answer = "".join(secrets.choice(string.ascii_lowercase) for _ in range(12))
            kr.set_password(ANSWERS_PREFIX + domain, str(i), answer)
            written += 1
    return written


class Refused(Exception):
    """Messages are fixed text plus domain and host names, never a secret."""


INPUT_TYPES = {"password": ["password"], "email": ["email", "text"], "answer": ["text", "password"]}

# Finds the one visible match through open shadow roots and same-origin frames, focuses and selects it.
FIND_JS = """((sel, types) => {
  const hits = [], cross = [];
  const shown = el => el.getClientRects().length > 0 &&
    el.ownerDocument.defaultView.getComputedStyle(el).visibility !== 'hidden';
  const walk = root => {
    for (const el of root.querySelectorAll(sel)) if (shown(el)) hits.push(el);
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if ((el.tagName === 'IFRAME' || el.tagName === 'FRAME') && shown(el)) {
        if (el.contentDocument) walk(el.contentDocument); else cross.push(el.src);
      }
    }
  };
  delete window.__jaBox;
  walk(document);
  const el = hits[0];
  const ok = hits.length === 1 && el.tagName === 'INPUT' && types.includes(el.type) && !el.disabled && !el.readOnly;
  if (ok) { window.__jaBox = el; el.focus(); el.select(); }
  return {count: hits.length, ok: ok, cross: cross};
})"""

CHECK_JS = """(() => {
  let a = document.activeElement;
  for (;;) {
    const next = a && ((a.shadowRoot && a.shadowRoot.activeElement) ||
      (a.contentDocument && a.contentDocument.activeElement));
    if (!next) break;
    a = next;
  }
  const box = window.__jaBox;
  return {href: location.href, focused: !!box && a === box, type: box ? box.type : ''};
})()"""

LENGTH_JS = "(() => { const n = window.__jaBox ? window.__jaBox.value.length : -1; delete window.__jaBox; return n; })()"


def host_allowed(url: str, domain: str) -> bool:
    """https only, and the credential's host or a subdomain of it (never a sibling)."""
    u = urlparse(url)
    host = (u.hostname or "").rstrip(".")
    return u.scheme == "https" and (host == domain or host.endswith("." + domain))


def _secret_for(domain: str, field: str, kr=None) -> str:
    if field == "email":
        value = load_index().get(domain, {}).get("email")
    elif field == "password":
        value = (lookup(domain, kr) or (None, None))[1]
    else:
        value = (kr or _keyring()).get_password(ANSWERS_PREFIX + domain, field.split(":")[1])
    if not value:
        raise Refused(f"no stored {field} for {domain}")
    return value


def type_secret(domain: str, field: str, selector: str, fragment: str, port: int = 9333, kr=None, cdp=None) -> None:
    if not re.fullmatch(r"password|email|answer:[1-9][0-9]*", field):
        raise Refused("--field must be password, email or answer:N")
    if cdp is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "job-setup" / "scripts"))
        import cdp
    tabs = [t for t in cdp.pages(port) if t.get("type") == "page" and fragment in t.get("url", "")]
    if not fragment or len(tabs) != 1:
        raise Refused(f"need exactly one tab whose URL contains the --tab fragment, found {len(tabs)}")

    def check_host(url: str) -> None:
        if not host_allowed(url, domain):
            raise Refused(f"refused: the tab is on {urlparse(url).hostname!r}, not https on {domain}")

    check_host(tabs[0]["url"])
    kind = field.split(":")[0]
    secret = _secret_for(domain, field, kr)
    with cdp.Page(tabs[0]["webSocketDebuggerUrl"]) as page:
        page.send("Emulation.setFocusEmulationEnabled", {"enabled": True})  # the tab may be in the background
        found = page.evaluate(f"{FIND_JS}({json.dumps(selector)}, {json.dumps(INPUT_TYPES[kind])})")
        if found["count"] == 0 and found["cross"]:
            hosts = ", ".join(sorted({urlparse(src).hostname or "unknown" for src in found["cross"]}))
            raise Refused(f"no box found; it may be in a cross-origin frame ({hosts}), which cannot be typed into")
        if found["count"] != 1:
            raise Refused(f"need exactly one visible match for the selector, found {found['count']}")
        if not found["ok"]:
            raise Refused(f"the match is not an editable input of type {' or '.join(INPUT_TYPES[kind])}")
        state = page.evaluate(CHECK_JS)  # again, immediately before typing
        check_host(state["href"])
        if not state["focused"] or state["type"] not in INPUT_TYPES[kind]:
            raise Refused("the box lost focus or changed before typing")
        page.send("Input.insertText", {"text": secret})
        if page.evaluate(LENGTH_JS) != len(secret):
            raise Refused("typed, but the box does not hold the whole value (length limit or page script)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("has", "email"):
        sub.add_parser(name).add_argument("domain")
    p_new = sub.add_parser("new")
    p_new.add_argument("domain")
    p_new.add_argument("--email", required=True)
    p_new.add_argument("--length", type=int, default=20)
    p_new.add_argument("--no-symbols", action="store_true")
    p_copy = sub.add_parser("copy")
    p_copy.add_argument("domain")
    p_copy.add_argument("--clear-after", type=int, default=20)
    p_type = sub.add_parser("type")
    p_type.add_argument("domain")
    p_type.add_argument("--field", required=True, help="password, email or answer:N")
    p_type.add_argument("--selector", required=True)
    p_type.add_argument("--tab", required=True, help="part of the tab's URL")
    p_type.add_argument("--port", type=int, default=9333)
    p_ans = sub.add_parser("new-answers")
    p_ans.add_argument("domain")
    p_ans.add_argument("--count", type=int, default=3)
    p_ans.add_argument("--replace", action="store_true")
    sub.add_parser("list")
    p_known = sub.add_parser("known")
    p_known.add_argument("domain")
    p_known.add_argument("--tracker", help="tracker CSV; a row whose link has this host counts")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        print(json.dumps(load_index(), indent=2, sort_keys=True))
        return 0

    domain = normalize_domain(args.domain)
    if args.cmd == "type":
        try:
            type_secret(domain, args.field, args.selector, args.tab, args.port)
        except Refused as exc:
            print(exc, file=sys.stderr)
            return 1
        except Exception as exc:  # browser or keychain errors can echo what was sent: name only
            print(f"type failed ({type(exc).__name__}; details withheld)", file=sys.stderr)
            return 1
        print(f"typed {args.field} for {domain} (not shown)")
        return 0
    if args.cmd == "new-answers":
        written = new_answers(domain, args.count, args.replace)
        print(f"{written} new answers stored for {domain}, {args.count - written} existing kept (not shown)")
        return 0
    if args.cmd == "known":
        result = known(domain, args.tracker)
        print(json.dumps(result))
        return 0 if result["known"] else 1
    if args.cmd == "has":
        return 0 if lookup(domain) else 1
    if args.cmd == "email":
        found = lookup(domain)
        if not found:
            return 1
        print(found[0])
        return 0
    if args.cmd == "new":
        store(domain, args.email, generate_password(args.length, not args.no_symbols))
        print(f"stored a new password for {domain} (not shown)")
        return 0
    if args.cmd == "copy":
        found = lookup(domain)
        if not found:
            print(f"no entry for {domain}", file=sys.stderr)
            return 1
        copy_to_clipboard(found[1], args.clear_after)
        print(f"password for {domain} is on the clipboard for {args.clear_after}s; paste it into the focused field")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
