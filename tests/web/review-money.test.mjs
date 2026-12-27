// Review's money cards (web/review-money.js), run with `node --test tests/web/*.test.mjs`. The review
// below is made up, in the shape hublib/moneyreview.py gives it.
import assert from "node:assert/strict";
import { test } from "node:test";

import "./fake-dom.mjs";
import { moneyReviewCards, pickPeriod, pickedPeriod, walletHref } from "../../web/review-money.js";

const within = (first, last) => `from=${first}/to=${last}`;

function period(kind, label, first, last, extra = {}) {
  return {
    kind, label, first, last, spentCents: 20000, budgetSpentCents: 12000, outsideCents: 8000, earnedCents: 50000,
    budgetCents: 15000, savingsRate: 0.6, days: 19, noSpendDays: 12,
    previous: { label: "Before", first, last, spentCents: 25000, earnedCents: 50000 },
    lastYear: kind === "month" ? { label: "A year ago", first, last, spentCents: 9000, earnedCents: 40000 } : null,
    netWorth: { startDay: "2026-10-31", endDay: "2026-11-20", startCents: 100000, endCents: 112000, changeCents: 12000,
      byKind: [{ kind: "accounts", startCents: 90000, endCents: 95000 }, { kind: "shares", startCents: 10000, endCents: 17000 }] },
    open: { spent: `#/filter/type=0/${within(first, last)}`, earned: `#/filter/type=1/${within(first, last)}`, budget: "#/budget",
      noSpend: "#/calendar", savings: "#/reports", netWorth: "#/accounts" },
    categories: [{ id: 3, name: "Household", cents: 3000, beforeCents: 0, changeCents: 3000, share: 0.15, open: `#/filter/type=0/category=3/${within(first, last)}` }],
    up: [{ id: 3, name: "Household", cents: 3000, beforeCents: 0, changeCents: 3000, share: 0.15, open: `#/filter/type=0/category=3/${within(first, last)}` }],
    down: [{ id: 5, name: "Transport", cents: 2400, beforeCents: 5000, changeCents: -2600, share: 0.12, open: "javascript:alert(1)" }],
    largest: [{ id: 3384576000000, title: "Supermarket", category: "Groceries", day: "2026-11-03", cents: 10000, open: "#/bill/3384576000000" }],
    ...extra,
  };
}

const DOC = {
  currency: "AUD",
  fyStartMonth: 7,
  month: period("month", "November 2026", "2026-11-01", "2026-11-30"),
  year: period("year", "2026", "2026-01-01", "2026-12-31", {
    months: [
      { first: "2026-10-01", last: "2026-10-31", spentCents: 1000, budgetSpentCents: 800, outsideCents: 200, earnedCents: 0, open: "#/filter/type=0/from=2026-10-01/to=2026-10-31" },
      { first: "2026-11-01", last: "2026-11-30", spentCents: 2000, budgetSpentCents: 2000, outsideCents: 0, earnedCents: 0, open: "#/filter/type=0/from=2026-11-01/to=2026-11-30" },
      { first: "2026-12-01", last: "2026-12-31", spentCents: null, budgetSpentCents: null, outsideCents: null, earnedCents: null, open: "#/filter/type=0/from=2026-12-01/to=2026-12-31" },
    ],
    shops: [{ name: "Noodle bar", cents: 6000, count: 1, open: "#/filter/q=Noodle%20bar/type=0/from=2026-01-01/to=2026-12-31" }],
  }),
  financialYear: period("financialYear", "FY 2026–27", "2026-07-01", "2027-06-30", { months: [], shops: [] }),
  subscriptions: { count: 2, yearCents: 29088, monthCents: 2424, open: "#/subscriptions", items: [] },
  people: { toYouCents: 3600, byYouCents: -2400, items: [
    { id: 3018700800001, name: "Kim", cents: 3600, open: "#/accounts/3018700800001" },
    { id: 3018700800000, name: "Sam", cents: -2400, open: "#/accounts/3018700800000" }] },
};

