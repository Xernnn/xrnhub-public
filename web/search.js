// The Search page: one box over every app's data (docs/search.md). What's typed stays in the box and
// this page's address. The focus stays in the box too: the arrows move a picked row, Enter opens it.

import { SignedOut, api, fill, getJson, h, svg } from "./dom.js";
import { MAX_QUERY, linkFor, pieces, readHash, searchHash } from "./search-links.js";
import { serviceLogo } from "./serverkit.js";

const WAIT_MS = 120; // without a key, before it's searched for
const AGAIN_MS = 1000; // while the server is still reading something
const AGAIN_TIMES = 20;
const GROUP = 5; // results a source
const MOST = 50; // and at most, with "+N"
// Each source: the app whose tile heads it, and its name.
const SOURCES = {
  calendar: ["calendar", "Calendar"], money: ["xrnwal", "Money"], home: ["xrnhome", "Home"], habits: ["xrnloop", "Habits"],
  bookmarks: ["xrnmark", "Bookmarks"], tabs: ["xrnmark", "Tabs"], photos: ["xrnimg", "Photos"], songs: ["xrnins", "Songs"],
  mail: ["xrnmail", "Mail"],
};

const NOTHING = { groups: [], top: [], jump: [] };
const TOP = 4; // the best overall, at most TOP_EACH from one source, as the server does (hublib/find.py)
const TOP_EACH = 2;

let page = null; // the one showing: its elements, the query and what was found

const tile = (app) => {
  const logo = serviceLogo(app);
  logo?.classList.add("find-tile");
  return logo;
};

/** This laptop's mail, which only the laptop window can ask for (desktop/mail.js) and which never goes
 * near the server; null everywhere else. */
const laptopMail = async (q, limit) => (await globalThis.xrnhubMail?.search(q, limit).catch(() => null)) ?? null;

const lens = () => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: "find-lens" },
  svg("circle", { cx: 10.5, cy: 10.5, r: 6.5 }), svg("path", { d: "m15.5 15.5 5 5" }));

// ---- rows ----------------------------------------------------------------------------------------------

/** One row: a link when there's something to open, dimmed when there isn't. [key] is its own, to find it
 * again when the page is drawn anew. */
function row(open, key, label, ...inside) {
  const link = linkFor(open);
  const el = h(link ? "a" : "div", {
    class: link ? "find-row" : "find-row off", role: "option", "aria-selected": "false", "aria-label": label, tabindex: "-1",
    href: link?.href, target: link?.outside ? "_blank" : null, rel: link?.outside ? "noopener noreferrer" : null,
    "aria-disabled": link ? null : "true",
  }, inside);
  el.key = key;
  if (link) page.rows.push(el);
  return el;
}

function resultRow(r, withTile) {
  return row(r.open, `${withTile ? "top" : "in"} ${r.source}:${r.id}`, null,
    withTile && tile(SOURCES[r.source]?.[0]),
    h("span", { class: "find-text" },
      h("span", { class: "find-title" }, pieces(r.title, r.marks).map(([text, hit]) => (hit ? h("b", null, text) : text))),
      r.sub && h("span", { class: "find-sub" }, r.sub)),
    r.figure != null && h("span", { class: "find-figure" }, r.figure));
}

function section(head, label, rows) {
  page.groups.push(page.rows.length);
  return h("section", { class: "card find-group", role: "group", "aria-label": label }, head && h("div", { class: "find-head" }, head), rows());
}

function groupCard(group) {
  const [app, name] = SOURCES[group.source];
  const more = group.count - group.results.length;
  return section([tile(app), h("h2", null, name), h("span", { class: "find-count" }, group.count.toLocaleString())], name, () => [
    group.results.map((r) => resultRow(r, false)),
    more > 0 && group.results.length < MOST && moreRow(group, Math.min(more, MOST - group.results.length)),
  ]);
}

/** "+12": the rest of one source, in its place. */
function moreRow(group, count) {
  const el = h("button", {
    type: "button", class: "find-row find-more", role: "option", "aria-selected": "false", tabindex: "-1",
    onclick: () => showRest(group.source),
  }, `+${count}`);
  el.key = `more ${group.source}`;
  page.rows.push(el);
  return el;
}

