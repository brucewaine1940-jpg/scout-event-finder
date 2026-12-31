"""Merit badge provider directory (museums, businesses, online academies...) from data/providers.json.

Nightly, for every provider:
  * reads its web page, notes when the page last changed, and pulls out any upcoming dates it mentions
  * turns recurring schedules ("4th Saturday of the month") into dated events
  * optionally ("auto_events") turns dates found on the page into events
Writes docs/data/providers.json for the website's Providers tab and adds the events to events.json.
To add a provider, copy an entry in data/providers.json - no code changes needed.

  python providers.py --public   reads data/public_programs.json instead: public (non-Scout) programs such as
                                 star parties, kids' workshops and trail work days. Their dates go to
                                 docs/data/public_events.json for the weekend pages, never into events.json.
"""
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from dateutil.rrule import rrulestr

sys.path.insert(0, os.path.dirname(__file__))
from tagging import tag  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "providers.json")
WATCH = os.path.join(ROOT, "data", "provider_watch.json")
SEEN = os.path.join(ROOT, "data", "first_seen.json")
ZIPS = os.path.join(ROOT, "docs", "data", "zips.json")
EVENTS = os.path.join(ROOT, "docs", "data", "events.json")
OUT = os.path.join(ROOT, "docs", "data", "providers.json")
PUBLIC = "--public" in sys.argv
if PUBLIC:
    SRC = os.path.join(ROOT, "data", "public_programs.json")
    EVENTS = os.path.join(ROOT, "docs", "data", "public_events.json")
HDR = {"User-Agent": "ScoutEventFinder/1.0 (volunteer Scout leader project; nightly, rate-limited)"}
LA = ZoneInfo("America/Los_Angeles")

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
DATE_RX = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
    r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(20\d\d))?", re.I)
LIST_GAP = re.compile(r"^[\s,;&/]*(?:(?:or|and)\s+)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s*)?$", re.I)
NUM_RX = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d\d|\d\d)\b")


def find_dates(text, today):
    """Upcoming dates written on a page, e.g. 'Saturdays Feb 13, Mar 27, or Sept 11, 2027'."""
    found = set()
    matches = list(DATE_RX.finditer(text))
    for i, m in enumerate(matches):
        month, day, year = MONTHS[m.group(1)[:3].lower()], int(m.group(2)), m.group(3)
        if not year:
            # a list like "Feb 13, Mar 27, or Sept 11, 2027" shares the year written at its end
            prev = m
            for nxt in matches[i + 1:i + 12]:
                if not LIST_GAP.match(text[prev.end():nxt.start()]):
                    break
                if nxt.group(3):
                    year = nxt.group(3)
                    break
                prev = nxt
        try:
            if year:
                d = date(int(year), month, day)
            else:
                d = date(today.year, month, day)
                if d < today:
                    d = date(today.year + 1, month, day)
        except ValueError:
            continue
        found.add(d)
    for m in NUM_RX.finditer(text):
        y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            found.add(date(y, int(m.group(1)), int(m.group(2))))
        except ValueError:
            pass
    return sorted(d for d in found if today <= d <= today + timedelta(days=400))


MONTH_HDR = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})$")
ORD = r"(\d{1,2})(?:st|nd|rd|th)"
ENTRY = re.compile(rf"^(?P<title>.*?)\s*{ORD}(?:\s*[–—-]\s*(?:(?P<m2>[A-Z][a-z]+)\s+)?{ORD})?$")


def month_list(lines, today):
    """[(title, start date, end date)] from a page listing events under "Month YYYY" headings."""
    out, month, year, prev = [], None, None, ""
    for line in lines:
        h = MONTH_HDR.match(line)
        if h:
            month, year, prev = MONTHS[h.group(1)[:3].lower()], int(h.group(2)), ""
            continue
        m = ENTRY.match(line) if month else None
        if not m:
            prev = line
            continue
        title = m.group("title").strip(" -–—") or prev  # the date may sit on its own line under the title
        prev = ""
        if not title or len(title) > 120:
            continue
        try:
            d1 = date(year, month, int(m.group(2)))
            d2 = None
            if m.group(4):
                m2 = MONTHS.get((m.group("m2") or "")[:3].lower(), month)
                y2 = year + (1 if m2 < month else 0)
                d2 = date(y2, m2, int(m.group(4)))
                if d2 < d1:  # "28th – 2nd" runs into the next month
                    d2 = date(year + (month == 12), month % 12 + 1, int(m.group(4)))
        except ValueError:
            continue
        if (d2 or d1) >= today:
            out.append((title, d1, d2))
    return out


