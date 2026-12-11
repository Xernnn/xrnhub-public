// The laptop's search panel: what it shows, worked out in launcher/omarchy-plugin/SearchModel.js, and
// what its QML may do with a stranger's words.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const plugin = new URL("../../launcher/omarchy-plugin/", import.meta.url);
const source = (name) => readFileSync(new URL(name, plugin), "utf8");
const model = vm.createContext({});
vm.runInContext(source("SearchModel.js").replace(/^\.pragma library$/m, ""), model);
const plain = (value) => JSON.parse(JSON.stringify(value));

const result = (source, id, score, more = {}) => ({ source, id, title: `${source} ${id}`, sub: "", figure: null, score, marks: [], open: { app: source, verb: "x", id }, ...more });
const group = (source, ...scores) => ({ source, count: scores.length, results: scores.map((score, i) => result(source, String(i + 1), score)) });
const said = (from, groups, jump = []) => model.read(JSON.stringify({ id: 1, from, offline: false, groups, jump }));
const keys = (rows) => plain(rows).map((r) => r.key);

test("a question has two letters at least, and is one line", () => {
  for (const [typed, asked] of [["", ""], ["d", ""], [" d ", ""], ["🎂", ""], ["de", "de"], ["  dent  ist ", "dent ist"], ["đà", "đà"], ["x".repeat(300), "x".repeat(200)]]) {
    assert.equal(model.question(typed), asked, typed);
  }
});

test("a line that isn't an answer is none", () => {
  for (const line of ["", "x", "null", "7", "[]", "{}", '{"id": "1", "from": "mail"}', '{"id": 1, "from": "other"}']) assert.equal(model.read(line), null, line);
  assert.deepEqual(plain(model.read('{"id": 1, "from": "hub", "groups": 7}')), { id: 1, from: "hub", offline: false, groups: [], jump: [] });
});

test("the nine best of all, three of one source at most, then where else to look", () => {
  const hub = said("hub", [group("calendar", 1150, 900, 800, 700), group("money", 650, 640, 630), group("home", 600), group("songs", 500, 400), group("evil", 9999)],
    [{ app: "xrnimg", verb: "search", q: "dent" }, { app: "xrnnote", verb: "search", q: "dent" }]);
  const mail = said("mail", [group("mail", 850, 750, 645, 10)], [{ app: "xrnmail", verb: "search", q: "dent" }]);
  const rows = model.rows(mail, hub);
  assert.deepEqual(keys(rows), ["calendar 1", "calendar 2", "mail 1", "calendar 3", "mail 2", "money 1", "mail 3", "money 2", "money 3", "in xrnnote", "in xrnimg", "in xrnmail"]);
  assert.deepEqual(plain(rows).slice(-1)[0], { key: "in xrnmail", tile: "xrnmail", jump: "dent", pieces: [], sub: "", figure: "", open: { app: "xrnmail", verb: "search", q: "dent" } });
  assert.equal(rows[0].tile, "xrncal");
  assert.deepEqual(keys(model.rows(null, null)), []);
  assert.deepEqual(keys(model.rows(mail, null)), ["mail 1", "mail 2", "mail 3", "in xrnmail"]);
});

test("a tie goes by the hub's order of sources", () => {
  const hub = said("hub", [group("songs", 600, 600), group("home", 600)]);
  assert.deepEqual(keys(model.rows(said("mail", [group("mail", 600)]), hub)), ["home 1", "songs 1", "songs 2", "mail 1"]);
  const hubs = /^SOURCES = \((.*)\)$/m.exec(readFileSync(new URL("../../server/hublib/find.py", import.meta.url), "utf8"))[1];
  assert.deepEqual(plain(model.ORDER), [...hubs.matchAll(/"(\w+)"/g)].map((m) => m[1]).filter((s) => s !== "notes"));
});

