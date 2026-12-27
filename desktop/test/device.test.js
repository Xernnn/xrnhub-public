'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const { scratchDir } = require('./scratch')
const { DeviceLogin, findToken, headerFiles, readToken, serviceOf } = require('../device')
const { PAGES } = require('../pages')

const ORIGIN = 'https://server.example.ts.net'
// Made up at run time, in the shape xrn-device makes them, so no file holds one. The secret ends in
// `_-` so both of base64url's own characters are read.
function fakeToken(id) {
  return ['xrndev', id, crypto.randomBytes(30).toString('base64url') + 'x_-'].join('_')
}
const ID = crypto.randomBytes(4).toString('hex')
const OTHER_ID = ID === '00000000' ? '00000001' : '00000000'
const TOKEN = fakeToken(ID)
const OTHER = fakeToken(OTHER_ID)
const header = token => `${['Authorization:', 'Bearer', token].join(' ')}\n`
const BASIC = `Basic ${Buffer.from('alex:secret').toString('base64')}`

function folder(files) {
  const dir = scratchDir('device')
  for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(dir, name), text, { mode: 0o600 })
  return dir
}

function on(token = TOKEN) {
  const device = new DeviceLogin()
  device.load({ token, id: token.split('_')[1], file: 'hub-window.header' })
  device.checked(200)
  return device
}

test('a header file is read only when it is exactly one device login line', () => {
  const dir = folder({
    good: header(TOKEN),
    bare: header(TOKEN).trimEnd(),
    readOnly: header(['xrnhub', ID, crypto.randomBytes(32).toString('base64url')].join('_')),
    basic: `Authorization: ${BASIC}\n`,
    twoLines: `${header(TOKEN)}X-Other: 1\n`,
    short: header(['xrndev', ID, 'short'].join('_')),
    huge: `${header(TOKEN)}${' '.repeat(600)}`
  })
  assert.deepEqual(readToken(path.join(dir, 'good')), { token: TOKEN, id: ID })
  assert.deepEqual(readToken(path.join(dir, 'bare')), { token: TOKEN, id: ID })
  for (const name of ['readOnly', 'basic', 'twoLines', 'short', 'huge', 'missing']) assert.equal(readToken(path.join(dir, name)), null, name)
})

test('the window\'s own login comes before the bar widgets\', and either will do', () => {
  assert.deepEqual(headerFiles(null), [])
  const both = folder({ 'hub-window.header': header(TOKEN), 'hub.header': header(OTHER) })
  assert.deepEqual(findToken(headerFiles(both)), { token: TOKEN, id: ID, file: 'hub-window.header' })
  const widgets = folder({ 'hub.header': header(OTHER) })
  assert.deepEqual(findToken(headerFiles(widgets)), { token: OTHER, id: OTHER_ID, file: 'hub.header' })
  assert.equal(findToken(headerFiles(folder({}))), null)
})

test('only the window\'s pages on this server are the token\'s', () => {
  assert.equal(serviceOf(`${ORIGIN}/xrnhub/api/today`, ORIGIN), 'xrnhub')
  assert.equal(serviceOf(`${ORIGIN}/xrnimg/media/1`, ORIGIN), 'xrnimg')
  assert.equal(serviceOf(`${ORIGIN}/xrnwal/api/state`, ORIGIN), 'xrnwal', 'the Wallet, a page here since 2026-12-16')
  assert.equal(serviceOf(`${ORIGIN}/xrnmail/api/state`, ORIGIN), null, 'mail\'s settings are no page here')
  assert.equal(serviceOf(`${ORIGIN}/.web/`, ORIGIN), null, 'Radicale')
  assert.equal(serviceOf(`${ORIGIN}/`, ORIGIN), null)
  assert.equal(serviceOf('https://elsewhere.example/xrnhub/', ORIGIN), null)
  assert.equal(serviceOf('http://server.example.ts.net/xrnhub/', ORIGIN), null, 'not over plain http')
  assert.equal(serviceOf('not a url', ORIGIN), null)
})

test('every page in the sidebar is signed in by the token', () => {
  const device = on()
  for (const page of PAGES) {
    const sent = device.prepare(page.id, `${ORIGIN}${page.path}api/x`, ORIGIN, {})
    assert.equal(sent?.Authorization, `Bearer ${TOKEN}`, page.label)
  }
})

test('a new token is sent nowhere until the hub has found it right', () => {
  const device = new DeviceLogin()
  assert.equal(device.load({ token: TOKEN, id: ID, file: 'hub-window.header' }), true)
  assert.equal(device.state, 'unchecked')
  assert.equal(device.prepare(1, `${ORIGIN}/xrnhub/api/today`, ORIGIN, {}), null)
  assert.equal(device.checked(200), 'on')
  assert.deepEqual(device.prepare(2, `${ORIGIN}/xrnhub/api/today`, ORIGIN, { 'X-Xrn-Client': 'xrnhub' }),
    { 'X-Xrn-Client': 'xrnhub', Authorization: `Bearer ${TOKEN}` })
})

test('a token found right on an earlier start is used at once', () => {
  const device = new DeviceLogin()
  device.load({ token: TOKEN, id: ID, file: 'hub-window.header' }, ID)
  assert.equal(device.usable(), true)
  const fresh = new DeviceLogin()
  fresh.load({ token: TOKEN, id: ID, file: 'hub-window.header' }, OTHER_ID)
  assert.equal(fresh.usable(), false)
})

