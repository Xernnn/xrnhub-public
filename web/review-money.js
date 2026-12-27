// Money in Review: the month's, the year's and the financial year's look at the wallet, from the
// server's moneyReview (hublib/moneyreview.py). Figures only; each one opens the wallet page at what
// it counts, by the address the server gives it.

import { card, dayPlain, fill, h, money, showTip, withTip } from "./dom.js";
import { delta, monthColumns } from "./days-kit.js";

export const PERIODS = [["month", "Month"], ["year", "Year"], ["financialYear", "FY"]];
const KIND_NAMES = {
  accounts: "Accounts", people: "People", shares: "Shares", crypto: "Crypto", super: "Super", property: "Property",
  vehicle: "Vehicles", other: "Other",
};
// The wallet page's own routes only: "#/" and its path, nothing that could leave the page.
const ROUTE = /^#\/[A-Za-z0-9/=%._:-]*$/;

let picked = "month";

/** The wallet page's address for a figure, or null for anything that isn't one of its routes. */
export function walletHref(open) {
  return typeof open === "string" && ROUTE.test(open) ? `/xrnwal/${open}` : null;
}

/** [kids] as a link to the wallet page where the server said, else as they are. */
function linked(open, cls, ...kids) {
  const href = walletHref(open);
  return href ? h("a", { class: `mr-link ${cls}`.trim(), href }, kids) : h("span", { class: cls }, kids);
}

/** "+A$30" or "−A$30". */
export const signed = (cents, currency) => `${cents < 0 ? "−" : "+"}${money(Math.abs(cents), currency)}`;

function deltaText(now, before, currency, title) {
  const d = delta(now, before, { upIsGood: false, format: (v) => money(v, currency), title });
  return d && h("span", { class: `dt-delta ${d.tone}`, title: d.title }, d.text);
}

function figure(label, value, { open, tone = "", extra } = {}) {
  return linked(open, "mr-fig", h("div", { class: "dt-label" }, label),
    h("div", { class: `dt-value${tone ? ` ${tone}` : ""}` }, value, extra));
}

/** The figures of a period: spent, the budget, income, savings rate, days without spending, subscriptions. */
function figures(p, doc) {
  const cur = doc.currency;
  const left = p.budgetCents != null ? p.budgetCents - p.budgetSpentCents : null;
  const subs = doc.subscriptions;
  return h("div", { class: "money-figures mr-figures" },
    figure("Spent", money(p.spentCents, cur), { open: p.open.spent, extra: deltaText(p.spentCents, p.previous.spentCents, cur, p.previous.label) }),
    left != null && figure(left < 0 ? "Over" : "Left", money(Math.abs(left), cur), { open: p.open.budget, tone: left < 0 ? "warn" : "" }),
    figure("In", money(p.earnedCents, cur), { open: p.open.earned }),
    figure("Saved", p.savingsRate == null ? "–" : `${Math.round(p.savingsRate * 100)}%`, { open: p.open.savings, tone: p.savingsRate < 0 ? "warn" : "" }),
    p.days > 0 && figure("No spend", `${p.noSpendDays}/${p.days}`, { open: p.open.noSpend }),
    subs.count > 0 && figure("Subscriptions", money(p.kind === "month" ? subs.monthCents : subs.yearCents, cur), { open: subs.open }));
}

function spendBar(p) {
  if (p.budgetCents == null) return null;
  const used = p.budgetCents > 0 ? p.budgetSpentCents / p.budgetCents : p.budgetSpentCents > 0 ? 2 : 0;
  return h("div", { class: "spend-bar", role: "img", "aria-label": `${Math.round(used * 100)}% of the budget` },
    h("i", { class: used > 1 ? "over" : "", style: { width: `${Math.min(used, 1) * 100}%` } }));
}

/** What the period before (and a year before, for a month) spent, each against this one. */
function compared(p, cur) {
  const rows = [p.previous, p.lastYear].filter(Boolean);
  return h("div", { class: "mr-compare" }, rows.map((r) => h("div", { class: "mr-row" },
    h("span", { class: "clip" }, r.label),
    h("b", null, money(r.spentCents, cur)),
    deltaText(p.spentCents, r.spentCents, cur, r.label) ?? h("span"))));
}

/** A ranked list: a name, a bar against the largest, a figure; each row a link. */
function ranked(rows, { name, cents, text, open, note }) {
  const most = Math.max(...rows.map((r) => Math.abs(cents(r))), 1);
  return h("div", { class: "ranked money-rank mr-rank" }, rows.map((r) => linked(open(r), cents(r) < 0 ? "rank less" : "rank",
    h("span", { class: "clip" }, name(r), note && note(r) && h("small", null, ` ${note(r)}`)),
    h("div", { class: "rank-bar" }, h("i", { style: { width: `${(Math.abs(cents(r)) / most) * 100}%` } })),
    h("b", null, text(r)))));
}

function list(title, rows, how) {
  return rows.length > 0 && h("div", null, h("h3", null, title), ranked(rows, how));
}