/** The apps whose own search takes it further, each with what was typed. */
function jumpCard(jumps) {
  return section(null, "Search in an app", () => jumps.map((j) => row(j, `jump ${j.app}`, `${j.app}: ${j.q}`,
    tile(j.app), h("span", { class: "find-text" }, h("span", { class: "find-title" }, j.q)), lens())));
}

// ---- drawing ----------------------------------------------------------------------------------------------

/** The server's answer with this laptop's mail among it, by the same scores. */
export function withMail(doc, mail) {
  if (!mail) return doc;
  const best = (group) => group.results[0]?.score ?? 0;
  const found = new Map([...doc.groups, mail].flatMap((g) => g.results.map((r) => [`${r.source}:${r.id}`, r])));
  const top = [...doc.top, ...mail.results.slice(0, TOP_EACH).map((r) => `mail:${r.id}`)];
  // Sorting keeps the order of equals, which is the server's own.
  return {
    ...doc,
    groups: [...doc.groups, mail].sort((a, b) => best(b) - best(a)),
    top: top.sort((a, b) => (found.get(b)?.score ?? 0) - (found.get(a)?.score ?? 0)).slice(0, TOP),
  };
}

/** Puts what was found on the page. The row picked by hand stays picked when it's drawn again, as more
 * comes in; until then that's the first. */
function draw(mine) {
  const doc = withMail(mine.hub ?? NOTHING, mine.mail);
  const at = mine.moved ? mine.at : 0;
  const kept = mine.moved ? mine.rows[at]?.key : null;
  page.rows = [];
  page.groups = [];
  const groups = doc.groups.filter((g) => SOURCES[g.source]);
  const found = new Map(groups.flatMap((g) => g.results.map((r) => [`${r.source}:${r.id}`, r])));
  const top = groups.length > 1 ? doc.top.map((key) => found.get(key)).filter(Boolean) : [];
  fill(page.list,
    top.length > 0 && section([h("h2", null, "Top")], "Top", () => top.map((r) => resultRow(r, true))),
    groups.map(groupCard),
    !mine.hub && h("p", { class: "find-none", role: "status" }, "Offline"),
    mine.hub && groups.length === 0 && h("p", { class: "find-none", role: "status" }, "No results"),
    doc.jump.length > 0 && jumpCard(doc.jump));
  page.rows.forEach((el, i) => {
    el.id = `find-${i}`;
  });
  const again = page.rows.findIndex((el) => el.key === kept);
  pick(again < 0 ? Math.min(at, page.rows.length - 1) : again, false);
}

function clear() {
  page.rows = [];
  page.groups = [];
  page.hub = page.mail = null;
  fill(page.list);
  pick(-1);
}

function pick(index, show = true) {
  page.rows[page.at]?.setAttribute("aria-selected", "false");
  page.at = index;
  const el = page.rows[index];
  el?.setAttribute("aria-selected", "true");
  if (el) page.box.setAttribute("aria-activedescendant", el.id);
  else page.box.removeAttribute("aria-activedescendant");
  page.box.setAttribute("aria-expanded", String(page.rows.length > 0));
  if (el && show) el.scrollIntoView({ block: "nearest" });
}

// ---- asking -----------------------------------------------------------------------------------------------

/** Searches for what's in the box, a moment after the last key. */
function typed() {
  const mine = page;
  mine.q = mine.box.value;
  history.replaceState(null, "", searchHash(mine.q));
  stop(mine);
  if (!mine.q.trim()) {
    clear();
    return;
  }
  mine.waiting = setTimeout(() => ask(mine), WAIT_MS);
}

function stop(mine) {
  clearTimeout(mine.waiting);
  mine.waiting = 0;
  mine.asking?.abort();
  mine.asking = null;
  mine.openFirst = false;
  mine.moved = false;
}

/** Mail comes in beside the server's answer, and waits for it to be drawn. */
async function askMail(mine, q) {
  const asked = mine.askedMail = {};
  mine.mail = null;
  const mail = await laptopMail(q, GROUP);
  if (mine !== page || mine.askedMail !== asked || !mine.q.trim()) return;
  mine.mail = mail;
  if (mail && !mine.asking && !mine.openFirst) draw(mine);
}

