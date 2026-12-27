// One day's sheet, run with `node --test tests/web/*.test.mjs`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { answers } from "./fake-dom.mjs";
import { openDay } from "../../web/day.js";

const DAY = {
  day: "2026-11-04", habits: { items: [], writeTo: "/xrnloop/api/changes" }, calendar: { ready: true, items: [] }, health: null,
  log: [{ at: Date.parse("2026-11-04T12:00"), app: "xrnwal", kind: "spent", title: "Lunch", cents: 900 }],
};
const only = { first: "2026-11-04", last: "2026-11-04" };

test("the day's spending is added up over what happened, and an older server's day has none", async () => {
  const head = async (doc) => {
    answers(async () => doc);
    document.body.replaceChildren();
    await openDay(DAY.day, only);
    return document.body.byClass("log-head")[0].textContent;
  };
  assert.match(await head({ ...DAY, spentCents: 4150 }), /^Also\D*41\.50 spent$/);
  assert.equal(await head({ ...DAY, spentCents: null }), "Also");
  assert.equal(await head(DAY), "Also");
});