function lists(p, cur) {
  const changed = { name: (r) => r.name, cents: (r) => r.changeCents, text: (r) => signed(r.changeCents, cur), open: (r) => r.open };
  const year = p.kind !== "month";
  return h("div", { class: "mr-lists" },
    list("Up", p.up, changed),
    list("Down", p.down, changed),
    year && list("Categories", p.categories.slice(0, 8), {
      name: (r) => r.name, cents: (r) => r.cents, open: (r) => r.open,
      text: (r) => `${r.share == null ? "–" : `${Math.round(r.share * 100)}%`}  ${money(r.cents, cur)}`,
    }),
    year && list("Shops", p.shops, { name: (r) => r.name, cents: (r) => r.cents, text: (r) => money(r.cents, cur), open: (r) => r.open }),
    list("Largest", p.largest, {
      name: (r) => r.title, note: (r) => dayPlain(r.day), cents: (r) => r.cents, text: (r) => money(r.cents, cur), open: (r) => r.open,
    }));
}

/** A year's months as columns, months not yet begun left out. */
function yearMonths(p, cur) {
  const months = (p.months ?? []).filter((m) => m.spentCents != null)
    .map((m) => ({ first: m.first, spentCents: m.budgetSpentCents, outsideCents: m.outsideCents, earnedCents: m.earnedCents }));
  if (months.length < 2) return null;
  return h("div", { class: "mr-months" }, monthColumns(months, { budget: p.budgetCents != null ? p.budgetCents / 12 : null, currency: cur, height: 120 }));
}

function switcher(redraw) {
  return h("div", { class: "ranges mr-switch", role: "group", "aria-label": "Period" }, PERIODS.map(([id, label]) =>
    h("button", { type: "button", "aria-pressed": String(id === picked), onclick: () => { picked = id; redraw(); } }, label)));
}

function moneyBody(doc) {
  const p = doc[picked];
  return [figures(p, doc), spendBar(p), compared(p, doc.currency), yearMonths(p, doc.currency), lists(p, doc.currency)];
}

// ---- net worth ---------------------------------------------------------------------------------

function worthBody(doc) {
  const p = doc[picked];
  const cur = doc.currency;
  const n = p.netWorth;
  const people = doc.people;
  return [
    n && h("div", { class: "money-figures mr-figures" },
      figure("Net worth", money(n.endCents, cur), { open: p.open.netWorth, extra: n.changeCents !== 0 && h("span", {
        class: `dt-delta ${n.changeCents > 0 ? "good" : "bad"}`, title: dayPlain(n.startDay),
      }, `${n.changeCents > 0 ? "▲" : "▼"} ${money(Math.abs(n.changeCents), cur)}`) }),
      people.toYouCents > 0 && figure("Owed to you", money(people.toYouCents, cur), { open: "#/accounts" }),
      people.byYouCents < 0 && figure("You owe", money(-people.byYouCents, cur), { open: "#/accounts" })),
    n && h("div", { class: "mr-kinds" }, n.byKind.map((k) => {
      const change = k.endCents - k.startCents;
      const row = linked(p.open.netWorth, "mr-row",
        h("span", { class: "clip" }, KIND_NAMES[k.kind] ?? k.kind),
        h("b", null, money(k.endCents, cur)),
        h("span", { class: `dt-delta ${change > 0 ? "good" : change < 0 ? "bad" : ""}` }, change === 0 ? "=" : signed(change, cur)));
      return withTip(row, () => showTip(row, KIND_NAMES[k.kind] ?? k.kind, [
        [money(k.startCents, cur), dayPlain(n.startDay)], [money(k.endCents, cur), dayPlain(n.endDay)]]));
    })),
    people.items.length > 0 && h("div", null, h("h3", null, "People"), ranked(people.items, {
      name: (r) => r.name, cents: (r) => r.cents, open: (r) => r.open, text: (r) => signed(r.cents, cur),
    })),
  ];
}

/** The two cards, Money and Net worth, which one switch sets to the month, the year or the financial year. */
export function moneyReviewCards(doc) {
  if (!doc) return [];
  const moneyBox = h("div", { class: "mr-body" });
  const worthBox = h("div", { class: "mr-body" });
  const label = h("span", { class: "side" });
  const span = h("span", { class: "side" });
  const head = h("div", { class: "card-head mr-head" }, h("h2", null, "Money"), label);
  const moneyCard = h("section", { class: "card mr-card", id: "review-money" }, head, moneyBox);
  const worth = card("Net worth", span, worthBox);
  worth.classList.add("mr-card");
  const redraw = () => {
    const p = doc[picked];
    label.textContent = p.label;
    span.textContent = p.netWorth ? `${dayPlain(p.netWorth.startDay)} – ${dayPlain(p.netWorth.endDay)}` : "";
    head.replaceChildren(h("h2", null, "Money"), label, switcher(redraw));
    fill(moneyBox, moneyBody(doc));
    fill(worthBox, worthBody(doc));
  };
  redraw();
  return [moneyCard, worth];
}

/** Which period the cards show, for the tests. */
export const pickedPeriod = () => picked;
export const pickPeriod = (id) => { picked = id; };
