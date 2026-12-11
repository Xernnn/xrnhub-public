// The laptop helper opens a result by a table of its own (launcher/xrn-search), which has to say what
// the Search page's does (web/search-links.js).
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { MAX_QUERY, linkFor } from "../../web/search-links.js";

const helper = fileURLToPath(new URL("../../launcher/xrn-search", import.meta.url));
const PROGRAM = `
import importlib.machinery, importlib.util, json, sys
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("xrn_search", sys.argv[1])
helper = importlib.util.module_from_spec(importlib.util.spec_from_loader("xrn_search", loader))
loader.exec_module(helper)
print(json.dumps([helper.target(o) for o in json.load(sys.stdin)]))
`;

const strings = ["", "1", "lamp-1", "a".repeat(32), "a".repeat(64), "a".repeat(65), "0123456789012345678", "../x", "a b", "a/b", "a\nb", "é#?%", "\ud83c", "2026-12-16",
  "2026-12-16T09:00:00+11:00", "2026-12-16T09:00", "16 Dec", "x".repeat(255), "x".repeat(256), "dentist & co", "  ", "đà lạt", "alex@example.com", null, 7, ["1"], {}];
const urls = ["https://example.com", "HTTP://example.com/a?b=c#d", "https://example.com:8080/%C4%91/đ?q=đ", "https://đà.example/", "https://alex:pw@example.com/", "javascript:alert(1)",
  "file:///etc/passwd", "//example.com", "https://", "https://a b", `https://example.com/${"x".repeat(8200)}`, "xrncal://day/2026-12-16", "--help", null, 7];
const kinds = [["xrncal", "event"], ["xrncal", "day"], ["xrnimg", "album"], ["xrnimg", "place"], ["xrnimg", "day"], ["xrnimg", "search"], ["xrnnote", "search"], ["xrnhome", "item"],
  ["xrnloop", "habit"], ["xrnins", "song"], ["xrnins", "page"], ["xrnmail", "thread"], ["xrnwal", "bill"], ["xrnwal", "account"], ["xrnwal", "plan"], ["xrnwal", "page"], ["evil", "open"],
  ["__proto__", "x"], [null, 7]];

// What a browser would mend, the helper doesn't open: xdg-open gets an address as it was written.
const mended = ["https:///x", "https://example.com/a\nb", " https://example.com", "https:example.com"].map((url) => ({ app: "web", verb: "open", url }));

const cases = [null, "x", 7, {}, [],
  ...kinds.flatMap(([app, verb]) => strings.map((s) => ({ app, verb, id: s, uid: s, at: s, day: s, q: s, account: s, thread: s }))),
  ...strings.map((at) => ({ app: "xrncal", verb: "event", uid: "dent@example.com", at })),
  ...urls.map((url) => ({ app: "web", verb: "open", url }))];

test("the helper opens what the Search page links to, and nothing it doesn't", () => {
  const ran = spawnSync("python3", ["-I", "-c", PROGRAM, helper], { input: JSON.stringify([...cases, ...mended]), encoding: "utf8" });
  assert.equal(ran.status, 0, ran.stderr);
  const found = JSON.parse(ran.stdout);
  assert.deepEqual(found.splice(cases.length), mended.map(() => null));
  let links = 0;
  cases.forEach((open, i) => {
    const link = linkFor(open, ""); // its sheets come up over an empty search
    const what = JSON.stringify(open)?.slice(0, 200);
    if (!link) return assert.equal(found[i], null, what);
    links += 1;
    const [kind, where] = found[i] ?? [];
    if (link.outside) {
      assert.equal(kind, "web", what);
      assert.equal(new URL(where).href, new URL(open.url).href.replaceAll("'", "%27"), what);
    } else {
      const href = link.href.startsWith("#") ? `/xrnhub/${link.href}` : link.href;
      assert.equal(kind, href.startsWith("/") ? "hub" : "link", what);
      // Another app's search is told at most a query's length, in one line.
      const most = open.verb === "search" ? `/${open.app}/#search/`.length + MAX_QUERY : Infinity;
      assert.equal(decodeURIComponent(where), decodeURIComponent(href).replaceAll("\n", " ").slice(0, most), what);
    }
  });
  assert.ok(links > 60, `${links} links`);
});
