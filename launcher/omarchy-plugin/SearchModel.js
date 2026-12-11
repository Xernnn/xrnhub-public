.pragma library

// What the search panel shows, worked out from the helper's answers (launcher/xrn-search). No QML
// here: tests/web/panel.test.mjs runs it in Node.

var SHORTEST = 2    // letters, before anything is looked for
var LONGEST = 200
var MOST = 9        // rows of results
var EACH = 3        // of them from one source
// Each source's tile, and the order that settles a tie: the hub's (hublib/find.py).
var TILES = {
  calendar: "xrncal", money: "xrnwal", home: "xrnhome", habits: "xrnloop", bookmarks: "xrnmark", tabs: "xrnmark",
  photos: "xrnimg", songs: "xrnins", mail: "xrnmail"
}
var ORDER = Object.keys(TILES)
var JUMPS = ["xrnnote", "xrnimg", "xrnmail"]
// Hebrew, Arabic and their neighbours: a title drawn in pieces would put them in the wrong order.
var RIGHT_TO_LEFT = /[֐-ࣿיִ-﷿ﹰ-ﻼ]/

// What was typed, as a question, or "" when it's too short to be one.
function question(text) {
  var typed = String(text || "").replace(/\s+/g, " ").trim().slice(0, LONGEST)
  return Array.from(typed).length >= SHORTEST ? typed : ""
}

// A line from the helper: {id, from, offline, groups, jump}, or null for anything else.
function read(line) {
  var said = null
  try {
    said = JSON.parse(line)
  } catch (e) {
    return null
  }
  if (!said || typeof said !== "object" || typeof said.id !== "number" || (said.from !== "mail" && said.from !== "hub")) return null
  return {
    id: said.id, from: said.from, offline: said.offline === true,
    groups: Array.isArray(said.groups) ? said.groups : [], jump: Array.isArray(said.jump) ? said.jump : []
  }
}

// A title in pieces, [{text, hit}], from the spans that matched.
function pieces(title, marks) {
  var out = []
  var at = 0
  if (!RIGHT_TO_LEFT.test(title)) {
    for (var i = 0; i < (marks || []).length; i++) {
      var start = marks[i][0], end = marks[i][1]
      if (!(start >= at && end > start && end <= title.length)) continue
      if (start > at) out.push({ text: title.slice(at, start), hit: false })
      out.push({ text: title.slice(start, end), hit: true })
      at = end
    }
  }
  if (at < title.length) out.push({ text: title.slice(at), hit: false })
  return out
}

// The rows for both answers (either may still be null): the best results of all, then the apps whose
// own search may find more.
function rows(mail, hub) {
  var found = []
  var answers = [hub, mail]
  for (var a = 0; a < answers.length; a++) {
    var groups = answers[a] ? answers[a].groups : []
    for (var g = 0; g < groups.length; g++) {
      var source = groups[g].source
      if (!Object.prototype.hasOwnProperty.call(TILES, source)) continue
      var results = groups[g].results.slice(0, EACH)
      for (var r = 0; r < results.length; r++) found.push({ source: source, place: r, result: results[r] })
    }
  }
  found.sort(function(x, y) {
    return y.result.score - x.result.score || ORDER.indexOf(x.source) - ORDER.indexOf(y.source) || x.place - y.place
  })
  var out = found.slice(0, MOST).map(function(f) {
    return {
      key: f.source + " " + f.result.id, tile: TILES[f.source], jump: "", pieces: pieces(f.result.title, f.result.marks),
      sub: f.result.sub || "", figure: f.result.figure || "", open: f.result.open || null
    }
  })
  var jumps = (hub ? hub.jump : []).concat(mail ? mail.jump : [])
  for (var j = 0; j < JUMPS.length; j++) {
    for (var k = 0; k < jumps.length; k++) {
      if (jumps[k].app === JUMPS[j]) {
        out.push({ key: "in " + jumps[k].app, tile: jumps[k].app, jump: jumps[k].q, pieces: [], sub: "", figure: "", open: jumps[k] })
        break
      }
    }
  }
  return out
}

// The next row that opens something, from [index] by [step], round the ends; -1 when none does.
function next(list, index, step) {
  for (var i = 1; i <= list.length; i++) {
    var at = (((index + step * i) % list.length) + list.length) % list.length
    if (list[at].open) return at
  }
  return -1
}

function first(list) {
  return next(list, -1, 1)
}

// Rows that came late, put among those on screen: the selected one stays what it is and where it is,
// and the others go round it. {rows, index}.
function settle(fresh, shown, index) {
  var picked = shown[index]
  if (!picked) return { rows: fresh, index: first(fresh) }
  var at = fresh.findIndex(function(row) { return row.key === picked.key })
  if (picked.open && picked.key.indexOf("in ") === 0) return { rows: fresh, index: at < 0 ? first(fresh) : at }  // those stay last
  var results = fresh.filter(function(row) { return row.key.indexOf("in ") !== 0 && row.key !== picked.key })
  var jumps = fresh.filter(function(row) { return row.key.indexOf("in ") === 0 })
  var place = Math.min(index, results.length)
  results.splice(place, 0, at < 0 ? picked : fresh[at])
  return { rows: results.slice(0, MOST).concat(jumps), index: place }
}
