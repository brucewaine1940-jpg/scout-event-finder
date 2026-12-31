"""Unique finds: one-off, hands-on events worth a Scout's time, read nightly from the hosts in data/unique_hosts.json.

For each host it tries, in order:
  1. a calendar feed (an "ics" link in the host entry, or one the page advertises)
  2. The Events Calendar's API, used by many WordPress sites (/wp-json/tribe/events/v1/events)
  3. event data built into the page for search engines (JSON-LD "Event")
Hosts where none of those work (or marked "watch_only") are still checked: the page's text is fingerprinted and a change
shows up in the weekly email, so nothing has to be searched by hand.

Every event must pass the Scout-fit filter: it has to sound hands-on or kid/teen-friendly (KEEP words) and must not
sound adult-only, member-only, toddler-only or like a lecture (DROP words). Kept events go into
docs/data/public_events.json (for the This Weekend tabs) with "unique": true, and every unique event in the next 90 days
(these plus public_programs.json entries marked "unique") is written to docs/data/unique.json for the Rare finds list.
Run after `providers.py --public`.
"""
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(__file__))
from tagging import tag  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOSTS = os.path.join(ROOT, "data", "unique_hosts.json")
STATE = os.path.join(ROOT, "data", "unique_state.json")
SEEN = os.path.join(ROOT, "data", "first_seen.json")
ZIPS = os.path.join(ROOT, "docs", "data", "zips.json")
PUBLIC = os.path.join(ROOT, "docs", "data", "public_events.json")
OUT = os.path.join(ROOT, "docs", "data", "unique.json")
SAMPLES = os.path.join(ROOT, "data", "unique_samples")
HDR = {"User-Agent": "ScoutEventFinder/1.0 (volunteer Scout leader project; nightly, rate-limited)"}
LA = ZoneInfo("America/Los_Angeles")
DAYS = 90

KEEP = re.compile(r"\b(workshops?|hands[- ]on|make|making|maker|build|building|craft|crafts|demo|demonstrations?|behind the scenes|"
                  r"tours?|festival|celebration|family|families|kids?|children|teens?|youth|ages? \d|all ages|scouts?|"
                  r"star party|telescope|sleepover|overnight|science|stem|steam|robot\w*|engineering|taiko|origami|ikebana|"
                  r"calligraphy|animation|stop[- ]motion|film ?making|16 ?mm|puppet\w*|kite|blacksmith\w*|forg\w+|weav\w+|"
                  r"pottery|clay|printmaking|living history|heritage|reenact\w*|pow ?wow|parade|procession|open house|"
                  r"night hike|nature walk|bird\w*|animal encounter|live animals?|volunteer)\b", re.I)
DROP = re.compile(r"(21\s*\+|18\s*\+|adults? only|for adults|gala|benefit|fundrais\w+|members?[- ]only|member (preview|tour|event|brunch|night)|"
                  r"\bdonors?\b|cocktail|wine|beer|happy hour|lecture|book talk|book signing|author talk|panel discussion|symposium|"
                  r"conference|docent training|educators?|teachers?|toddler|baby|babies|storytime|story time|preschool|"
                  r"mah ?jongg|yoga|meditation|cancel+ed|postponed|sold out|closed|private event|wedding|rental|"
                  r"general admission|museum admission|play space|daily tours?|weekend (museum )?tours|exhibition|on view)", re.I)
LONG = timedelta(days=4)  # longer than this is an exhibit or a season, not a one-off


