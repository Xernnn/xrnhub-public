'use strict'
// The mail helper's side of the hub's Search page, against a stand-in helper (helper.js) that answers with
// made-up mail, late, with rubbish or not at all.

const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const test = require('node:test')
const { MailSearch, helperFile, mailGroup } = require('../mail')

const HELPER = path.join(__dirname, 'helper.js')

/** A MailSearch on the stand-in, stopped when the test ends. */
function mailSearch(t, options) {
  const search = new MailSearch(HELPER, options)
  t.after(() => search.stop())
  return search
}

test('a question gets its Mail group, and the next one the same helper', async t => {
  const search = mailSearch(t)
  const group = await search.search('dent', 1)
  assert.equal(group.count, 2)
  assert.deepEqual(group.results.map(r => r.title), ['dent letter 1'], 'as many as were asked for')
  const { pid } = search.child
  assert.equal((await search.search('bank')).results.length, 2)
  assert.equal(search.child.pid, pid)
})

test('what is typed goes in on the input, never on the command line', async t => {
  const search = mailSearch(t)
  await search.search('a made-up secret')
  assert.ok(!search.child.spawnargs.join(' ').includes('secret'))
  assert.deepEqual(search.child.spawnargs.slice(1), ['--serve', '--only', 'mail'])
})

test('answers find their own question, whichever comes first', async t => {
  const search = mailSearch(t)
  const [slow, quick] = await Promise.all([search.search('slow'), search.search('quick')])
  assert.equal(slow.results[0].title, 'slow letter 1')
  assert.equal(quick.results[0].title, 'quick letter 1')
})

test('no answer in time, rubbish, nothing found or a helper that ends is no mail', async t => {
  const search = mailSearch(t, { answerMs: 400 })
  assert.equal(await search.search('silent'), null)
  assert.equal(await search.search('rubbish'), null)
  assert.equal(await search.search('nothing'), null)
  assert.equal(await search.search('crash'), null)
  assert.equal((await search.search('dent')).count, 2, 'started again for the next question')
})

test('a helper that can\'t start is no mail, not an error', async () => {
  assert.equal(await new MailSearch('/nowhere/xrn-search').search('dent'), null)
  assert.equal(await new MailSearch(null).search('dent'), null)
})

test('only a question of a sensible length is asked', async () => {
  const search = new MailSearch(HELPER, { spawn: () => assert.fail('started') })
  for (const q of ['', '   ', 'x'.repeat(201), null, 7, { q: 'dent' }]) assert.equal(await search.search(q), null)
})

test('it ends when nobody has searched for a while', async t => {
  const search = mailSearch(t, { idleMs: 200 })
  await search.search('dent')
  const { child } = search
  await new Promise(resolve => child.once('exit', resolve))
  assert.equal(search.child, null)
})

test('the helper is there only as a file this user can run', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'xrnhub-helper-'))
  try {
    assert.equal(helperFile(home), null)
    const bin = path.join(home, '.local', 'bin')
    fs.mkdirSync(bin, { recursive: true })
    const file = path.join(bin, 'xrn-search')
    fs.writeFileSync(file, '', { mode: 0o600 })
    assert.equal(helperFile(home), null, 'not one that runs')
    fs.chmodSync(file, 0o700)
    assert.equal(helperFile(home), file)
    fs.rmSync(file)
    fs.mkdirSync(file)
    assert.equal(helperFile(home), null, 'a folder')
  } finally {
    fs.rmSync(home, { recursive: true })
  }
})

test('only mail comes through, in the shape the page draws', () => {
  const thread = { source: 'mail', id: 't1', title: 'Dentist' }
  assert.deepEqual(mailGroup({ groups: [{ source: 'mail', count: 9, results: [thread, { source: 'money', id: 'x', title: 'y' }, null, { source: 'mail', id: 1 }] }] }),
    { source: 'mail', count: 9, results: [thread] })
  for (const answer of [null, {}, { groups: {} }, { groups: [{ source: 'mail' }] }, { groups: [{ source: 'mail', count: 'x', results: [thread] }] },
    { groups: [{ source: 'mail', count: 0, results: [] }] }, { groups: [{ source: 'calendar', count: 1, results: [thread] }] }]) {
    assert.equal(mailGroup(answer), null)
  }
})