def load(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return d


def make_event(pid, prov, title, d, start, end, badges, latlng, seen, today_s, kind):
    st = datetime.combine(d, datetime.strptime(start or "09:00", "%H:%M").time(), LA)
    en = datetime.combine(d, datetime.strptime(end or start or "12:00", "%H:%M").time(), LA)
    sid = f"p-{pid}-{d.isoformat()}-{hashlib.md5(title.encode()).hexdigest()[:4]}"
    seen.setdefault(sid, today_s)
    online = prov.get("format", "").lower().startswith("online")
    desc = f"{prov.get('schedule', '')} {prov.get('notes', '')} ({kind} - confirm on the organizer's page before you go.)"
    is_mb = prov.get("kind", "Merit badges") == "Merit badges"
    t = tag(title + (" merit badge" if is_mb else ""), desc, set(), "Online" if online else prov.get("address", ""))
    t["trainings"] = list(prov.get("trainings", []))  # only trainings named in providers.json (notes mention "counselors")
    t["topics"] = [x for x in t["topics"] if x != "Training"]
    if is_mb:
        t["badges"] = sorted(set(badges or [b for b in prov.get("badges", []) if b != "*"]) | set(t["badges"]))
        if "Merit Badge Program" not in t["topics"]:
            t["topics"].insert(0, "Merit Badge Program")
    else:
        t["badges"] = []
        t["topics"] = [x for x in t["topics"] if x != "Merit Badge Program"]
        if prov.get("trainings"):
            t["badges"] = []
        if prov.get("trainings") and "Training" not in t["topics"]:
            t["topics"].insert(0, "Training")
        for extra in prov.get("topics", [] if prov.get("trainings") else ["Service"]):
            if extra not in t["topics"]:
                t["topics"].insert(0, extra)
        if prov.get("programs"):
            t["programs"] = prov["programs"]
    if online and not t["online"]:
        t["online"] = True
        t["topics"].append("Online / Virtual")
    addr = prov.get("address", "")
    state = "California" if re.search(r"\bCA\b", addr) else ""
    return {
        "id": sid, "eid": f"p-{pid}-{hashlib.md5(title.encode()).hexdigest()[:6]}", "org": "",
        "council": prov["name"], "title": title, "session": "",
        "start": st.strftime("%Y-%m-%dT%H:%M"), "end": en.strftime("%Y-%m-%dT%H:%M"), "tz": "PT" if state else "",
        "startUtc": st.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "endUtc": en.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "lat": latlng[0] if latlng else None, "lng": latlng[1] if latlng else None,
        "location": "Online" if online else (re.sub(r",?\s*CA\s+\d{5}$", "", addr) + (", California" if state else "")),
        "desc": desc[:600], "fees": [m for m in re.findall(r"\$\d+", prov.get("cost", ""))[:1]],
        "url": prov.get("url", ""), "firstSeen": seen[sid], "source": prov.get("source", "Provider directory"),
        "provider": not prov.get("hide_from_directory"), "approx": bool(prov.get("approx")), **t,
    }


def main():
    providers = load(SRC, [])
    watch, seen, zips = load(WATCH, {}), load(SEEN, {}), load(ZIPS, {})
    # public mode starts from approved form submissions (submissions.py) and adds the providers' dates
    data = {"events": load(os.path.join(ROOT, "data", "submitted_public.json"), [])} if PUBLIC else load(EVENTS, None)
    if data is None:
        sys.exit("events.json missing")
    now = datetime.now(LA)
    today = now.date()
    today_s = today.isoformat()
    events = [e for e in data["events"] if not e["id"].startswith("p-")]
    out = []
    for prov in providers:
        pid = re.sub(r"[^a-z0-9]+", "-", prov["name"].lower()).strip("-")[:40]
        latlng = zips.get(prov.get("zip", ""))
        w = watch.get(prov.get("url", ""), {})
        dates, ok, page_text, page_lines = [], None, "", []
        if prov.get("url") and "eventbrite.com" not in prov["url"]:  # Eventbrite blocks automated reads
            try:
                r = requests.get(prov["url"], headers=HDR, timeout=60)
                ok = r.ok
                if r.ok:
                    soup = BeautifulSoup(r.text, "html.parser")
                    for t in soup(["script", "style", "nav", "footer", "header", "noscript"]):
                        t.decompose()
                    page_lines = [re.sub(r"\s+", " ", x).strip() for x in soup.get_text("\n").splitlines() if x.strip()]
                    text = re.sub(r"\s+", " ", soup.get_text(" "))
                    h = hashlib.md5(text.encode()).hexdigest()
                    if w.get("hash") != h:
                        w = {"hash": h, "changed": today_s if w.get("hash") else w.get("changed", "")}
                    dates = find_dates(text, today)
                    page_text = text
            except requests.RequestException as ex:
                print(f"  ! {prov['name']}: {ex}")
                ok = False
            time.sleep(1.5)
        w["checked"] = today_s
        w["ok"] = ok
        if prov.get("url"):
            watch[prov["url"]] = w
        n_ev = 0
        # recurring schedules
        for rec in prov.get("recurring", []):
            rule = rrulestr(rec["rrule"], dtstart=datetime.combine(today, datetime.min.time()))
            for dt in rule.between(datetime.combine(today, datetime.min.time()) - timedelta(seconds=1),
                                   datetime.combine(today + timedelta(days=365), datetime.min.time()), inc=True):
                events.append(make_event(pid, prov, rec["title"], dt.date(), rec.get("start"), rec.get("end"),
                                         rec.get("badges"), latlng, seen, today_s, "Recurring schedule"))
                n_ev += 1
        # dates written on the provider's page
        auto = prov.get("auto_events")
        if auto:
            for d in dates:
                key = (auto.get("skip_if_listed") or "").lower()
                if key and any(key in f"{e['title']} {e['council']} {e['location']}".lower() and e["start"][:10] == d.isoformat()
                               for e in events):
                    continue  # already listed elsewhere (e.g. on Eventbrite)
                events.append(make_event(pid, prov, auto["title"], d, auto.get("start"), auto.get("end"),
                                         None, latlng, seen, today_s, "Date from provider's page"))
                n_ev += 1
        # dates typed in by hand in providers.json (for pages with no usable format)
        for me in prov.get("events", []):
            try:
                d = date.fromisoformat(me["date"])
            except (KeyError, ValueError):
                continue
            if d < today:
                continue
            ev = make_event(pid, prov, me["title"], d, me.get("start"), me.get("end"), None, latlng, seen, today_s,
                            "Date from the organizer's calendar")
            if me.get("end_date"):
                en = datetime.combine(date.fromisoformat(me["end_date"]),
                                      datetime.strptime(me.get("end") or "12:00", "%H:%M").time(), LA)
                ev["end"] = en.strftime("%Y-%m-%dT%H:%M")
                ev["endUtc"] = en.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
            events.append(ev)
            n_ev += 1
        # dated list on the page, e.g. "Saturday, November 7, 2026 Liberty Canyon - Malibu Creek SP Leader: ..."
        lr = prov.get("list_regex")
        if lr and page_text:
            done = set()
            for m in re.finditer(lr["pattern"], page_text):
                ds = find_dates(m.group("date"), today)
                if not ds:
                    continue
                what = re.sub(r"\s+", " ", m.group("title")).strip(" -")
                what = re.sub(r"\bTBD\s*-\s*TBD\b", "location TBD", what)
                title = f"{lr.get('prefix', '')}{what}"[:120]
                if (ds[0], title) in done:
                    continue
                done.add((ds[0], title))
                events.append(make_event(pid, prov, title, ds[0], lr.get("start"), lr.get("end"),
                                         None, latlng, seen, today_s, "Listed on the organizer's schedule"))
                n_ev += 1
        # month-by-month list, e.g. "November 2026" then "Webelos Woods 6th – 8th" (California Inland Empire Council)
        ml = prov.get("month_list")
        if ml and page_lines:
            for title, d, d_end in month_list(page_lines, today):
                if ml.get("skip") and re.search(ml["skip"], title, re.I):
                    continue
                ev = make_event(pid, prov, title, d, ml.get("start"), ml.get("end"), None, latlng, seen, today_s,
                                "Listed on the council's events page")
                if d_end and d_end > d:
                    en = datetime.combine(d_end, datetime.strptime(ml.get("end") or "12:00", "%H:%M").time(), LA)
                    ev["end"] = en.strftime("%Y-%m-%dT%H:%M")
                    ev["endUtc"] = en.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
                events.append(ev)
                n_ev += 1
        if prov.get("hide_from_directory"):
            print(f"  {prov['name']}: {n_ev} events")
            continue
        out.append({
            "id": pid, "name": prov["name"], "kind": prov.get("kind", "Merit badges"), "badges": prov.get("badges", []), "format": prov.get("format", ""),
            "address": prov.get("address", ""), "lat": latlng[0] if latlng else None, "lng": latlng[1] if latlng else None,
            "url": prov.get("url", ""), "cost": prov.get("cost", ""), "schedule": prov.get("schedule", ""),
            "notes": prov.get("notes", ""), "dates": [d.isoformat() for d in dates[:10]],
            "pageChanged": w.get("changed", ""), "checked": today_s, "ok": ok, "events": n_ev,
        })
        if PUBLIC:
            for e in events[len(events) - n_ev:]:
                e["source"], e["provider"] = "Public program", False
                e["trailbook"] = prov.get("trailbook", "")
                if prov.get("unique"):
                    e["unique"] = True
        print(f"  {prov['name']}: {len(dates)} dates on page, {n_ev} events")
    events.sort(key=lambda e: (e["startUtc"] or "", e["title"]))
    data.update(events=events, count=len(events))
    json.dump(data, open(EVENTS, "w"), separators=(",", ":"), ensure_ascii=False)
    if not PUBLIC:
        json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "providers": out},
                  open(OUT, "w"), ensure_ascii=False)
    json.dump(watch, open(WATCH, "w"))
    json.dump(seen, open(SEEN, "w"))


if __name__ == "__main__":
    main()
