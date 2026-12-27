// Today's links into the other apps, run with `node --test tests/web/*.test.mjs`.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { Element, answers, asked, opened, pressed } from "./fake-dom.mjs";
import { showToday } from "../../web/today.js";

const at = "2026-11-06T17:00:00+11:00";
const event = (uid, more = {}) => ({
  start: "2026-11-06T17:00", end: "2026-11-06T18:00", allDay: false, title: uid ?? "Plain", calendar: "Personal", color: null,
  ...(uid ? { open: { app: "xrncal", verb: "event", uid, at } } : {}), ...more,
});
const block = (name, more) => ({ name, usedMs: 0, limitMs: 0, opens: 0, opensLimit: 0, state: "open", needs: [], ...more });
const item = (id) => ({ app: "xrnhome", verb: "item", id });
const TODAY = {
  day: "2026-11-06", now: "2026-11-06T15:00", recent: [], nudges: [], nudgesOff: 0, money: null, health: null, mail: null, weather: null,
  habits: { items: [], done: 0, total: 0, writeTo: "/xrnloop/api/changes" },
  calendar: { ready: true, day: [], items: [
    event("holiday", { allDay: true, start: "2026-11-06T00:00", open: { app: "xrncal", verb: "event", uid: "holiday", at: "2026-11-06" } }),
    event("dinner"), event(null)] },
  countdowns: [{ title: "Essay", date: "2026-11-20", days: 14, color: null, open: { app: "xrncal", verb: "event", uid: "essay", at: "2026-11-20" } }],
  blocks: { hits: 0, items: [block("Videos", { limitMs: 1800000 }), block("Games", { needs: [{ text: "Read", habit: null, done: false }], state: "blocked" })] },
  home: { shopping: ["Milk", "Tea"], shoppingOpen: [item("7"), null], expiring: [{ name: "Eggs", days: 2, open: item("e-1") }, { name: "Rice", days: 3 }], items: 4 },
};
const later = (minute, more = {}) => ({ ...TODAY, now: `2026-11-06T15:${minute}`, ...more });
let view;
const links = () => view.all((el) => el.tagName === "A");
const link = (name) => links().find((el) => el.textContent.includes(name));

beforeEach(async () => {
  pressed.clear();
  opened.length = 0;
  view = new Element("main");
  document.body.replaceChildren(view);
  document.activeElement = null;
  answers(async () => TODAY);
  await showToday(view);
});

test("each thing opens in its own app, and what has no id is plain", () => {
  assert.deepEqual(links().map((el) => [el.className, el.getAttribute("href")]), [
    ["chip plain", "xrncal://event/holiday?at=2026-11-06"],
    ["row", "xrncal://event/dinner?at=2026-11-06T17%3A00%3A00%2B11%3A00"],
    ["chip plain", "xrncal://event/essay?at=2026-11-20"],
    ["limit ", "/xrnrule/"],
    ["gate", "/xrnrule/"],
    ["chip plain", "/xrnhome/#/item/7"],
    ["row", "/xrnhome/#/item/e-1"],
  ]);
  const plain = view.all((el) => ["row", "chip plain"].includes(el.className) && el.tagName !== "A");
  assert.deepEqual(plain.map((el) => el.tagName), ["DIV", "SPAN", "DIV"]); // the event, Tea and Rice
  link("Milk").click();
  assert.deepEqual(opened, ["/xrnhome/#/item/7"]);
});

test("the page's own refresh keeps the keyboard on its link", async () => {
  const before = link("dinner");
  before.focus();
  answers(async () => later("01", { calendar: { ...TODAY.calendar, items: [event("dinner")] } })); // the one before it is over
  await showToday(view);
  assert.equal(before.isConnected, false);
  assert.equal(document.activeElement, link("dinner"));
  // Two that go to the same page are told apart by their place.
  link("Games").focus();
  answers(async () => later("02", { blocks: { ...TODAY.blocks, hits: 1 } }));
  await showToday(view);
  assert.equal(document.activeElement, link("Games"));
});

test("a link held down is still there when it's let go of", async () => {
  const held = link("dinner");
  pressed.add(".today a:active");
  answers(async () => later("03"));
  await showToday(view);
  assert.equal(held.isConnected, true);
  pressed.clear();
  asked.length = 0;
  await showToday(view);
  assert.deepEqual(asked, ["api/today"]);
  assert.equal(held.isConnected, false);
});

const fortnight = (last) => [...Array(13).fill(null), last];
const HEALTH = {
  day: "2026-11-06", steps: 4321, sleep: null, resting: null, weight: null, updated: Date.parse("2026-11-06T14:50"),
  recent: { first: "2026-10-24", steps: fortnight(4321), asleep: fortnight(null), resting: fortnight(null), weightKg: fortnight(null) },
};
/** Today's tile called [name] with [more] in the answer: its figure and what is under it. */
async function tileOf(name, more) {
  answers(async () => ({ ...TODAY, ...more }));
  await showToday(view);
  const tile = view.byClass("dt-tile").find((el) => el.byClass("dt-label")[0].textContent === name);
  return tile && [tile.byClass("dt-value")[0].textContent, ...tile.byClass("dt-fig").map((el) => el.textContent)];
}

test("the distance and the energy burnt moving are under the steps, once they have come in", async () => {
  assert.deepEqual(await tileOf("Steps", { health: { ...HEALTH, distance: 3140, activeEnergy: 187 } }), ["4,321", "3.1 km", "187 kcal"]);
  assert.deepEqual(await tileOf("Steps", { health: { ...HEALTH, distance: null, activeEnergy: null } }), ["4,321"]);
});

test("the night and a nap are told apart, and a night alone reads as it did", async () => {
  const sleep = { day: "2026-11-06", minutes: 404, nap: 34, start: Date.parse("2026-11-05T23:00"), end: Date.parse("2026-11-06T05:10") };
  assert.deepEqual(await tileOf("Sleep", { health: { ...HEALTH, sleep } }), ["6h 10m night", "23:00–05:10", "34m nap"]);
  assert.deepEqual(await tileOf("Sleep", { health: { ...HEALTH, sleep: { ...sleep, minutes: 370, nap: 0 } } }), ["6h 10m", "23:00–05:10"]);
});

test("the cards left to review open xrnlrn, and a day with none has no tile", async () => {
  assert.deepEqual(await tileOf("Cards", { cards: { due: 26, new: 8, answered: 12 } }), ["34 left", "8 new", "12 done"]);
  assert.equal(links().find((el) => el.className === "dt-tile").getAttribute("href"), "/xrnlrn/");
  assert.deepEqual(await tileOf("Cards", { cards: { due: 0, new: 0, answered: 38 } }), ["0 left", "38 done"]);
  assert.equal(await tileOf("Cards", { cards: { due: 0, new: 0, answered: 0 } }), undefined);
  assert.equal(await tileOf("Cards", { cards: null }), undefined);
});
