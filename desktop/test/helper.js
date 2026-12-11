#!/usr/bin/env node
'use strict'
// Stands in for the laptop's `xrn-search --serve --only mail`, which reads xrnmail's own file: made-up mail, two
// letters for every question, and the ways a helper can misbehave for the words mail.test.js asks.

const readline = require('node:readline')

if (process.argv.slice(2).join(' ') !== '--serve --only mail') process.exit(2)

function letter(q, n) {
  return {
    source: 'mail', kind: 'thread', id: `t${n}`, title: `${q} letter ${n}`, sub: 'Reception · 2 Dec', figure: null, when: null,
    score: 1500 - n, marks: [[0, q.length]], open: { app: 'xrnmail', verb: 'thread', account: 'alex@example.com', thread: `t${n}` }
  }
}

readline.createInterface({ input: process.stdin }).on('line', line => {
  const { id, q, limit } = JSON.parse(line)
  const say = groups => process.stdout.write(`${JSON.stringify({ id, groups })}\n`)
  if (q === 'silent') return
  if (q === 'crash') process.exit(1)
  if (q === 'rubbish') process.stdout.write('not an answer\n')
  else if (q === 'nothing') say([])
  else setTimeout(() => say([{ source: 'mail', count: 2, results: [letter(q, 1), letter(q, 2)].slice(0, limit) }]), q === 'slow' ? 200 : 0)
})