test('the token goes to the window\'s pages only, and never in place of a page\'s own sign-in', () => {
  const device = on()
  assert.ok(device.prepare(1, `${ORIGIN}/xrnloop/api/changes`, ORIGIN, {}))
  assert.equal(device.prepare(2, `${ORIGIN}/xrnmail/api/state`, ORIGIN, {}), null)
  assert.equal(device.prepare(3, 'https://elsewhere.example/xrnhub/', ORIGIN, {}), null)
  const basic = { authorization: BASIC }
  assert.equal(device.prepare(4, `${ORIGIN}/xrnhub/api/session`, ORIGIN, basic), null)
})

test('a request redirected off the window\'s pages loses the token', () => {
  const device = on()
  const sent = device.prepare(1, `${ORIGIN}/xrnhub/x`, ORIGIN, { Accept: '*/*' })
  assert.deepEqual(device.prepare(1, 'https://elsewhere.example/landing', ORIGIN, sent), { Accept: '*/*' })
  assert.deepEqual(device.prepare(1, `${ORIGIN}/xrnmail/`, ORIGIN, sent), { Accept: '*/*' })
})

test('a 401 to the token stops it at once, so a revoked one can\'t lock the laptop out', () => {
  let now = 1_000_000
  const device = new DeviceLogin(() => now)
  device.load({ token: TOKEN, id: ID, file: 'hub-window.header' }, ID)
  device.prepare(1, `${ORIGIN}/xrnhub/api/today`, ORIGIN, {})
  device.prepare(2, `${ORIGIN}/xrnloop/api/changes`, ORIGIN, {})
  assert.equal(device.answered(1, `${ORIGIN}/xrnhub/api/today`, ORIGIN, 401), 'refused')
  assert.equal(device.answered(2, `${ORIGIN}/xrnloop/api/changes`, ORIGIN, 401), null, 'said once')
  assert.equal(device.prepare(3, `${ORIGIN}/xrnhub/api/today`, ORIGIN, {}), null)
  assert.equal(device.due(), false)
  now += 3600_000
  assert.equal(device.due(), true, 'an hour later it may be tried again')
  assert.equal(device.state, 'unchecked')
  assert.equal(device.prepare(4, `${ORIGIN}/xrnhub/api/today`, ORIGIN, {}), null, 'still not on the pages until checked')
})

test('a 401 to a request without the token says nothing about it', () => {
  const device = on()
  assert.equal(device.answered(7, `${ORIGIN}/xrnhub/api/session`, ORIGIN, 401), null)
  assert.equal(device.usable(), true)
})

test('a 403 sends that service\'s pages back to the cookie and keeps the token for the rest', () => {
  const device = on()
  device.prepare(1, `${ORIGIN}/xrnrule/status`, ORIGIN, {})
  assert.equal(device.answered(1, `${ORIGIN}/xrnrule/status`, ORIGIN, 403), 'off')
  assert.equal(device.prepare(2, `${ORIGIN}/xrnrule/status`, ORIGIN, {}), null)
  assert.ok(device.prepare(3, `${ORIGIN}/xrnloop/`, ORIGIN, {}))
  assert.equal(device.usable(), true)
})

test('the hub\'s own answer: 403 keeps the token for the other pages, anything else unsettled says nothing', () => {
  const device = new DeviceLogin()
  device.load({ token: OTHER, id: OTHER_ID, file: 'hub.header' })
  assert.equal(device.checked(502), null)
  assert.equal(device.state, 'unchecked')
  assert.equal(device.checked(403), 'on')
  assert.equal(device.prepare(1, `${ORIGIN}/xrnhub/`, ORIGIN, {}), null)
  assert.ok(device.prepare(2, `${ORIGIN}/xrnloop/`, ORIGIN, {}))
})

test('a changed or vanished file starts over', () => {
  const device = on()
  device.answered(device.prepare(1, `${ORIGIN}/xrnrule/`, ORIGIN, {}) && 1, `${ORIGIN}/xrnrule/`, ORIGIN, 403)
  assert.equal(device.load({ token: TOKEN, id: ID, file: 'hub-window.header' }), false, 'the same token is no change')
  assert.equal(device.load({ token: OTHER, id: OTHER_ID, file: 'hub-window.header' }), true)
  assert.equal(device.state, 'unchecked')
  assert.deepEqual([...device.off], [])
  assert.equal(device.load(null), true)
  assert.equal(device.state, 'none')
  assert.equal(device.prepare(2, `${ORIGIN}/xrnhub/`, ORIGIN, {}), null)
})

test('signed out, the token goes nowhere until it is checked again', () => {
  const device = on()
  device.prepare(1, `${ORIGIN}/xrnrule/`, ORIGIN, {})
  device.answered(1, `${ORIGIN}/xrnrule/`, ORIGIN, 403)
  device.pause()
  assert.equal(device.state, 'unchecked')
  assert.equal(device.token, TOKEN, 'still known, for setting up again')
  assert.equal(device.prepare(2, `${ORIGIN}/xrnhub/`, ORIGIN, {}), null)
  device.checked(200)
  assert.ok(device.prepare(3, `${ORIGIN}/xrnrule/`, ORIGIN, {}), 'what the old session found is forgotten')
  const none = new DeviceLogin()
  none.pause()
  assert.equal(none.state, 'none')
})
