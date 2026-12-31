"""Weekly email: writes digest.md listing the Rare finds coming up in the next 30 days, which hosts' pages changed this
week (worth a quick look: something new may be posted that the nightly reader can't see), and any host that couldn't
be loaded. The weekly workflow posts it as a GitHub issue, and GitHub emails the repo owner."""
import json
import os
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data", "unique.json")
FINDER = "https://brucewaine1940-jpg.github.io/scout-event-finder/"
TRAILBOOK = "https://scoutactivitytracker.com/trailbook.html#weekend"


def day(s):
    d = datetime.fromisoformat(s[:16])
    return d.strftime("%a %b ") + str(d.day) + (d.strftime(", %-I:%M %p") if s[11:16] not in ("", "00:00") else "")


def main():
    data = json.load(open(DATA))
    today = date.today()
    soon, week_ago = (today + timedelta(days=30)).isoformat(), (today - timedelta(days=7)).isoformat()
    events = [e for e in data["events"] if e["start"][:10] <= soon]
    new = {e["id"] for e in events if (e.get("firstSeen") or "") >= week_ago}
    changed = [h for h in data["hosts"] if (h.get("changed") or "") >= week_ago]
    broken = [h for h in data["hosts"] if str(h.get("method", "")).startswith(("could not", "page error"))]
    fit = {"Troop": " (Troop)", "Pack": " (Pack)"}
    out = [f"Rare finds for the next 30 days ({len(events)}). ✦ NEW = found this week.", ""]
    for e in events:
        tag = "✦ NEW  " if e["id"] in new else ""
        reg = f" · register by {day(e['regBy'])}" if e.get("regBy") else ""
        out.append(f"- {tag}**{day(e['start'])}**: [{e['title']}]({e['url']}){fit.get(e.get('fit'), '')} · {e['council']}{reg}")
    if not events:
        out.append("- Nothing found for the next 30 days.")
    out += ["", "### Pages that changed this week",
            "The reader can't pull events from these pages, but they changed, so something new may be posted. Worth a 1-minute look:", ""]
    out += [f"- [{h['name']}]({h['url']})" for h in changed] or ["- None."]
    if broken:
        out += ["", "### Couldn't load (if this repeats for a few weeks, the page may have moved)", ""]
        out += [f"- [{h['name']}]({h['url']}): {h['method']}" for h in broken]
    out += ["", f"See them on the [Trailbook's This Weekend tab]({TRAILBOOK}) or the [Scout Event Finder]({FINDER}).",
            "Close this issue when you've read it. A new one comes every Monday."]
    open(os.path.join(ROOT, "digest.md"), "w").write("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