async function ask(mine, times = 0) {
  clearTimeout(mine.waiting);
  mine.waiting = 0;
  mine.asking?.abort();
  const asking = mine.asking = new AbortController();
  if (!times) askMail(mine, mine.q);
  let doc = null;
  try {
    doc = await (await api(`api/v1/search?q=${encodeURIComponent(mine.q)}`, { signal: asking.signal })).json();
  } catch (e) {
    if (e instanceof SignedOut || asking.signal.aborted) return;
  }
  if (mine !== page || mine.asking !== asking) return; // another search, or another page, since
  mine.asking = null;
  mine.hub = doc;
  draw(mine);
  if (mine.openFirst) {
    mine.openFirst = false;
    page.rows[0]?.click();
  }
  if (doc && !doc.ready && times < AGAIN_TIMES) mine.waiting = setTimeout(() => ask(mine, times + 1), AGAIN_MS);
}

async function showRest(source) {
  const mine = page;
  const { hub, mail } = mine;
  const all = source === "mail" ? await laptopMail(mine.q, MOST)
    : (await getJson(`api/v1/search?q=${encodeURIComponent(mine.q)}&source=${source}&limit=${MOST}`).catch(() => null))?.groups[0];
  if (mine !== page || mine.hub !== hub || mine.mail !== mail || !all) return;
  if (source === "mail") mine.mail = all;
  else mine.hub = { ...hub, groups: hub.groups.map((g) => (g.source === source ? all : g)) };
  // The first of the rest takes the place of "+N".
  mine.at = mine.rows.findIndex((el) => el.key === `more ${source}`);
  mine.moved = true;
  draw(mine);
  mine.box.focus();
}

// ---- keys -------------------------------------------------------------------------------------------------

function key(event) {
  if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  const { rows, groups, at } = page;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    page.moved = true;
    if (rows.length) pick(Math.max(0, Math.min(rows.length - 1, at + (event.key === "ArrowDown" ? 1 : -1))));
  } else if (event.key === "Tab") {
    // To the next group, or back one; past either end Tab goes where it always does.
    const starts = [...new Set(groups)].filter((start) => start < rows.length);
    const next = event.shiftKey ? starts.findLast((start) => start < at) : starts.find((start) => start > at);
    if (next === undefined) return;
    event.preventDefault();
    page.moved = true;
    pick(next);
  } else if (event.key === "Enter") {
    event.preventDefault();
    if (page.waiting || page.asking) {
      // Typed faster than it's found: what this finds first is what was meant.
      if (page.waiting) ask(page);
      page.openFirst = true;
    } else rows[at]?.click();
  } else if (event.key === "Escape") {
    event.preventDefault();
    page.box.value = "";
    typed();
  }
}

/** Ctrl+K or "/" from anywhere on the hub. */
export function focusSearch() {
  if (!page?.box.isConnected) return;
  page.box.focus();
  page.box.select();
}

// ---- the page ----------------------------------------------------------------------------------------------

function build(view) {
  const list = h("div", { class: "find-list", role: "listbox", id: "find-list", "aria-label": "Results" });
  const box = h("input", {
    class: "find-box", type: "search", role: "combobox", "aria-label": "Search", "aria-controls": "find-list", "aria-expanded": "false",
    "aria-autocomplete": "list", maxlength: String(MAX_QUERY), autocomplete: "off", autocapitalize: "none", autocorrect: "off", spellcheck: "false",
    enterkeyhint: "search", oninput: typed, onkeydown: key,
  });
  page = { view, box, list, q: "", rows: [], groups: [], at: -1, moved: false, hub: null, mail: null, waiting: 0, asking: null, askedMail: null, openFirst: false };
  fill(view, h("div", { class: "find" }, h("label", { class: "find-field" }, lens(), box), list));
}

/** The page at its address: called when it opens, and again whenever the address changes (Back, a link). */
export async function showSearch(view) {
  if (page?.view !== view) {
    if (page) stopSearch();
    build(view);
  }
  const { q } = readHash(location.hash);
  if (q !== page.q) {
    stop(page);
    page.q = page.box.value = q;
    if (q.trim()) ask(page);
    else clear();
  }
  // Not on a touch screen, where it would bring the keyboard up over what was found.
  if (!q || matchMedia("(hover: hover)").matches) page.box.focus();
}

/** Another page is showing, or the sign-in: nothing here answers any more. */
export function stopSearch() {
  if (!page) return;
  const mine = page;
  page = null;
  stop(mine);
}
