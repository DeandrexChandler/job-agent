#!/usr/bin/env python3
"""The apply queue: jobs that passed the gate and are waiting, filled or parked.

state/queue.json is {"entries": [...], "removed": [...]}. An older plain
list of queue items is read as entries in state QUEUED.

Entry states:
  QUEUED          passed the gate, not filled yet
  IN PROGRESS[: <tab url>]  a night `one` run opened it; the next `one` finishes it first
  WAIT-REFERRAL   a referral ask is pending; do not fill until it resolves
  FILLED          filled to the final control; waiting for the user to submit
  NEEDS YOU: <r>  parked for the user (sign-in, captcha, ...); tab left open
  DROPPED: <r>    the user or the gate dropped it; never re-added

Rules:
  - Dedupe by company plus req ID (company plus title plus link without a
    req ID), never company alone. A different req at the same company is a
    different entry.
  - An entry leaves the queue only with a receipt (`remove --receipt <id>`),
    and it moves to "removed" with that receipt. Nothing else deletes it.
  - A DROPPED entry stays in the file so the gate never adds it again.
  - `next --limit N` gives up to N entries for this run; the rest wait.
    Order: IN PROGRESS first, then QUEUED jobs on sites with no account wall
    (Greenhouse, Lever, Ashby, SmartRecruiters) or with a known account
    (`account_known: true` on the entry, or its apply_url host passed as
    --known-host), then the other QUEUED jobs. Inside each group: best fit,
    then match score, then queue order.

  apply_queue.py --queue state/queue.json list [--state QUEUED]
  apply_queue.py --queue state/queue.json next --limit 10 [--known-host jobs.example.com]...
  apply_queue.py --queue state/queue.json set --company C --req-id R --state "FILLED" [--note TEXT]
  apply_queue.py --queue state/queue.json remove --company C --req-id R --receipt <message id>
  apply_queue.py --queue state/queue.json add --json '{"company": ..., "title": ..., "req_id": ...}'
Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "tracker" / "scripts"))

import tracker_csv  # noqa: E402

QUEUED = "QUEUED"
IN_PROGRESS = "IN PROGRESS"
WAIT_REFERRAL = "WAIT-REFERRAL"
FILLED = "FILLED"
NEEDS_YOU = "NEEDS YOU"
DROPPED = "DROPPED"
NO_WALL_SITES = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com")


def empty() -> dict:
    return {"entries": [], "removed": []}


def load(path: Path) -> dict:
    if not path or not path.exists():
        return empty()
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    if isinstance(data, list):  # older shape: a plain list of queue items
        data = {"entries": [dict(e, state=e.get("state") or QUEUED) for e in data], "removed": []}
    data.setdefault("entries", [])
    data.setdefault("removed", [])
    return data


def save(path: Path, queue: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(queue, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def key(entry: dict) -> tuple:
    company = tracker_csv.norm_company(entry.get("company", ""))
    req = tracker_csv.norm_text(entry.get("req_id", ""))
    if req:
        return (company, "req:" + req)
    return (company, "title:" + tracker_csv.norm_text(entry.get("title", "")), tracker_csv.norm_text(entry.get("link", "")))


def find(queue: dict, ident: dict, include_removed: bool = False) -> dict | None:
    k = key(ident)
    for e in queue["entries"] + (queue["removed"] if include_removed else []):
        if key(e) == k:
            return e
    return None


def check_state(state: str) -> str:
    if state in (QUEUED, WAIT_REFERRAL, FILLED, IN_PROGRESS):
        return state
    for prefix in (NEEDS_YOU, DROPPED):
        if state.startswith(prefix + ": ") and state[len(prefix) + 2:].strip():
            return state
    if state.startswith(IN_PROGRESS + ": ") and state[len(IN_PROGRESS) + 2:].strip():
        return state
    raise ValueError(f"state must be {QUEUED}, {WAIT_REFERRAL}, {FILLED}, {IN_PROGRESS}[: <tab url>], '{NEEDS_YOU}: <reason>' or "
                     f"'{DROPPED}: <reason>', got {state!r}")


def _now(now: dt.datetime | None) -> str:
    return (now or dt.datetime.now(dt.timezone.utc)).replace(microsecond=0).isoformat()


def add(queue: dict, entry: dict, now: dt.datetime | None = None) -> tuple[dict, bool]:
    """Add an entry unless the same req is already there (in any state, dropped included)."""
    existing = find(queue, entry)
    if existing is not None:
        return existing, False
    e = dict(entry)
    e["state"] = check_state(e.get("state") or QUEUED)
    e.setdefault("added_at", _now(now))
    queue["entries"].append(e)
    return e, True


def set_state(queue: dict, ident: dict, state: str, note: str = "", now: dt.datetime | None = None) -> dict | None:
    e = find(queue, ident)
    if e is None:
        return None
    e["state"] = check_state(state)
    e["updated_at"] = _now(now)
    if note:
        e["notes"] = (e.get("notes", "") + " | " if e.get("notes") else "") + note
    return e


def remove(queue: dict, ident: dict, receipt: str, now: dt.datetime | None = None) -> dict | None:
    """Move an entry to `removed`. Only a receipt (message ID or confirmation number) may do this."""
    if not (receipt or "").strip():
        raise ValueError("an entry leaves the queue only with a receipt: pass the message ID or confirmation number")
    e = find(queue, ident)
    if e is None:
        return None
    queue["entries"].remove(e)
    e = dict(e, receipt=receipt, removed_at=_now(now))
    queue["removed"].append(e)
    return e


def host(entry: dict) -> str:
    return (urlparse(entry.get("apply_url") or entry.get("link") or "").hostname or "").lower()


def _on(h: str, site: str) -> bool:
    return h == site or h.endswith("." + site)


def easy(entry: dict, known_hosts=()) -> bool:
    """No account wall (Greenhouse, Lever, Ashby, SmartRecruiters) or an account the user already has."""
    h = host(entry)
    if entry.get("account_known") is True or any(_on(h, s) for s in NO_WALL_SITES):
        return True
    return bool(h) and any(_on(h, k.lower().strip()) for k in known_hosts if k.strip())


def next_batch(queue: dict, limit: int, known_hosts=()) -> list[dict]:
    """IN PROGRESS first, then easy QUEUED, then other QUEUED; inside each: fit, match score, queue order."""
    def group(e):
        if (e.get("state") or "").startswith(IN_PROGRESS):
            return 0
        return 1 if easy(e, known_hosts) else 2
    todo = [e for e in queue["entries"] if e.get("state") == QUEUED or (e.get("state") or "").startswith(IN_PROGRESS)]
    todo.sort(key=lambda e: (group(e), -float(e.get("fit") or 0), -float(e.get("match_score") or 0)))
    return todo[:max(limit, 0)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queue", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--state")
    p = sub.add_parser("next")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--known-host", action="append", default=[])
    for name in ("set", "remove"):
        p = sub.add_parser(name)
        p.add_argument("--company", required=True)
        p.add_argument("--req-id", default="")
        p.add_argument("--title", default="")
        p.add_argument("--link", default="")
        if name == "set":
            p.add_argument("--state", required=True)
            p.add_argument("--note", default="")
        else:
            p.add_argument("--receipt", required=True)
    p = sub.add_parser("add")
    p.add_argument("--json", required=True)
    args = ap.parse_args(argv)

    path = Path(args.queue).expanduser()
    queue = load(path)
    try:
        if args.cmd == "list":
            items = [e for e in queue["entries"] if not args.state or e["state"].startswith(args.state)]
            print(json.dumps(items, indent=1))
            return 0
        if args.cmd == "next":
            print(json.dumps(next_batch(queue, args.limit, args.known_host), indent=1))
            return 0
        if args.cmd == "add":
            e, created = add(queue, json.loads(args.json))
            if created:
                save(path, queue)
            print(json.dumps({"created": created, "entry": e}))
            return 0
        ident = {"company": args.company, "req_id": args.req_id, "title": args.title, "link": args.link}
        e = set_state(queue, ident, args.state, args.note) if args.cmd == "set" else remove(queue, ident, args.receipt)
        if e is None:
            print(json.dumps({"error": "no matching queue entry"}))
            return 2
        save(path, queue)
        print(json.dumps({"ok": True, "entry": e}))
        return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
