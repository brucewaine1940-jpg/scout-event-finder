"""Registration deadlines: finds "register by" dates so the site can warn "Register by Wed, Dec 16 - 6 days left".

Runs after every source has added its events (before build_weekend.py and build_feeds.py). For each event it reads
the fullest text we have (the cached scoutingevent.com page text, else the event description) and looks for phrases
like "Registration Closes: 12-11-2026 11:59 PM", "Registration deadline: November 8", "register by Dec 1".
Sources that give the deadline directly (Eventbrite ticket sales end, form submissions) set it themselves and are
left alone. Hand-entered deadlines (from a flyer) go in data/deadlines.json as {"event id or link": "YYYY-MM-DD"}
or "YYYY-MM-DDTHH:MM"; those always win.

Each event gets "regBy": "YYYY-MM-DDTHH:MM" in local time (11:59 PM when no time is given).
"""
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVENTS = os.path.join(ROOT, "docs", "data", "events.json")
DETAILS = os.path.join(ROOT, "data", "details_cache.json")
OVERRIDES = os.path.join(ROOT, "data", "deadlines.json")

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
# a phrase that says registration ends, then (within ~90 characters, no full stop between) a date
KEY = re.compile(
    r"(?:registration\s*(?:closes|closing|deadline|ends|is due|due|cut-?off)|(?:register|sign[- ]?up|rsvp|registrations? (?:must|should) be (?:in|received|submitted))\s*(?:no later than|by|before)"
    r"|deadline\s*(?:to|for)\s*(?:register|registration|sign[- ]?up)|last day to (?:register|sign up)|registration deadline)",
    re.I)
NUM = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{2,4}))?\b")
NAMED = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?", re.I)
TIME = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?\s*m\b", re.I)


def load(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return d


SESSION_START = re.compile(r"(\d\d)-(\d\d)-(\d{4}) \d{1,2}:\d\d [AP]M [A-Z]{1,4}T? to\n")


def find_deadline(text, start):
    """'Registration closes' date in text for the session starting at start (naive datetime), or None.
    scoutingevent.com pages list each session with its own "Registration Closes:" line, so a close date that follows
    a different session's start date is skipped; otherwise the latest sensible date wins."""
    text = (text or "").replace("&nbsp", " ").replace("\xa0", " ")
    best = None
    sessions = [(m.end(), datetime(int(m.group(3)), int(m.group(1)), int(m.group(2))).date()) for m in SESSION_START.finditer(text)]
    for k in KEY.finditer(text):
        owner = [d for pos, d in sessions if pos <= k.start()]
        if owner and len(sessions) > 1 and owner[-1] != start.date():
            continue
        before = text[max(0, k.start() - 12):k.start()].lower()
        if "late" in before or "early" in before:  # "late registration closes", "early registration deadline" = price breaks
            continue
        win = text[k.end():k.end() + 90]
        stop = re.search(r"(?<!\d)\.(?!\d)|\bopens?\b", win, re.I)  # don't run into the next sentence or "opens"
        if stop:
            win = win[:stop.start()]
        m, y, d = None, None, None
        a, b = NUM.search(win), NAMED.search(win)
        hit = min([x for x in (a, b) if x], key=lambda x: x.start(), default=None)
        if not hit:
            continue
        if hit is a:
            m, d, y = int(a.group(1)), int(a.group(2)), a.group(3)
        else:
            m, d, y = MONTHS[b.group(1).lower()[:3]], int(b.group(2)), b.group(3)
        if y:
            y = int(y) + (2000 if len(y) == 2 else 0)
        try:
            day = datetime(y or start.year, m, d)
        except ValueError:
            continue
        if not y and day > start + timedelta(days=1):  # "closes Dec 10" for a January event means last December
            day = day.replace(year=start.year - 1)
        t = TIME.search(win[hit.end():hit.end() + 25])
        if t:
            h = int(t.group(1)) % 12 + (12 if t.group(3).lower() == "p" else 0)
            day = day.replace(hour=h, minute=int(t.group(2) or 0))
        else:
            day = day.replace(hour=23, minute=59)
        # must fall before the event starts (a day of slack for same-day walk-up cutoffs) and not absurdly early
        if not (start - timedelta(days=400) <= day <= start + timedelta(days=1)):
            continue
        if best is None or day > best:
            best = day
    return best


def main():
    data = load(EVENTS, None)
    if not data:
        print("  deadlines: events.json missing")
        return
    details = load(DETAILS, {})
    # council calendars (Orange County, GLAAC...) often link to scoutingevent.com pages we haven't read yet:
    # read those pages too (a capped number per night), so their "Registration Closes" dates are found
    todo = sorted({urlparse(e["url"]).path for e in data["events"] if "scoutingevent.com" in e.get("url", "")
                   and not e.get("regBy") and urlparse(e["url"]).path not in details and re.match(r"^/\d{3}-", urlparse(e["url"]).path)})
    fetched = 0
    if todo and os.environ.get("NO_FETCH") != "1":
        try:
            import scrape_global
            for path in todo[:int(os.environ.get("MAX_DEADLINE_FETCHES", "150"))]:
                d = scrape_global.detail(path)
                if d:
                    details[path] = d
                    fetched += 1
            json.dump(details, open(DETAILS, "w"))
        except Exception as ex:  # noqa: BLE001
            print(f"  ! deadlines: couldn't read event pages: {ex}")
    over = load(OVERRIDES, {})
    found = kept = manual = 0
    for e in data["events"]:
        hand = over.get(e["id"]) or over.get(e.get("url", ""))
        if hand:
            e["regBy"] = hand if "T" in hand else hand + "T23:59"
            manual += 1
            continue
        if e.get("regBy"):  # set by its own source (Eventbrite ticket sales end, form submission)
            kept += 1
            continue
        try:
            start = datetime.fromisoformat(e["start"])
        except (KeyError, ValueError):
            continue
        text = e.get("desc") or ""
        if "scoutingevent.com" in e.get("url", ""):
            text = (details.get(urlparse(e["url"]).path) or {}).get("desc") or text
        d = find_deadline(text, start)
        if d:
            e["regBy"] = d.strftime("%Y-%m-%dT%H:%M")
            found += 1
    json.dump(data, open(EVENTS, "w"), separators=(",", ":"), ensure_ascii=False)
    print(f"  deadlines: read {fetched} more event pages; {found} found in event text, {kept} from their source, {manual} entered by hand "
          f"({found + kept + manual} of {len(data['events'])} events)")


if __name__ == "__main__":
    main()
