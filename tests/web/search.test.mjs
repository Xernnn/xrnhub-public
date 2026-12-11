// The Search page's own rules, run with `node --test tests/web/*.test.mjs`.
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { Element, answers, asked, onHash, opened, visit } from "./fake-dom.mjs";
import { linkFor, pieces, readHash, searchHash } from "../../web/search-links.js";
import { showSearch, stopSearch } from "../../web/search.js";

const HABIT = "0123456789abcdef0123456789abcdef";
const href = (open, q = "dent") => linkFor(open, q)?.href ?? null;
const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });

test("each target has one way to open", () => {
  assert.equal(href({ app: "xrncal", verb: "event", uid: "a/b?c@x", at: "2026-12-16T09:00:00+11:00" }),
    "xrncal://event/a%2Fb%3Fc%40x?at=2026-12-16T09%3A00%3A00%2B11%3A00");
  assert.equal(href({ app: "xrncal", verb: "day", at: "2026-12-16T09:00:00+11:00" }), "xrncal://day/2026-12-16");
  assert.equal(href({ app: "xrnimg", verb: "album", id: HABIT }), `/xrnimg/#album/${HABIT}`);
  assert.equal(href({ app: "xrnimg", verb: "place", id: "12", name: "Sydney" }), "/xrnimg/#place/12");
  assert.equal(href({ app: "xrnimg", verb: "day", day: "2026-12-16" }), "/xrnimg/#search/2026-12-16");
  assert.equal(href({ app: "xrnimg", verb: "search", q: "a/b c" }), "/xrnimg/#search/a%2Fb%20c");
  assert.equal(href({ app: "xrnnote", verb: "search", q: "plan" }), "/xrnnote/#search/plan");
  assert.equal(href({ app: "xrnhome", verb: "item", id: "1700-ab" }), "/xrnhome/#/item/1700-ab");
  assert.equal(href({ app: "xrnloop", verb: "habit", id: HABIT }), `/xrnloop/#/habit/${HABIT}`);
  assert.equal(href({ app: "xrnins", verb: "song", id: "7" }), "/xrnins/#song/7");
  assert.equal(href({ app: "xrnins", verb: "page" }), "/xrnins/");
  assert.equal(href({ app: "xrnwal", verb: "bill", id: "12" }, "a/b"), "#search/a%2Fb/bill/12");
  assert.deepEqual(linkFor({ app: "web", verb: "open", url: "https://a.example/x?y=1" }), { href: "https://a.example/x?y=1", outside: true });
});

test("what isn't one of those opens nothing", () => {
  for (const url of ["javascript:alert(1)", " javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "file:///etc/passwd",
    "ftp://a.example", "https://", "//a.example", "/xrnhub/", "about:blank", `https://a.example/${"x".repeat(9000)}`, 7, null, undefined]) {
    assert.equal(href({ app: "web", verb: "open", url }), null, String(url).slice(0, 40));
  }
  for (const open of [null, undefined, "xrnwal bill", {}, { app: "xrnwal", verb: "delete", id: "1" }, { app: "xrnwal", verb: "bill", id: "1/2" },
    { app: "xrnwal", verb: "bill", id: 1 }, { app: "xrnimg", verb: "album", id: "../x" }, { app: "xrnimg", verb: "place", id: "x" },
    { app: "xrnimg", verb: "day", day: "today" }, { app: "xrnimg", verb: "search", q: " " }, { app: "xrnhome", verb: "item", id: "a b" },
    { app: "xrncal", verb: "event", uid: "a\nb", at: "2026-12-16" }, { app: "xrncal", verb: "event", uid: "a", at: "2026-12-16&x=1" },
    { app: "xrncal", verb: "event", uid: "\ud83d", at: "2026-12-16" }, { app: "toString", verb: "" }, { app: "constructor", verb: "call" }]) {
    assert.equal(href(open), null, JSON.stringify(open));
  }
});

