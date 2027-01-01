"""Watch national Scouting news feeds (RSS) for dated national events, e.g. the online SPL Summit.

Blog posts are not structured events, so nothing here is listed automatically. Matching posts are
written to docs/data/national_watch.json and shown on docs/watch.html as a "worth a look" list;
real events are then added through the submission form (or providers.json).
Facebook/Instagram are not read: Meta offers no open feed and blocks automated reading.
"""
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "data", "national_watch.json")
OUT = os.path.join(ROOT, "docs", "data", "national_watch.json")
HDR = {"User-Agent": "scout-event-finder/1.0 (+https://github.com/brucewaine1940-jpg/scout-event-finder)"}
MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"


def load(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return d


def clean(s):
    s = re.sub(r"<[^>]+>", " ", unescape(s or ""))
    return re.sub(r"\s+", " ", unescape(s)).strip()


def parse_feed(xml_text):
    root = ET.fromstring(xml_text)
    for it in root.iter("item"):
        enc = it.find("{http://purl.org/rss/1.0/modules/content/}encoded")
        yield {
            "title": clean(it.findtext("title")),
            "link": (it.findtext("link") or "").strip(),
            "date": it.findtext("pubDate") or "",
            "text": clean(enc.text if enc is not None else it.findtext("description")),
        }


def main():
    cfg = load(CFG, {})
    kw = re.compile(cfg.get("keywords", "webinar|summit"), re.I)
    when = re.compile(rf"\b{MONTHS}\s+\d{{1,2}}\b", re.I)
    old = {p["link"]: p for p in load(OUT, {}).get("posts", [])}
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=cfg.get("keep_days", 90))
    for feed in cfg.get("feeds", []):
        try:
            r = requests.get(feed["url"], headers=HDR, timeout=60)
            r.raise_for_status()
            items = list(parse_feed(r.content))
        except (requests.RequestException, ET.ParseError) as ex:
            print(f"  ! {feed['name']}: {ex}")
            continue
        hits = 0
        for it in items:
            blob = f"{it['title']} {it['text']}"
            words = sorted({m.group(0).lower() for m in kw.finditer(blob)})
            dates = list(dict.fromkeys(m.group(0) for m in when.finditer(it["text"])))[:6]
            if not words or not dates:  # needs an event-ish word AND a date in the text
                continue
            try:
                pub = parsedate_to_datetime(it["date"]).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pub = now
            prev = old.get(it["link"], {})
            old[it["link"]] = {
                "title": it["title"], "link": it["link"], "source": feed["name"],
                "published": pub.strftime("%Y-%m-%d"), "firstSeen": prev.get("firstSeen", now.strftime("%Y-%m-%d")),
                "matched": words[:8], "dates": dates, "snippet": it["text"][:300],
            }
            hits += 1
        print(f"  {feed['name']}: {len(items)} posts, {hits} worth a look")
    posts = [p for p in old.values() if p["published"] >= cutoff.strftime("%Y-%m-%d")]
    posts.sort(key=lambda p: p["published"], reverse=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({"updated": now.strftime("%Y-%m-%dT%H:%MZ"), "posts": posts}, f, indent=1)
    print(f"  national watch: {len(posts)} posts kept")


if __name__ == "__main__":
    main()