test("rows that come late go round the selected one, which stays what it is and where it is", () => {
  const mail = said("mail", [group("mail", 850, 750, 650)], [{ app: "xrnmail", verb: "search", q: "dent" }]);
  const hub = said("hub", [group("calendar", 1150, 900), group("money", 800)], [{ app: "xrnimg", verb: "search", q: "dent" }]);
  const first = model.rows(mail, null);
  const all = model.rows(mail, hub);
  assert.deepEqual(keys(all), ["calendar 1", "calendar 2", "mail 1", "money 1", "mail 2", "mail 3", "in xrnimg", "in xrnmail"]);
  for (const index of [0, 1, 2]) {
    const placed = model.settle(all, first, index);
    assert.equal(placed.index, index);
    assert.equal(placed.rows[index].key, first[index].key);
    assert.deepEqual([...keys(placed.rows)].sort(), [...keys(all)].sort());
    const rest = (rows) => keys(rows).filter((k) => k !== first[index].key);
    assert.deepEqual(rest(placed.rows), rest(all));
  }
  // One of the jumps stays selected, and last.
  const jump = model.settle(all, first, 3);
  assert.deepEqual([keys(jump.rows), jump.index], [keys(all), 7]);
  assert.deepEqual(plain(model.settle(all, [], -1)), plain({ rows: all, index: 0 }));
});

test("the selected row stays even where better ones would push it out", () => {
  const mail = said("mail", [group("mail", 100)]);
  const hub = said("hub", [group("calendar", 900, 900, 900), group("money", 800, 800, 800), group("home", 700, 700, 700)]);
  const placed = model.settle(model.rows(mail, hub), model.rows(mail, null), 0);
  assert.deepEqual(keys(placed.rows), ["mail 1", "calendar 1", "calendar 2", "calendar 3", "money 1", "money 2", "money 3", "home 1", "home 2"]);
});

test("the arrows go round the ends and past what can't be opened", () => {
  const rows = [{ open: null }, { open: {} }, { open: null }, { open: {} }];
  assert.equal(model.first(rows), 1);
  assert.equal(model.next(rows, 1, 1), 3);
  assert.equal(model.next(rows, 3, 1), 1);
  assert.equal(model.next(rows, 1, -1), 3);
  assert.equal(model.next(rows, 0, -1), 3);
  assert.equal(model.first([{ open: null }]), -1);
  assert.equal(model.first([]), -1);
});

test("a title in pieces is the title, its matches apart", () => {
  const pieces = (title, marks) => plain(model.pieces(title, marks)).map((p) => [p.text, p.hit]);
  assert.deepEqual(pieces("Dentist 🎂 day", [[0, 4], [11, 14]]), [["Dent", true], ["ist 🎂 ", false], ["day", true]]);
  assert.deepEqual(pieces("<b>x</b>", []), [["<b>x</b>", false]]);
  assert.deepEqual(pieces("Dentist", [[4, 2], [5, 99], ["a", "b"]]), [["Dentist", false]]);
  assert.deepEqual(pieces("רופא שיניים", [[0, 4]]), [["רופא שיניים", false]]);
});

test("every Text draws what it's given as plain text", () => {
  for (const file of readdirSync(plugin).filter((name) => name.endsWith(".qml"))) {
    const texts = [...source(file).matchAll(/^ *Text \{\n([\s\S]*?)text:/gm)];
    if (file === "SearchBody.qml") assert.equal(texts.length, 5);
    for (const [, before] of texts) assert.match(before, /textFormat: Text\.PlainText/, file);
    // No address or command is made here: the helper checks what it opens, and runs it.
    assert.doesNotMatch(source(file), /execDetached|openUrlExternally|"sh"|"bash"|-c"/, file);
  }
});

test("it has a tile for every source and every jump, and words for what it says", () => {
  const strings = JSON.parse(source("i18n/en.json"));
  const tiles = new Set([...Object.values(plain(model.TILES)), ...plain(model.JUMPS)]);
  const copied = /for app in ([\w ]+); do/.exec(readFileSync(new URL("../install.sh", plugin), "utf8"))[1].split(" ");
  assert.deepEqual([...tiles].sort(), [...copied].sort());
  for (const tile of tiles) readFileSync(new URL(`../../web/apps/${tile}.svg`, import.meta.url));
  for (const jump of plain(model.JUMPS)) assert.ok(strings[`in.${jump}`].includes("%1"));
  for (const [, key] of source("SearchBody.qml").matchAll(/strings\.t\("([^"]+)"\)/g)) assert.ok(strings[key], key);
});