test("the address holds the search and what is open over it", () => {
  for (const q of ["", "dent", "a/b#c?d%20", "Đà Lạt 🎂", "100%"]) {
    assert.deepEqual(readHash(searchHash(q)), { q, sheet: null });
    assert.deepEqual(readHash(searchHash(q, { kind: "bill", id: "12" })), { q, sheet: { kind: "bill", id: "12" } });
  }
  assert.equal(searchHash(""), "#search");
  assert.deepEqual(readHash("#search/%E0%A4%A/bill/%"), { q: "", sheet: null });
  assert.deepEqual(readHash("#search/x/delete/1"), { q: "x", sheet: null });
  assert.deepEqual(readHash("#today"), { q: "", sheet: null });
  assert.equal(readHash(`#search/${"x".repeat(500)}`).q.length, 200);
});

test("the matched parts of a title", () => {
  assert.deepEqual(pieces("🎂 Dentist", [[3, 7]]), [["🎂 ", false], ["Dent", true], ["ist", false]]);
  assert.deepEqual(pieces("abc", []), [["abc", false]]);
  assert.deepEqual(pieces("abc", [[0, 3]]), [["abc", true]]);
  assert.deepEqual(pieces("abc", [[2, 9], [1, 1], [-1, 2]]), [["abc", false]]); // spans of something else
});

// ---- the page -------------------------------------------------------------------------------------------

const bill = (id, title = "Dental clean") => ({
  source: "money", kind: "bill", id: `bill/${id}`, title, sub: "Wed 2 Dec · Card", figure: "−$124.50", when: null, score: 900,
  marks: [[0, 4]], open: { app: "xrnwal", verb: "bill", id: String(id) },
});
const event = {
  source: "calendar", kind: "event", id: "c/d1", title: "<b>Dentist</b>", sub: "Wed 16 Dec 09:00", figure: null, when: "2026-12-16T09:00:00+11:00",
  score: 950, marks: [[3, 7]], open: { app: "xrncal", verb: "event", uid: "d1", at: "2026-12-16T09:00:00+11:00" },
};
const page = { source: "bookmarks", kind: "bookmark", id: "m1", title: "Run me", sub: "", figure: null, when: null, score: 850, marks: [], open: null };
const FOUND = {
  q: "dent", ready: true, took: 1, top: ["calendar:c/d1", "money:bill/1"],
  groups: [{ source: "calendar", count: 1, results: [event] }, { source: "money", count: 8, results: [1, 2, 3, 4, 5].map((n) => bill(n)) },
    { source: "bookmarks", count: 1, results: [page] }],
  jump: [{ app: "xrnimg", verb: "search", q: "dent" }],
};
let view;

const box = () => view.byClass("find-box")[0];
const rows = () => view.byClass("find-row").filter((el) => !el.classList.contains("off"));
const picked = () => rows().findIndex((el) => el.getAttribute("aria-selected") === "true");
const press = (key, more = {}) => box().emit("keydown", { key, ...more });
async function type(text) {
  box().value = text;
  box().emit("input");
  await pause(150);
}

beforeEach(async () => {
  view = new Element("main");
  document.body.replaceChildren(view);
  asked.length = opened.length = 0;
  location.hash = "#search";
  answers(async () => FOUND);
  onHash(() => showSearch(view));
  await showSearch(view);
});
afterEach(stopSearch);

test("typing searches once the keys stop, and the address follows", async () => {
  box().value = "d";
  box().emit("input");
  box().value = "de/nt";
  box().emit("input");
  assert.equal(location.hash, "#search/de%2Fnt");
  await pause(150);
  assert.deepEqual(asked, ["api/v1/search?q=de%2Fnt"]);
  assert.equal(document.activeElement, box());
});

test("titles are text, whatever is in them", async () => {
  await type("dent");
  const title = view.byClass("find-title")[0];
  assert.equal(title.textContent, "<b>Dentist</b>");
  assert.deepEqual(title.children.map((el) => [el.tagName, el.textContent]), [["B", "Dent"]]);
});

