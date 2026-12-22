/* Scout Event Finder - all filtering happens in the browser. */
(() => {
  "use strict";
  // where the nightly data lives: this folder, or the Event Finder when these pages are hosted elsewhere
  const DATA_BASE = window.SEF_DATA_BASE || "";
  const $ = (s) => document.querySelector(s);
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v; else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
    }
    kids.flat().forEach((k) => k != null && n.append(k));
    return n;
  };
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };

  const PAGE = 40;
  const PROGRAMS = ["Cub Scouts", "Scouts BSA", "Venturing", "Sea Scouts", "Exploring", "Adults / Leaders"];
  const DAY = 86400000;
  let PROV = null;
  let ALL = [], ZIPS = null, origin = null, shown = PAGE, FIRST_RUN = "";

  const S = {  // filter state
    q: "", zip: "", radius: "150", state: "", from: "", to: "", preset: "all",
    programs: [], badges: [], anyBadge: false, topics: [], trainings: [], council: "",
    hideLong: true, hideFund: true, hideAdmin: true, includeOnline: true, newOnly: false, regSoon: false, openOnly: false, sort: "date", view: "events",
  };

  /* ---------- helpers ---------- */
  const today0 = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const ts = (s) => (s ? Date.parse(s.replace("Z", ":00Z")) : NaN);
  const local = (s) => (s ? new Date(s) : null); // "2026-10-29T18:00" in the event's own time zone
  const fmtTime = (d) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const fmtDay = (d) => d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  function when(e) {
    const a = local(e.start), b = local(e.end);
    if (!a) return "";
    const allDay = a.getHours() === 0 && a.getMinutes() === 0;
    if (!b || iso(a) === iso(b)) return `${fmtDay(a)}${allDay ? "" : ", " + fmtTime(a)}${b && !allDay ? "–" + fmtTime(b) : ""} ${allDay ? "" : e.tz}`.trim();
    return `${fmtDay(a)} – ${fmtDay(b)}${a.getFullYear() !== b.getFullYear() ? ", " + b.getFullYear() : ""}`;
  }
  function miles(a, b) {
    const R = 3958.8, r = Math.PI / 180;
    const dLat = (b[0] - a[0]) * r, dLng = (b[1] - a[1]) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dLng / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  /* registration deadline: "regBy" is local time at the event, e.g. "2026-12-16T23:59" */
  const SOON = 14;  // days: within this, the card shouts
  function reg(e) {
    if (!e.regBy) return null;
    const d = new Date(e.regBy), now = new Date();
    if (isNaN(d)) return null;
    const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / DAY);
    const day = d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    const t = d.getHours() === 23 && d.getMinutes() === 59 ? "" : " at " + d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (d < now) return { state: "closed", tag: `Registration closed ${day}`, line: `Registration closed ${day}${t}. Contact the organizer about late spots.` };
    const left = days === 0 ? "today is the last day!" : days === 1 ? "1 day left!" : `${days} days left`;
    if (days <= SOON) return { state: "soon", tag: days === 0 ? "Register TODAY" : `Register by ${day} · ${left}`, line: `Register by ${day}${t}. ${days === 0 ? "Today is the last day!" : days === 1 ? "Only 1 day left!" : days + " days left."}` };
    return { state: "open", tag: `Register by ${day}`, line: "" };
  }
  const stateOf = (loc) => { const p = (loc || "").split(",").map((x) => x.trim()).filter(Boolean); return p.length > 1 ? p[p.length - 1] : ""; };

  /* ---------- URL <-> state ---------- */
  const LISTS = ["programs", "badges", "topics", "trainings"], BOOLS = ["anyBadge", "hideLong", "hideFund", "hideAdmin", "includeOnline", "newOnly", "regSoon", "openOnly"];
  function toHash() {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(S)) {
      if (LISTS.includes(k)) { if (v.length) p.set(k, v.join("|")); }
      else if (BOOLS.includes(k)) p.set(k, v ? "1" : "0");
      else if (v) p.set(k, v);
    }
    history.replaceState(null, "", "#" + p.toString());
  }
  const DEFAULTS = JSON.parse(JSON.stringify(S));
  function fromHash() {
    Object.assign(S, JSON.parse(JSON.stringify(DEFAULTS)));  // anything not in the link goes back to default
    const p = new URLSearchParams(location.hash.slice(1));
    for (const k of Object.keys(S)) {
      if (!p.has(k)) continue;
      const v = p.get(k);
      if (LISTS.includes(k)) S[k] = v ? v.split("|") : [];
      else if (BOOLS.includes(k)) S[k] = v === "1";
      else S[k] = v;
    }
    if (!p.has("zip")) S.zip = store.get("zip") || "";
  }

  /* ---------- build filter UI ---------- */
  function checkList(box, values, key, counts) {
    box.replaceChildren(...values.map((v) => {
      const cb = el("input", { type: "checkbox", value: v });
      cb.checked = S[key].includes(v);
      cb.addEventListener("change", () => {
        S[key] = cb.checked ? [...S[key], v] : S[key].filter((x) => x !== v);
        update();
      });
      return el("label", { class: "check" }, cb, el("span", { text: v }), el("span", { class: "n", text: counts[v] || 0 }));
    }));
  }
  function tally(key) {
    const c = {};
    for (const e of ALL) for (const v of e[key]) c[v] = (c[v] || 0) + 1;
    return c;
  }
  function buildUI() {
    const prog = tally("programs"), top = tally("topics"), tr = tally("trainings"), bd = tally("badges");
    checkList($("#programs"), PROGRAMS.filter((p) => prog[p]), "programs", prog);
    checkList($("#topics"), Object.keys(top).sort((a, b) => top[b] - top[a]), "topics", top);
    checkList($("#trainings"), Object.keys(tr).sort(), "trainings", tr);
    $("#badgeList").replaceChildren(...Object.keys(bd).sort().map((b) => el("option", { value: b, label: `${b} (${bd[b]})` })));
    const councils = {}, states = {};
    for (const e of ALL) { councils[e.council] = (councils[e.council] || 0) + 1; const s = stateOf(e.location); if (s) states[s] = (states[s] || 0) + 1; }
    $("#council").append(...Object.keys(councils).sort().map((c) => el("option", { value: c, text: `${c} (${councils[c]})` })));
    $("#state").append(...Object.keys(states).sort().map((s) => el("option", { value: s, text: `${s} (${states[s]})` })));
  }
  function syncInputs() {
    for (const id of ["q", "zip", "radius", "state", "from", "to", "council", "sort"]) {
      const box = $("#" + id);
      // never rewrite the box someone is typing in (that trimmed away the space before the next word)
      if (box === document.activeElement && box.value.trim() === String(S[id]).trim()) continue;
      box.value = S[id];
    }
    for (const id of BOOLS) $("#" + id).checked = S[id];
    document.querySelectorAll("#datePresets button").forEach((b) => b.classList.toggle("on", b.dataset.days === S.preset));
    document.querySelectorAll(".checks input").forEach((cb) => {
      const key = cb.closest(".checks").id; cb.checked = S[key].includes(cb.value);
    });
    renderPicked();
  }
  function renderPicked() {
    $("#badgePicked").replaceChildren(...S.badges.map((b) => el("button", {
      type: "button", title: "Remove", onclick: () => { S.badges = S.badges.filter((x) => x !== b); update(); },
    }, `${b} ✕`)));
  }

  /* ---------- distance ---------- */
  async function setOrigin() {
    const z = (S.zip || "").trim();
    origin = null;
    if (!/^\d{5}$/.test(z)) { $("#zipHint").textContent = z ? "Enter a 5-digit ZIP" : "Add a ZIP to filter by distance"; return; }
    if (!ZIPS) {
      $("#zipHint").textContent = "Loading ZIP codes…";
      try { ZIPS = await fetch(DATA_BASE + "data/zips.json").then((r) => r.json()); } catch { ZIPS = {}; }
    }
    origin = ZIPS[z] || null;
    $("#zipHint").textContent = origin ? `Distances from ${z}` : "ZIP not found";
    if (origin) store.set("zip", z);
  }

  /* ---------- filtering ---------- */
  function dateWindow() {
    const t = today0();
    let a = S.from ? new Date(S.from + "T00:00") : t, b = S.to ? new Date(S.to + "T23:59") : null;
    if (!S.from && !S.to && S.preset !== "all") {
      if (S.preset === "weekend") {
        const dow = t.getDay(); const fri = new Date(t.getTime() + ((5 - dow + 7) % 7) * DAY);
        a = dow === 0 || dow === 6 ? t : fri; b = new Date(fri.getTime() + 2 * DAY + DAY - 1);
        if (dow === 0) b = new Date(t.getTime() + DAY - 1);
      } else b = new Date(t.getTime() + Number(S.preset) * DAY);
    }
    return [a.getTime(), b ? b.getTime() : Infinity];
  }
  function matches(e, now, [wa, wb]) {
    const s = ts(e.startUtc), en = ts(e.endUtc) || s;
    if (en < now) return false;
    if (en < wa || s > wb) return false;
    if (S.hideLong && en - s > 21 * DAY) return false;
    if (S.hideFund && (e.topics.includes("Fundraising / Dinners") || e.categories.includes("Fundraising")) && !e.badges.length && !e.trainings.length) return false;
    if (S.hideAdmin && e.topics.includes("Meetings & Admin") && !S.topics.includes("Meetings & Admin")) return false;
    if (S.newOnly && (e.firstSeen <= FIRST_RUN || (now - Date.parse(e.firstSeen)) > 7 * DAY)) return false;
    if (S.council && e.council !== S.council) return false;
    if (S.regSoon || S.openOnly) { const r = reg(e); if (S.regSoon && (!r || r.state !== "soon")) return false; if (S.openOnly && r && r.state === "closed") return false; }
    // Online events can be joined from anywhere, so distance and state don't apply to them.
    const anywhere = e.online && S.includeOnline;
    if (S.state && !anywhere && stateOf(e.location) !== S.state) return false;
    if (S.programs.length && !S.programs.some((p) => e.programs.includes(p))) return false;
    if (S.topics.length && !S.topics.some((p) => e.topics.includes(p))) return false;
    if (S.trainings.length && !S.trainings.some((p) => e.trainings.includes(p))) return false;
    if (S.anyBadge && !e.badges.length) return false;
    if (S.badges.length && !S.badges.some((b) => e.badges.includes(b))) return false;
    if (origin && Number(S.radius) && !anywhere && (e.lat == null || e._d > Number(S.radius))) return false;
    if (S.q) {
      const hay = e._hay || (e._hay = [e.title, e.session, e.council, e.location, e.desc, ...e.badges, ...e.trainings, ...e.topics].join(" ").toLowerCase());
      if (!S.q.toLowerCase().split(/\s+/).every((w) => hay.includes(w))) return false;
    }
    return true;
  }

  function update() {
    toHash(); syncInputs();
    $("#tabEvents").classList.toggle("on", S.view !== "providers");
    $("#tabProviders").classList.toggle("on", S.view === "providers");
    $("#tabEvents").setAttribute("aria-selected", String(S.view !== "providers"));
    $("#tabProviders").setAttribute("aria-selected", String(S.view === "providers"));
    $("#subscribe").hidden = S.view === "providers";
    $("#sort").closest("label").hidden = S.view === "providers";
    renderQuick();
    if (S.view === "providers") { renderProviders(); return; }
    const now = Date.now(), win = dateWindow();
    for (const e of ALL) e._d = origin && e.lat != null ? miles(origin, [e.lat, e.lng]) : null;
    const hits = ALL.filter((e) => matches(e, now, win));
    // group sessions of the same event
    const groups = new Map();
    for (const e of hits) {
      const g = groups.get(e.eid) || { key: e.eid, items: [] };
      g.items.push(e); groups.set(e.eid, g);
    }
    const list = [...groups.values()];
    for (const g of list) {
      g.items.sort((a, b) => ts(a.startUtc) - ts(b.startUtc));
      g.first = g.items[0];
      g.d = Math.min(...g.items.map((x) => (x._d == null ? Infinity : x._d)));
      g.seen = g.items.reduce((m, x) => (x.firstSeen > m ? x.firstSeen : m), "");
    }
    const byDate = (a, b) => ts(a.first.startUtc) - ts(b.first.startUtc);
    const regKey = (g) => { const r = g.items.map((x) => x.regBy && Date.parse(x.regBy) >= now ? Date.parse(x.regBy) : Infinity); return Math.min(...r); };
    list.sort(S.sort === "deadline" ? (a, b) => regKey(a) - regKey(b) || byDate(a, b)
      : S.sort === "dist" && origin ? (a, b) => a.d - b.d || byDate(a, b)
      : S.sort === "new" ? (a, b) => b.seen.localeCompare(a.seen) || byDate(a, b) : byDate);
    render(list, hits.length);
  }

  /* ---------- quick picks ---------- */
  const QUICK = [
    ["⏰ Register soon", { regSoon: true }],
    ["Merit badges", { anyBadge: true }],
    ["Summer camp", { topics: ["Summer Camp / Resident Camp"] }],
    ["High adventure", { topics: ["High Adventure"] }],
    ["Leadership (NYLT/NAYLE)", { trainings: ["NYLT", "NAYLE"] }],
    ["Order of the Arrow", { topics: ["Order of the Arrow"] }],
    ["Service projects", { topics: ["Service"] }],
    ["Online", { topics: ["Online / Virtual"] }],
  ];
  const same = (a, b) => JSON.stringify([...(a || [])].sort()) === JSON.stringify([...(b || [])].sort());
  function renderQuick() {
    const box = $("#quick");
    if (S.view === "providers") { box.hidden = true; return; }
    box.hidden = false;
    box.replaceChildren(...QUICK.map(([label, f]) => {
      const on = (f.anyBadge ? S.anyBadge : true) && same(S.topics, f.topics || []) && same(S.trainings, f.trainings || []) &&
        (f.anyBadge || !S.anyBadge) && !!f.regSoon === S.regSoon;
      return el("button", { type: "button", class: on ? "on" : "", onclick: () => {
        Object.assign(S, { anyBadge: false, topics: [], trainings: [], badges: [], regSoon: false });
        if (!on) Object.assign(S, JSON.parse(JSON.stringify(f)));
        shown = PAGE; update();
      } }, label);
    }));
  }

  /* ---------- provider directory ---------- */
  async function loadProviders() {
    if (PROV) return PROV;
    try { PROV = (await fetch(DATA_BASE + "data/providers.json", { cache: "no-cache" }).then((r) => r.json())).providers || []; }
    catch { PROV = []; }
    const known = new Set([...$("#badgeList").options].map((o) => o.value));
    const extra = [...new Set(PROV.flatMap((p) => p.badges))].filter((b) => b !== "*" && !known.has(b));
    $("#badgeList").append(...extra.map((b) => el("option", { value: b })));
    return PROV;
  }
  async function renderProviders() {
    const list = await loadProviders();
    if (S.view !== "providers") return;
    const fmtDate = (d) => new Date(d + "T12:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    const rows = list.map((p) => ({ ...p, online: /online/i.test(p.format),
      d: origin && p.lat != null ? miles(origin, [p.lat, p.lng]) : null }))
      .filter((p) => {
        if (S.badges.length && !p.badges.includes("*") && !S.badges.some((b) => p.badges.includes(b))) return false;
        if (!p.online && origin && Number(S.radius) && (p.d == null || p.d > Number(S.radius))) return false;
        if (p.online && !S.includeOnline) return false;
        if (S.q) {
          const hay = [p.name, p.address, p.schedule, p.notes, p.format, ...p.badges].join(" ").toLowerCase();
          if (!S.q.toLowerCase().split(/\s+/).every((w) => hay.includes(w))) return false;
        }
        return true;
      })
      .sort((a, b) => (a.online - b.online) || ((a.d ?? 1e9) - (b.d ?? 1e9)) || a.name.localeCompare(b.name));
    $("#count").textContent = `${rows.length} provider${rows.length === 1 ? "" : "s"}`;
    const act = [];
    if (origin && Number(S.radius)) act.push(`within ${S.radius} mi of ${S.zip}${S.includeOnline ? " + online" : ""}`);
    S.badges.forEach((b) => act.push(b));
    if (S.q) act.push(`“${S.q}”`);
    $("#activeFilters").replaceChildren(...act.map((a) => el("span", { text: a })));
    $("#more").hidden = true;
    if (!rows.length) {
      $("#list").replaceChildren(el("div", { class: "empty" }, "No providers match. Try a wider distance or another badge."));
      return;
    }
    const recent = (d) => d && (Date.now() - Date.parse(d)) < 14 * DAY;
    $("#list").replaceChildren(
      el("p", { class: "ev-note", text: "Museums, businesses, online programs and service organizations. Dated sessions also appear on the Events tab. Each page is re-checked nightly." }),
      ...rows.map((p) => el("article", { class: "card prov" },
        el("h3", {}, el("a", { href: p.url, target: "_blank", rel: "noopener", text: p.name }),
          el("span", { class: "fmt" + (p.online ? " online" : ""), text: p.format }),
          p.kind && p.kind !== "Merit badges" ? el("span", { class: "fmt", text: p.kind }) : null),
        el("div", { class: "meta" },
          p.address ? el("span", { text: p.address }) : null,
          p.d != null && !p.online ? el("span", { class: "dist", text: `${Math.round(p.d)} mi` }) : null),
        el("div", { class: "tags" }, p.badges.includes("*")
          ? el("span", { class: "tag b", text: "Most merit badges" })
          : p.badges.map((b) => el("span", { class: "tag b", text: b }))),
        el("dl", {},
          p.schedule ? [el("dt", { text: "Schedule" }), el("dd", { text: p.schedule })] : null,
          p.cost ? [el("dt", { text: "Cost" }), el("dd", { text: p.cost })] : null,
          p.dates.length ? [el("dt", { text: "Dates on their page" }), el("dd", { class: "dates", text: p.dates.map(fmtDate).join(" · ") })] : null,
          p.notes ? [el("dt", { text: "Notes" }), el("dd", { text: p.notes })] : null,
          recent(p.pageChanged) ? [el("dt", { text: "Updated" }), el("dd", { class: "dates", text: `Their page changed ${fmtDate(p.pageChanged)} - check for new dates` })] : null),
        el("div", { class: "actions" }, el("a", { href: p.url, target: "_blank", rel: "noopener", text: "Visit website" })))));
  }

  /* ---------- rendering ---------- */
  function render(list, nSessions) {
    $("#count").textContent = `${list.length.toLocaleString()} event${list.length === 1 ? "" : "s"}` +
      (nSessions !== list.length ? ` · ${nSessions.toLocaleString()} sessions` : "");
    const act = [];
    if (S.q) act.push(`“${S.q}”`);
    if (origin && Number(S.radius)) act.push(`within ${S.radius} mi of ${S.zip}${S.includeOnline ? " + online" : ""}`);
    [...S.programs, ...S.badges, ...S.topics, ...S.trainings].forEach((x) => act.push(x));
    if (S.anyBadge) act.push("Any merit badge");
    if (S.council) act.push(S.council);
    if (S.state) act.push(S.state);
    $("#activeFilters").replaceChildren(...act.map((a) => el("span", { text: a })));

    const box = $("#list");
    if (!list.length) {
      box.replaceChildren(el("div", { class: "empty" }, "No events match these filters. Try a wider distance or date range."));
      $("#more").hidden = true; return;
    }
    box.replaceChildren(...list.slice(0, shown).map(card));
    $("#more").hidden = list.length <= shown;
  }

  function card(g) {
    const e = g.first, a = local(e.start);
    const now = Date.now(), isNew = e.firstSeen > FIRST_RUN && now - Date.parse(e.firstSeen) <= 7 * DAY;
    const allBadges = [...new Set(g.items.flatMap((x) => x.badges))];
    const allTrain = [...new Set(g.items.flatMap((x) => x.trainings))];
    const r = reg(e);
    const tags = [
      r ? el("span", { class: "tag reg " + r.state, text: r.tag }) : null,
      isNew ? el("span", { class: "tag new", text: "New" }) : null,
      e.delisted ? el("span", { class: "tag closed", text: "Registration may be closed" }) : null,
      e.online ? el("span", { class: "tag online", text: "Online" }) : null,
      ...allBadges.slice(0, 12).map((b) => el("span", { class: "tag b", text: b })),
      allBadges.length > 12 ? el("span", { class: "tag b", text: `+${allBadges.length - 12} more` }) : null,
      ...allTrain.map((t) => el("span", { class: "tag t", text: t })),
      ...e.programs.map((p) => el("span", { class: "tag", text: p })),
      ...e.topics.filter((t) => t !== "Merit Badge Program" && t !== "Training" && t !== "Online / Virtual").slice(0, 3).map((t) => el("span", { class: "tag", text: t })),
    ];
    const GENERIC_SESSION = /^(event|registration|participants?|attendees?|youth|adults?|session ?1?|general|scouts?)$/i;
    const sessions = g.items.length > 1
      ? el("ul", { class: "sessions" }, g.items.slice(0, 8).map((x) => el("li", {}, `${when(x)}${x.session ? " — " + x.session : ""}`)),
          g.items.length > 8 ? el("li", {}, `+ ${g.items.length - 8} more sessions`) : null)
      : null;
    const desc = (e.desc || "").replace(/\s+/g, " ").trim();
    return el("article", { class: "card" + (r && r.state === "closed" ? " is-closed" : "") },
      el("div", { class: "date" },
        el("div", { class: "m", text: a ? a.toLocaleDateString([], { month: "short" }) : "" }),
        el("div", { class: "d", text: a ? a.getDate() : "" }),
        el("div", { class: "w", text: a ? a.toLocaleDateString([], { weekday: "short" }) : "" })),
      el("div", {},
        el("h3", {}, el("a", { href: e.url, target: "_blank", rel: "noopener", text: e.title })),
        g.items.length === 1 && e.session && !GENERIC_SESSION.test(e.session.trim()) ? el("div", { class: "sess", text: e.session }) : null,
        el("div", { class: "meta" },
          el("span", { text: when(e) }),
          el("span", { text: e.council }),
          e.location ? el("span", { text: e.location }) : null,
          e.online ? el("span", { class: "dist", text: "Online" }) :
          g.d !== Infinity && origin ? el("span", { class: "dist", title: e.approx ? "Approximate: measured to the council office (no address listed)" : "",
            text: e.approx ? `~${Math.round(g.d)} mi (council area)` : `${Math.round(g.d)} mi` }) : null,
          e.fees && e.fees.length ? el("span", { text: e.fees.length > 1 ? `${e.fees[0]}–${e.fees[e.fees.length - 1]}` : e.fees[0] }) : null),
        el("div", { class: "tags" }, tags),
        r && r.line ? el("p", { class: "reg-line " + r.state, text: (r.state === "soon" ? "⏰ " : "") + r.line }) : null,
        e.delisted ? el("p", { class: "ev-note", text: e.status }) : null,
        e.provider ? el("p", { class: "ev-note", text: "From the provider's published schedule - confirm the date on their page before you go." }) :
        desc ? el("p", { class: "desc", text: desc.length > 260 ? desc.slice(0, 260) + "…" : desc }) : null,
        sessions,
        el("div", { class: "actions" },
          el("a", { class: r && r.state === "closed" ? "btn-reg ghost" : "btn-reg", href: e.url, target: "_blank", rel: "noopener",
            title: "Opens the organizer's own registration page",
            text: (r && r.state === "closed" ? "Details (registration closed)" : r && r.state === "soon" ? "Register now" : "Details & register") + " ↗" }),
          calMenu(g.items),
          e.lat != null ? el("a", { href: `https://www.google.com/maps/search/?api=1&query=${e.lat},${e.lng}`, target: "_blank", rel: "noopener", text: "Map" }) : null)));
  }

  /* ---------- add to calendar: Google Calendar link + .ics file (Apple Calendar / iCal, Outlook) ---------- */
  const gdt = (u) => u.replace(/[-:]/g, "").replace("Z", "00Z");          // "2026-12-19T15:40Z" -> "20261219T154000Z"
  const gday = (d) => d.replace(/-/g, "");                               // "2026-12-16" -> "20261216"
  const nextDay = (d) => { const n = new Date(d + "T12:00"); n.setDate(n.getDate() + 1); return iso(n); };
  const evDetails = (e) => (e.regBy ? "REGISTER BY " + new Date(e.regBy).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + "\n\n" : "") +
    `${e.council}\nDetails & registration: ${e.url}`;
  function googleLink(e) {
    const q = new URLSearchParams({ action: "TEMPLATE", text: e.title + (e.session ? " – " + e.session : ""),
      dates: `${gdt(e.startUtc)}/${gdt(e.endUtc || e.startUtc)}`, details: evDetails(e), location: e.location || "" });
    return "https://calendar.google.com/calendar/render?" + q;
  }
  function googleDeadline(e) {
    const d = e.regBy.slice(0, 10);
    const q = new URLSearchParams({ action: "TEMPLATE", text: "REGISTRATION DEADLINE: " + e.title, dates: `${gday(d)}/${gday(nextDay(d))}`,
      details: `Last day to register${e.regBy.slice(11) !== "23:59" ? " (closes " + new Date(e.regBy).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) + ")" : ""}.\n${e.url}` });
    return "https://calendar.google.com/calendar/render?" + q;
  }
  function calMenu(items) {
    const e = items.find((x) => Date.parse(x.endUtc ? x.endUtc.replace("Z", ":00Z") : 0) > Date.now()) || items[0];
    const open = e.regBy && new Date(e.regBy) > new Date();
    const link = (href, text) => el("a", { href, target: "_blank", rel: "noopener", text });
    return el("details", { class: "cal" }, el("summary", {}, "Add to calendar"),
      el("div", { class: "cal-menu" },
        link(googleLink(e), "Google Calendar"),
        el("button", { type: "button", onclick: () => downloadIcs(items) }, "Apple / iCal / Outlook (.ics)"),
        open ? link(googleDeadline(e), "Deadline reminder (Google)") : null,
        items.length > 1 ? el("small", { text: `Google adds this session; the .ics file adds all ${items.length} sessions.` }) : null,
        open ? el("small", { text: "The .ics file includes a deadline reminder." }) : null));
  }

  function downloadIcs(items) {
    const esc = (s) => String(s || "").replace(/[\\,;]/g, (m) => "\\" + m).replace(/\r?\n/g, "\\n");
    const fold = (line) => { let out = "", n = 0; for (const ch of line) { const b = new TextEncoder().encode(ch).length; if (n + b > 74) { out += "\r\n "; n = 1; } out += ch; n += b; } return out; };
    const stamp = gdt(new Date().toISOString().slice(0, 16) + "Z");
    const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Scout Event Finder//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH"];
    for (const e of items) {
      lines.push("BEGIN:VEVENT", `UID:${e.id}@scout-event-finder`, `DTSTAMP:${stamp}`,
        `DTSTART:${gdt(e.startUtc)}`, `DTEND:${gdt(e.endUtc || e.startUtc)}`,
        `SUMMARY:${esc(e.title + (e.session ? " – " + e.session : ""))}`,
        `LOCATION:${esc(e.location)}`, `DESCRIPTION:${esc(evDetails(e))}`, `URL:${e.url}`, "END:VEVENT");
    }
    const first = items.find((x) => x.regBy && new Date(x.regBy) > new Date());
    if (first) {  // all-day "REGISTRATION DEADLINE" on the last day, with a pop-up reminder at 9 AM the day before
      const d = first.regBy.slice(0, 10);
      lines.push("BEGIN:VEVENT", `UID:reg-${first.id}@scout-event-finder`, `DTSTAMP:${stamp}`,
        `DTSTART;VALUE=DATE:${gday(d)}`, `DTEND;VALUE=DATE:${gday(nextDay(d))}`, "TRANSP:TRANSPARENT",
        `SUMMARY:${esc("REGISTRATION DEADLINE: " + first.title)}`, `DESCRIPTION:${esc("Last day to register.\n" + first.url)}`, `URL:${first.url}`,
        "BEGIN:VALARM", "ACTION:DISPLAY", `DESCRIPTION:${esc("Registration closes tomorrow: " + first.title)}`, "TRIGGER:-PT15H", "END:VALARM", "END:VEVENT");
    }
    lines.push("END:VCALENDAR");
    const text = lines.map(fold).join("\r\n") + "\r\n";
    // iPhone/iPad: opening the file directly shows "Add to Calendar"; elsewhere download it
    if (/iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)) {
      location.href = "data:text/calendar;charset=utf-8," + encodeURIComponent(text); return;
    }
    const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "text/calendar;charset=utf-8" })),
      download: (items[0].title.replace(/[^\w ]+/g, "").trim().replace(/\s+/g, "-").slice(0, 40) || "scout-event") + ".ics" });
    document.body.append(a); a.click(); a.remove();
  }


  /* ---------- wire up ---------- */
  function bind() {
    const on = (id, ev, fn) => $("#" + id).addEventListener(ev, fn);
    let t;
    const q2 = $("#q2");
    if (q2) {
      q2.value = S.q || "";
      q2.addEventListener("input", (e) => { const q = $("#q"); q.value = e.target.value; q.dispatchEvent(new Event("input")); });
      $("#q").addEventListener("input", (e) => { if (q2.value !== e.target.value) q2.value = e.target.value; });
    }
    on("q", "input", (e) => { clearTimeout(t); t = setTimeout(() => { S.q = e.target.value.trim(); shown = PAGE; update(); }, 200); });
    on("zip", "input", async (e) => { S.zip = e.target.value.trim(); if (S.zip.length === 5 || !S.zip) { await setOrigin(); shown = PAGE; update(); } });
    for (const id of ["radius", "state", "council", "sort"]) on(id, "change", (e) => { S[id] = e.target.value; shown = PAGE; update(); });
    for (const id of ["from", "to"]) on(id, "change", (e) => { S[id] = e.target.value; S.preset = ""; shown = PAGE; update(); });
    for (const id of BOOLS) on(id, "change", (e) => { S[id] = e.target.checked; shown = PAGE; update(); });
    document.querySelectorAll("#datePresets button").forEach((b) => b.addEventListener("click", () => {
      S.preset = b.dataset.days; S.from = ""; S.to = ""; shown = PAGE; update();
    }));
    on("badgeInput", "change", (e) => {
      const v = e.target.value.trim(); const match = [...$("#badgeList").options].find((o) => o.value.toLowerCase() === v.toLowerCase());
      if (match && !S.badges.includes(match.value)) S.badges.push(match.value);
      e.target.value = ""; shown = PAGE; update();
    });
    on("more", "click", () => { shown += PAGE; update(); });
    on("reset", "click", () => {
      Object.assign(S, { q: "", radius: "150", state: "", from: "", to: "", preset: "all", programs: [], badges: [], anyBadge: false,
        topics: [], trainings: [], council: "", hideLong: true, hideFund: true, hideAdmin: true, includeOnline: true, newOnly: false, regSoon: false, openOnly: false, sort: "date" });
      shown = PAGE; update();
    });
    window.addEventListener("hashchange", async () => { fromHash(); await setOrigin(); shown = PAGE; update(); });
    on("tabEvents", "click", () => { S.view = "events"; shown = PAGE; update(); });
    on("tabProviders", "click", () => { S.view = "providers"; update(); });
    on("openFilters", "click", () => $("#filters").classList.add("open"));
    on("closeFilters", "click", () => $("#filters").classList.remove("open"));
  }

  async function loadFeeds() {
    const box = $("#feedLinks");
    let idx = [];
    try { idx = await fetch(DATA_BASE + "feeds/index.json", { cache: "no-cache" }).then((r) => r.json()); } catch { /* not built yet */ }
    const base = new URL(DATA_BASE + "feeds/", location.href).href;
    const row = (name, file) => {
      const url = base + file;
      const inp = el("input", { type: "text", readonly: "", value: url, "aria-label": name + " feed URL" });
      inp.addEventListener("focus", () => inp.select());
      const webcal = url.replace(/^https?:/, "webcal:");
      return el("div", { class: "feed" }, el("span", { class: "name", text: name }), inp,
        el("a", { href: "https://calendar.google.com/calendar/render?cid=" + encodeURIComponent(webcal), target: "_blank", rel: "noopener", text: "Google" }),
        el("a", { href: webcal, text: "Apple / iCal" }),
        el("button", { type: "button", onclick: (e) => { navigator.clipboard?.writeText(url); e.target.textContent = "Copied"; } }, "Copy"));
    };
    const draw = () => {
      const rows = [row("All merit badge events (US)", "merit-badges.ics"), row("Online merit badges & classes", "online.ics"),
        row("All trainings (US)", "trainings.ics")];
      const pick = idx.filter((x) => !S.state || x.state === S.state);
      for (const x of (S.state ? pick : [])) {
        rows.push(row(`${x.state} – everything`, x.file));
        if (x.mb) rows.push(row(`${x.state} – merit badges`, x.mb));
      }
      if (!S.state) rows.push(el("p", { text: "Pick a state in the filters to get feeds for just that state." }));
      box.replaceChildren(...rows);
    };
    $("#subscribe").addEventListener("toggle", draw);
    $("#state").addEventListener("change", draw);
    draw();
  }

  async function init() {
    fromHash(); bind(); syncInputs();
    $("#list").replaceChildren(...Array.from({ length: 5 }, () => el("div", { class: "card skel", "aria-hidden": "true" }, el("div", { class: "date" }), el("div", {}, el("i"), el("i"), el("i")))));
    try {
      const data = await fetch(DATA_BASE + "data/events.json", { cache: "no-cache" }).then((r) => r.json());
      ALL = data.events;
      FIRST_RUN = ALL.reduce((m, e) => (!m || e.firstSeen < m ? e.firstSeen : m), "");
      const u = new Date(data.updated);
      $("#updated").textContent = `${data.count.toLocaleString()} sessions · refreshed nightly, last ${u.toLocaleDateString([], { month: "short", day: "numeric" })} ${fmtTime(u)}`;
    } catch {
      $("#updated").textContent = "";
      $("#list").replaceChildren(el("div", { class: "empty" }, "Event data isn't available yet. It appears after the first nightly update runs."));
      return;
    }
    buildUI(); await setOrigin(); update(); loadFeeds();
  }
  init();
})();