def load(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return d


def fits(title, desc):
    """Scout-fit filter: keep hands-on / kid / teen things, drop adult, member, toddler and lecture events."""
    text = f"{title} {desc}"
    if DROP.search(title) or DROP.search(desc[:300]):
        return False
    return bool(KEEP.search(text))


def clean(s, n=None):
    s = re.sub(r"\s+", " ", BeautifulSoup(s or "", "html.parser").get_text(" ")).strip()
    return s[:n] if n else s


def to_la(v):
    """datetime/date/ISO string -> aware datetime in LA (dates become 9 AM)."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=LA)).astimezone(LA)
    if isinstance(v, date):
        return datetime.combine(v, datetime.min.time().replace(hour=9), LA)
    s = str(v).strip()
    try:
        if len(s) == 10:
            return datetime.combine(date.fromisoformat(s), datetime.min.time().replace(hour=9), LA)
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=LA)).astimezone(LA)
    except ValueError:
        return None


# ---------- readers: each returns a list of {"title","start","end","url","desc","where"} ----------

def from_ics(text, base):
    from icalendar import Calendar
    out = []
    try:
        cal = Calendar.from_ical(text)
    except Exception:  # noqa: BLE001
        return out
    for ev in cal.walk("VEVENT"):
        st = to_la(ev.get("dtstart").dt) if ev.get("dtstart") else None
        en = to_la(ev.get("dtend").dt) if ev.get("dtend") else None
        out.append({"title": clean(str(ev.get("summary", ""))), "start": st, "end": en, "url": str(ev.get("url", "") or base),
                    "desc": clean(str(ev.get("description", "")), 600), "where": clean(str(ev.get("location", "")))})
    return out


def from_tribe(site):
    out = []
    api = urljoin(site, "/wp-json/tribe/events/v1/events")
    r = requests.get(api, params={"per_page": 50, "start_date": date.today().isoformat()}, headers=HDR, timeout=60)
    if not r.ok or "json" not in r.headers.get("content-type", ""):
        return None
    for ev in r.json().get("events", []):
        v = ev.get("venue") or {}
        out.append({"title": clean(ev.get("title")), "start": to_la(ev.get("start_date")), "end": to_la(ev.get("end_date")),
                    "url": ev.get("url") or site, "desc": clean(ev.get("description"), 600),
                    "where": ", ".join(x for x in [v.get("venue"), v.get("address"), v.get("city")] if x) if isinstance(v, dict) else ""})
    return out


def from_jsonld(html, base):
    out = []
    soup = BeautifulSoup(html, "html.parser")
    for tag_ in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag_.string or "")
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
                continue
            if not isinstance(x, dict):
                continue
            stack.extend(v for k, v in x.items() if k in ("@graph", "itemListElement", "item", "subEvent", "event", "events"))
            types = x.get("@type") or []
            types = types if isinstance(types, list) else [types]
            if not any(str(t).endswith("Event") for t in types):
                continue
            loc = x.get("location") or {}
            if isinstance(loc, list):
                loc = loc[0] if loc else {}
            where = loc.get("name", "") if isinstance(loc, dict) else str(loc)
            out.append({"title": clean(x.get("name")), "start": to_la(x.get("startDate")), "end": to_la(x.get("endDate")),
                        "url": urljoin(base, x.get("url") or base), "desc": clean(x.get("description"), 600), "where": where})
    return out


def read_host(h):
    """-> (events, method, page fingerprint)"""
    if h.get("ics"):
        r = requests.get(h["ics"], headers=HDR, timeout=60)
        if r.ok and "BEGIN:VCALENDAR" in r.text:
            return from_ics(r.text, h["url"]), "calendar feed", None
    r = requests.get(h["url"], headers=HDR, timeout=60)
    if not r.ok:
        return [], f"page error {r.status_code}", None
    html = r.text
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        t.decompose()
    fp = hashlib.md5(re.sub(r"\s+", " ", soup.get_text(" ")).encode()).hexdigest()
    if h.get("watch_only"):
        return [], "watching page for changes", fp
    # a feed the page advertises (WordPress Events Calendar sites add ?ical=1)
    m = re.search(r'href="([^"]+(?:\?|&(?:amp;)?)ical=1[^"]*)"', html) or re.search(r'href="([^"]+\.ics)"', html)
    if m:
        feed = urljoin(h["url"], m.group(1).replace("&amp;", "&"))
        try:
            f = requests.get(feed, headers=HDR, timeout=60)
            if f.ok and "BEGIN:VCALENDAR" in f.text:
                ev = from_ics(f.text, h["url"])
                if ev:
                    return ev, "calendar feed", fp
        except requests.RequestException:
            pass
    if "tribe-events" in html or "/wp-json/tribe/" in html:
        try:
            ev = from_tribe(h["url"])
            if ev:
                return ev, "Events Calendar API", fp
        except (requests.RequestException, ValueError):
            pass
    ev = from_jsonld(html, h["url"])
    if ev:
        return ev, "event data in page", fp
    # keep a copy of the page so a reader made for this one site can be written later (see data/unique_samples/)
    os.makedirs(SAMPLES, exist_ok=True)
    name = re.sub(r"[^a-z0-9]+", "-", h["name"].lower()).strip("-")[:40] + ".html"
    with open(os.path.join(SAMPLES, name), "w") as f:
        f.write(html[:400_000])
    return [], "no readable events (watching page for changes)", fp


def event(h, e, zips, seen, today_s):
    st, en = e["start"], e["end"] or e["start"]
    if en < st:
        en = st
    title = e["title"][:140]
    sid = "u-" + hashlib.md5(f"{h['name']}|{title}|{st:%Y-%m-%dT%H:%M}".encode()).hexdigest()[:12]
    seen.setdefault(sid, today_s)
    ll = zips.get(h.get("zip", ""))
    where = e.get("where") or h.get("address", "")
    t = tag(title, e["desc"], set(), where)
    t["badges"], t["trainings"] = [], []
    t["topics"] = ["Fun / Family Events"] + [x for x in t["topics"] if x not in ("Merit Badge Program", "Training", "Fun / Family Events")]
    t["programs"] = {"Troop": ["Scouts BSA"], "Pack": ["Cub Scouts"]}.get(h.get("fit"), ["Cub Scouts", "Scouts BSA"])
    return {
        "id": sid, "eid": sid, "org": "", "council": h["name"], "title": title, "session": "",
        "start": st.strftime("%Y-%m-%dT%H:%M"), "end": en.strftime("%Y-%m-%dT%H:%M"), "tz": "PT",
        "startUtc": st.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "endUtc": en.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "lat": ll[0] if ll else None, "lng": ll[1] if ll else None,
        "location": re.sub(r",?\s*CA\s+\d{5}$", "", where) + ", California",
        "desc": (e["desc"] or "") + " (Found on the host's calendar - confirm details and ages there before you go.)",
        "fees": [], "url": e["url"] or h["url"], "firstSeen": seen[sid], "source": "Unique find", "provider": False,
        "unique": True, "category": h.get("category", ""), "fit": h.get("fit", "Both"), **t,
    }


def main():
    cfg = load(HOSTS, {"hosts": []})
    state, seen, zips = load(STATE, {}), load(SEEN, {}), load(ZIPS, {})
    data = load(PUBLIC, {"events": []})
    now = datetime.now(LA)
    today, today_s, horizon = now.date(), now.date().isoformat(), now + timedelta(days=DAYS)
    events = [e for e in data["events"] if not e["id"].startswith("u-")]
    have = {(e["start"][:10], re.sub(r"\W+", "", e["title"].lower())[:24]) for e in events}
    hosts_out = []
    for h in cfg["hosts"]:
        st = state.get(h["url"], {})
        kept = dropped = 0
        try:
            found, method, fp = read_host(h)
        except requests.RequestException as ex:
            found, method, fp = [], f"could not load ({type(ex).__name__})", None
        if fp:
            if st.get("fp") and st["fp"] != fp:
                st["changed"] = today_s
            st["fp"] = fp
        for e in found:
            if not e["title"] or not e["start"] or e["start"] > horizon or (e["end"] or e["start"]) < now:
                continue
            if e["end"] and e["end"] - e["start"] > LONG and not re.search(r"festival|fair|camp", e["title"], re.I):
                dropped += 1
                continue
            if not fits(e["title"], e["desc"]):
                dropped += 1
                continue
            key = (e["start"].date().isoformat(), re.sub(r"\W+", "", e["title"].lower())[:24])
            if key in have:  # already listed by hand in public_programs.json
                continue
            have.add(key)
            events.append(event(h, e, zips, seen, today_s))
            kept += 1
        st.update(checked=today_s, method=method, found=len(found), kept=kept, dropped=dropped)
        state[h["url"]] = st
        hosts_out.append({"name": h["name"], "url": h["url"], "fit": h.get("fit", "Both"), "category": h.get("category", ""), **st})
        print(f"  {h['name']}: {method}; {len(found)} events, kept {kept}, filtered out {dropped}")
        time.sleep(1.5)
    events.sort(key=lambda e: (e["startUtc"] or "", e["title"]))
    data.update(events=events, count=len(events))
    json.dump(data, open(PUBLIC, "w"), separators=(",", ":"), ensure_ascii=False)
    soon = [e for e in events if e.get("unique") and e["end"] >= now.strftime("%Y-%m-%dT%H:%M") and e["start"] <= horizon.strftime("%Y-%m-%dT%H:%M")]
    slim = [{k: e.get(k) for k in ("id", "title", "council", "start", "end", "location", "url", "desc", "firstSeen", "category", "fit",
                                   "programs", "trailbook", "regBy", "lat", "lng", "approx")} for e in soon]
    json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "days": DAYS, "events": slim, "hosts": hosts_out},
              open(OUT, "w"), separators=(",", ":"), ensure_ascii=False)
    json.dump(state, open(STATE, "w"), indent=1)
    json.dump(seen, open(SEEN, "w"))
    print(f"  unique finds: {len(slim)} in the next {DAYS} days")


if __name__ == "__main__":
    main()