test("Top, the groups with their counts, and the searches to jump to", async () => {
  await type("dent");
  assert.deepEqual(view.byClass("find-group").map((el) => el.getAttribute("aria-label")),
    ["Top", "Calendar", "Money", "Bookmarks", "Search in an app"]);
  assert.deepEqual(view.byClass("find-count").map((el) => el.textContent), ["1", "8", "1"]);
  const off = view.byClass("off");
  assert.deepEqual(off.map((el) => [el.tagName, el.getAttribute("href"), el.getAttribute("aria-disabled")]), [["DIV", null, "true"]]);
});

test("the arrows, Tab and Enter", async () => {
  await type("dent");
  assert.equal(picked(), 0);
  press("ArrowUp");
  assert.equal(picked(), 0);
  press("ArrowDown");
  press("ArrowDown");
  assert.equal(picked(), 2); // past Top, into Calendar
  assert.equal(box().getAttribute("aria-activedescendant"), rows()[2].id);
  press("Tab");
  assert.equal(picked(), 3); // Money
  press("Tab");
  assert.equal(rows()[picked()].getAttribute("href"), "/xrnimg/#search/dent"); // Bookmarks has nothing to open
  assert.equal(press("Tab").prevented, false); // the last: Tab goes on as it always does
  press("Tab", { shiftKey: true });
  assert.equal(picked(), 3);
  press("ArrowUp");
  press("Enter");
  assert.deepEqual(opened, ["xrncal://event/d1?at=2026-12-16T09%3A00%3A00%2B11%3A00"]);
  assert.equal(press("Enter", { isComposing: true }).prevented, false); // an input method's own Enter
});

test("Enter before the answer opens what it finds first", async () => {
  box().value = "dent";
  box().emit("input");
  press("Enter");
  assert.deepEqual(opened, []);
  await pause(10);
  assert.equal(opened.length, 1);
  assert.equal(asked.length, 1);
});

test("Escape clears the box, the results and the address", async () => {
  await type("dent");
  press("Escape");
  assert.deepEqual([box().value, location.hash, view.byClass("find-list")[0].childNodes.length], ["", "#search", 0]);
});

test("+N shows the rest of one source", async () => {
  await type("dent");
  const more = view.byClass("find-more")[0];
  assert.equal(more.textContent, "+3");
  answers(async () => ({ ...FOUND, groups: [{ source: "money", count: 8, results: [1, 2, 3, 4, 5, 6, 7, 8].map((n) => bill(n)) }] }));
  more.click();
  await pause(10);
  assert.equal(asked.at(-1), "api/v1/search?q=dent&source=money&limit=50");
  assert.equal(view.byClass("find-more").length, 0);
  assert.equal(rows().filter((el) => el.getAttribute("href")?.startsWith("#search/dent/bill/")).length, 9); // with Top's
});

test("an older answer doesn't replace a newer one", async () => {
  let first;
  answers((path) => (path.endsWith("=slow") ? new Promise((done) => { first = () => done({ ...FOUND, groups: [], jump: [] }); }) : FOUND));
  await type("slow");
  await type("dent");
  first();
  await pause(10);
  assert.ok(rows().length > 0);
});

test("nothing found, and no server", async () => {
  answers(async () => ({ ...FOUND, groups: [], top: [], jump: [] }));
  await type("zzz");
  assert.equal(view.byClass("find-none")[0].textContent, "No results");
  answers(async () => { throw new TypeError("no network"); });
  await type("zzzz");
  assert.equal(view.byClass("find-none")[0].textContent, "Offline");
  answers(async () => 503);
  await type("zzzzz");
  assert.equal(view.byClass("find-none")[0].textContent, "Offline");
});