const links = (el) => el.all((x) => x.tagName === "A").map((a) => [a.textContent, a.getAttribute("href")]);

test("only the wallet page's own routes become links", () => {
  assert.equal(walletHref("#/filter/type=0/category=3/from=2026-11-01/to=2026-11-30"), "/xrnwal/#/filter/type=0/category=3/from=2026-11-01/to=2026-11-30");
  assert.equal(walletHref("#/bill/3384576000000"), "/xrnwal/#/bill/3384576000000");
  assert.equal(walletHref("#/filter/q=Noodle%20bar/type=0"), "/xrnwal/#/filter/q=Noodle%20bar/type=0");
  for (const bad of ["javascript:alert(1)", "#/a b", "#/<b>", "//elsewhere.example/#/", "https://a.example/#/", "#x", "", null, 7, undefined]) {
    assert.equal(walletHref(bad), null, String(bad));
  }
});

test("no review, no cards", () => {
  assert.deepEqual(moneyReviewCards(null), []);
  assert.deepEqual(moneyReviewCards(undefined), []);
});

test("the month's figures each open what they count", () => {
  pickPeriod("month");
  const [moneyCard, worth] = moneyReviewCards(DOC);
  const found = links(moneyCard);
  const to = (label) => found.find(([text]) => text.startsWith(label))?.[1];
  assert.equal(to("Spent"), "/xrnwal/#/filter/type=0/from=2026-11-01/to=2026-11-30");
  assert.equal(to("Left"), "/xrnwal/#/budget");
  assert.equal(to("In"), "/xrnwal/#/filter/type=1/from=2026-11-01/to=2026-11-30");
  assert.equal(to("Saved"), "/xrnwal/#/reports");
  assert.equal(to("No spend"), "/xrnwal/#/calendar");
  assert.equal(to("Subscriptions"), "/xrnwal/#/subscriptions");
  assert.equal(to("Household"), "/xrnwal/#/filter/type=0/category=3/from=2026-11-01/to=2026-11-30");
  assert.equal(to("Supermarket"), "/xrnwal/#/bill/3384576000000");
  // A route the page doesn't know is shown, never linked.
  assert.ok(moneyCard.textContent.includes("Transport"));
  assert.ok(!links(moneyCard).some(([text]) => text.startsWith("Transport")));
  assert.ok(moneyCard.textContent.includes("A year ago"));
  assert.ok(!moneyCard.textContent.includes("Shops"));
  const people = links(worth).filter(([, href]) => href.startsWith("/xrnwal/#/accounts/"));
  assert.deepEqual(people.map(([text]) => text.split(/[+−]/)[0]), ["Kim", "Sam"]);
  assert.ok(!moneyCard.all((x) => x.tagName === "A").some((a) => a.getAttribute("href").includes("javascript")));
  assert.ok(worth.textContent.includes("Owed to you"));
  assert.ok(worth.textContent.includes("You owe"));
});

test("the switch shows the year, and the cards keep it", () => {
  pickPeriod("month");
  const [moneyCard] = moneyReviewCards(DOC);
  const year = moneyCard.all((x) => x.tagName === "BUTTON").find((b) => b.textContent === "Year");
  year.emit("click");
  assert.equal(pickedPeriod(), "year");
  assert.equal(year.getAttribute("aria-pressed"), "false"); // that button was replaced; the new one is pressed
  const pressed = moneyCard.all((x) => x.tagName === "BUTTON").find((b) => b.getAttribute("aria-pressed") === "true");
  assert.equal(pressed.textContent, "Year");
  assert.ok(moneyCard.textContent.includes("2026"));
  assert.ok(moneyCard.textContent.includes("Shops"));
  assert.ok(moneyCard.textContent.includes("Noodle bar"));
  assert.equal(moneyCard.byClass("mc-col").length, 2); // December hasn't begun
  assert.ok(!moneyCard.textContent.includes("A year ago"));
  const [again] = moneyReviewCards(DOC);
  assert.ok(again.textContent.includes("Noodle bar"));
  pickPeriod("month");
});
