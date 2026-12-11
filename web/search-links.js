// Where a search result opens, from the app, verb and ids the server names (docs/search.md, "Opening a
// result"). A fixed table: an id that doesn't look like its app's, or an address that isn't http(s),
// gives null, and the row is shown without a link rather than with a guess.

const ID = /^[A-Za-z0-9._-]{1,64}$/;
const NUMBER = /^[0-9]{1,19}$/;
const ALBUM = /^[0-9a-f]{32}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MOMENT = /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)?)?$/;
const UID = /^[^\x00-\x1f\x7f]{1,255}$/;
const SHEETS = ["bill", "account", "plan"];
export const MAX_QUERY = 200;

const part = (value) => encodeURIComponent(value);
const fits = (pattern, value) => typeof value === "string" && pattern.test(value);
const words = (value) => typeof value === "string" && value.trim() !== "" && value.length <= 1000;

/** The address of a search in this page, with a bill's, account's or savings plan's sheet over it. */
export const searchHash = (q, sheet) =>
  `#search${q || sheet ? `/${part(q)}` : ""}${sheet ? `/${sheet.kind}/${part(sheet.id)}` : ""}`;

/** {q, sheet} of this page's address, read back; what isn't one is an empty search. */
export function readHash(hash) {
  const [tab, q = "", kind, id] = hash.replace(/^#/, "").split("/");
  if (tab !== "search") return { q: "", sheet: null };
  const text = (value) => {
    try {
      return decodeURIComponent(value ?? "");
    } catch {
      return "";
    }
  };
  const named = text(id);
  return { q: text(q).slice(0, MAX_QUERY), sheet: SHEETS.includes(kind) && ID.test(named) ? { kind, id: named } : null };
}

function webAddress(url) {
  if (typeof url !== "string" || url.length > 8192 || !/^https?:\/\//i.test(url)) return null;
  try {
    const parsed = new URL(url);
    return ["http:", "https:"].includes(parsed.protocol) && parsed.hostname ? parsed.href : null;
  } catch {
    return null;
  }
}

const TABLE = {
  "xrncal event": (o) => fits(UID, o.uid) && fits(MOMENT, o.at) && `xrncal://event/${part(o.uid)}?at=${part(o.at)}`,
  "xrncal day": (o) => fits(MOMENT, o.at) && `xrncal://day/${o.at.slice(0, 10)}`,
  "xrnimg album": (o) => fits(ALBUM, o.id) && `/xrnimg/#album/${o.id}`,
  "xrnimg place": (o) => fits(NUMBER, o.id) && `/xrnimg/#place/${o.id}`,
  "xrnimg day": (o) => fits(DAY, o.day) && `/xrnimg/#search/${o.day}`,
  "xrnimg search": (o) => words(o.q) && `/xrnimg/#search/${part(o.q)}`,
  "xrnnote search": (o) => words(o.q) && `/xrnnote/#search/${part(o.q)}`,
  "xrnhome item": (o) => fits(ID, o.id) && `/xrnhome/#/item/${part(o.id)}`,
  "xrnloop habit": (o) => fits(ID, o.id) && `/xrnloop/#/habit/${part(o.id)}`,
  "xrnmail thread": (o) => fits(UID, o.account) && fits(UID, o.thread) && `xrnmail://thread/${part(o.account)}/${part(o.thread)}`,
  "xrnins song": (o) => fits(NUMBER, o.id) && `/xrnins/#song/${o.id}`,
  "xrnins page": () => "/xrnins/",
};

/** {href, outside} for a result's `open`, or null. `outside` is a page of someone else's, which opens
 * beside this one. xrnwal has no page, so its things open over the search for [q]. */
export function linkFor(open, q) {
  if (!open || typeof open !== "object") return null;
  if (open.app === "web") {
    const href = open.verb === "open" ? webAddress(open.url) : null;
    return href && { href, outside: true };
  }
  if (open.app === "xrnwal") {
    return SHEETS.includes(open.verb) && fits(ID, open.id) ? { href: searchHash(q, { kind: open.verb, id: open.id }), outside: false } : null;
  }
  const key = `${open.app} ${open.verb}`;
  try {
    const href = Object.hasOwn(TABLE, key) && TABLE[key](open);
    return href ? { href, outside: false } : null;
  } catch {
    return null; // half an emoji in an id, which no address can hold
  }
}

/** [title] in pieces, [[text, whether it matched]], from the spans the server marked. */
export function pieces(title, marks) {
  const out = [];
  let at = 0;
  for (const [start, end] of marks ?? []) {
    if (!(start >= at && end > start && end <= title.length)) continue;
    if (start > at) out.push([title.slice(at, start), false]);
    out.push([title.slice(start, end), true]);
    at = end;
  }
  if (at < title.length) out.push([title.slice(at), false]);
  return out;
}