test("a bill opens over the page, and closing it goes back to the search", async () => {
  await type("dent");
  answers(async () => ({ currency: "AUD", transactions: [{
    id: 1, at: "2026-12-02T12:00:00+11:00", type: "expense", amountCents: 12450, currency: "AUD", category: "Teeth", parentCategory: "Health",
    account: "Card", note: "<i>Dental</i> clean", tags: ["claimable"] }] }));
  rows().find((el) => el.getAttribute("href") === "#search/dent/bill/1").click();
  await pause(10);
  assert.equal(asked.at(-1), "api/v1/money/transactions?id=1");
  const dialog = document.body.children.find((el) => el.tagName === "DIALOG");
  assert.equal(dialog.all((el) => el.tagName === "H2")[0].textContent, "<i>Dental</i> clean");
  assert.match(dialog.byClass("find-amount")[0].textContent, /^−\$124\.50$/);
  assert.deepEqual(dialog.byClass("find-fact").map((el) => el.children[1].textContent).slice(1), ["Health · Teeth", "Card", "claimable"]);
  dialog.close();
  await pause(1);
  assert.equal(location.hash, "#search/dent");
  assert.equal(document.body.children.length, 1);
  assert.equal(view.byClass("find-title").length > 0, true); // what was found is still there
});

test("Back closes the sheet and keeps the search", async () => {
  await type("dent");
  const before = asked.length;
  answers(async () => ({ currency: "AUD", transactions: [] }));
  visit("#search/dent/bill/1");
  await pause(10);
  visit("#search/dent");
  await pause(10);
  assert.equal(document.body.children.length, 1);
  assert.deepEqual(asked.slice(before), ["api/v1/money/transactions?id=1"]);
});

test("it asks again while the server is still reading", async () => {
  answers(async () => ({ ...FOUND, ready: false }));
  await type("dent");
  press("ArrowDown");
  answers(async () => FOUND);
  await pause(1100);
  assert.equal(asked.length, 2);
  assert.equal(picked(), 1); // the picked row stays picked
});

// ---- this laptop's mail, in the laptop window ----------------------------------------------------------------

const letter = (n, score) => ({
  source: "mail", kind: "thread", id: `t${n}`, title: `Dentist letter ${n}`, sub: "Reception · 2 Dec", figure: null, when: null, score,
  marks: [[0, 4]], open: { app: "xrnmail", verb: "thread", account: "alex@example.com", thread: `<a${n}@x>` },
});

test("mail takes its place among the rest by the same scores", async () => {
  const asks = [];
  globalThis.xrnhubMail = { search: async (q, limit) => {
    asks.push([q, limit]);
    return { source: "mail", count: 7, results: [letter(1, 1000), letter(2, 920), letter(3, 910)] };
  } };
  try {
    await type("dent");
    assert.deepEqual(asks, [["dent", 5]]);
    assert.deepEqual(view.byClass("find-group").map((el) => el.getAttribute("aria-label")).slice(0, 3), ["Top", "Mail", "Calendar"]);
    assert.deepEqual(view.byClass("find-group")[0].byClass("find-title").map((el) => el.textContent),
      ["Dentist letter 1", "<b>Dentist</b>", "Dentist letter 2", "Dental clean"]);
    assert.equal(rows()[0].getAttribute("href"), "xrnmail://thread/alex%40example.com/%3Ca1%40x%3E");
    assert.ok(asked.every((path) => !path.includes("mail")), "nothing about mail is asked of the server");
    view.byClass("find-more")[0].click();
    await pause(10);
    assert.deepEqual(asks.at(-1), ["dent", 50]);
  } finally {
    delete globalThis.xrnhubMail;
  }
});

test("mail that comes late doesn't move the picked row, and shows without a server", async () => {
  let arrive;
  globalThis.xrnhubMail = { search: () => new Promise((done) => { arrive = () => done({ source: "mail", count: 1, results: [letter(1, 1000)] }); }) };
  try {
    await type("dent");
    press("Tab");
    const before = rows()[picked()].key;
    arrive();
    await pause(10);
    assert.equal(view.byClass("find-group")[1].getAttribute("aria-label"), "Mail");
    assert.equal(rows()[picked()].key, before);

    answers(async () => { throw new TypeError("no network"); });
    await type("dentist");
    arrive();
    await pause(10);
    assert.equal(view.byClass("find-none")[0].textContent, "Offline");
    assert.equal(view.byClass("find-title").length, 1);
  } finally {
    delete globalThis.xrnhubMail;
  }
});
