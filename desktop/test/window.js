'use strict'
// Starts the desktop app for real, headless, against the hub's made-up server (tests/demo_server.py),
// and checks it through Chromium's debugging port: setting up signs every page in, the sidebar and
// the hub's own tabs follow each other, an old #nudges address lands on Today, a nudge card's menu
// turns its rule off and Today's list turns it on, Ctrl+F finds words on the open page, links between pages switch pages, a password box is answered
// with the kept password, a second start hands its page (or an address of the window's own) to the first,
// Search finds the hub's data and, through a stand-in helper, this laptop's mail, the sign-in outlasts a
// restart, and a server that has gone shows a panel rather than Chromium's error page. Then, with
// a device login in a made-up xrn-secret folder: setting up asks only the address, the pages are
// signed in by the token with no cookie and no password kept, one that doesn't reach xrnwal leaves
// only the Wallet to its own sign-in form, a revoked one stops at once without locking the address
// out, and signing out holds the token back until setting up again. Last, with stand-ins for the
// Documents, Cards and Wallet pages: the Wallet opens on its Home signed in by the window's session,
// one isolated from other windows opens and saves a file, one with something unsaved asks
// before it is loaded again, signed out or closed with the window, one in full screen has the whole
// window and its keys, and what a page sends as it closes still arrives.
//
//   npm run test:window
//
// Everything it makes goes in a throwaway folder, and the passwords in a stand-in keyring that never
// touches the real one. It never opens anything on the desktop: an address the app lets out is written
// to a file instead (XRNHUB_DESKTOP_OUTSIDE), and the mail helper is the stand-in beside this (helper.js).

const assert = require('node:assert/strict')
const fs = require('node:fs')
const http = require('node:http')
const net = require('node:net')
const os = require('node:os')
const path = require('node:path')
const { spawn } = require('node:child_process')
const crypto = require('node:crypto')
const { Store } = require('../store')

const HERE = path.join(__dirname, '..')
const REPO = path.join(HERE, '..')
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'xrnhub-window-'))
const profile = path.join(scratch, 'profile')
// A made-up Omarchy theme, laid out as Omarchy keeps the current one.
const themeDir = path.join(scratch, 'omarchy', 'current', 'theme')
const themeFile = path.join(themeDir, 'colors.toml')
fs.mkdirSync(themeDir, { recursive: true })
fs.writeFileSync(themeFile, 'mode = "dark"\naccent = "#798186"\nbackground = "#101315"\nforeground = "#cacccc"\n')
const outsideFile = path.join(scratch, 'outside')
// What the window is told when it asks about a page with something unsaved, and where files are saved:
// its own boxes would open on this desktop.
const leaveFile = path.join(scratch, 'leave')
const savedFolder = path.join(scratch, 'saved')
fs.mkdirSync(savedFolder)
fs.writeFileSync(leaveFile, 'stay')
// XRNHUB_DESKTOP_DEVICE empty: no device login, and never the desktop's own from xrn-secret's folder.
const env = { ...process.env, XRNHUB_DESKTOP_DATA: profile, XRNHUB_DESKTOP_KEYRING: 'memory', XRNHUB_DESKTOP_THEME: themeFile, XRNHUB_DESKTOP_DEVICE: '',
  XRNHUB_DESKTOP_OUTSIDE: outsideFile, XRNHUB_DESKTOP_HELPER: path.join(__dirname, 'helper.js'),
  XRNHUB_DESKTOP_LEAVE: leaveFile, XRNHUB_DESKTOP_DOWNLOADS: savedFolder }
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const launched = []

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

function start(command, args, options) {
  const child = spawn(command, args, { stdio: ['ignore', 'pipe', 'pipe'], ...options })
  launched.push(child)
  let output = ''
  child.stdout.on('data', chunk => { output += chunk })
  child.stderr.on('data', chunk => { output += chunk })
  child.output = () => output
  child.exited = new Promise(resolve => child.once('exit', (code, signal) => resolve({ code, signal })))
  return child
}

function launch(debugPort, extra = [], environment = env) {
  // Headless, so no window appears on this desktop; basic, so Chromium never asks the real keyring.
  const flags = ['--ozone-platform=headless', '--ozone-override-screen-size=1320,880', `--remote-debugging-port=${debugPort}`, '--password-store=basic', ...extra]
  return start(require(path.join(HERE, 'node_modules', 'electron')), [HERE, ...flags], { env: environment })
}

async function until(what, check, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs
  let last
  for (;;) {
    try {
      const value = await check()
      if (value) return value
    } catch (error) {
      last = error
    }
    if (Date.now() > deadline) throw new Error(`Timed out waiting for ${what}${last ? ` (${last.message})` : ''}`)
    await sleep(200)
  }
}

async function targets(debugPort) {
  return (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json()
}

/**
 * A page's reply, or an error if the page goes away first or takes over 30 s. A page the app closes
 * (as signing out closes them all) never replies, and without this the test waited for it forever.
 */
function answer(socket, reply, what) {
  let timer
  const gone = new Promise((_resolve, reject) => {
    socket.onclose = () => reject(new Error(`the page went away before answering ${what}`))
    timer = setTimeout(() => reject(new Error(`no answer in 30 s to ${what}`)), 30_000)
  })
  return Promise.race([reply, gone]).finally(() => clearTimeout(timer))
}

/** Send one debugging command to a page; resolves to its result. */
async function send(target, method, params) {
  const socket = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    socket.onopen = resolve
    socket.onerror = reject
  })
  try {
    const reply = new Promise((resolve, reject) => {
      socket.onmessage = event => {
        const message = JSON.parse(event.data)
        if (message.id !== 1) return
        if (message.error) reject(new Error(JSON.stringify(message.error)))
        else resolve(message.result)
      }
    })
    socket.send(JSON.stringify({ id: 1, method, params }))
    return await answer(socket, reply, method)
  } finally {
    socket.close()
  }
}

/** Run an expression in a page, through the debugging port. */
async function evaluate(target, expression) {
  const socket = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    socket.onopen = resolve
    socket.onerror = reject
  })
  try {
    const reply = new Promise((resolve, reject) => {
      socket.onmessage = event => {
        const message = JSON.parse(event.data)
        if (message.id !== 1) return
        if (message.error || message.result.exceptionDetails) reject(new Error(JSON.stringify(message.error || message.result.exceptionDetails)))
        else resolve(message.result.result.value)
      }
    })
    socket.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true, userGesture: true } }))
    return await answer(socket, reply, expression.slice(0, 80))
  } finally {
    socket.close()
  }
}

const shellTarget = debugPort => until('the sidebar', async () => (await targets(debugPort)).find(t => t.type === 'page' && t.url.startsWith('file:') && t.url.endsWith('/shell/index.html')))
const pageTarget = (debugPort, prefix) => until(`a page at ${prefix}`, async () => (await targets(debugPort)).find(t => t.type === 'page' && t.url.startsWith(prefix)))

/** The sidebar's own state, read from what it draws. */
function sidebar(shell) {
  return evaluate(shell, `({
    current: document.querySelector('.item[aria-current="page"]')?.dataset.page ?? null,
    locked: [...document.querySelectorAll('.item')].every(b => b.disabled),
    panel: document.querySelector('main .panel h1')?.textContent ?? null,
    error: document.querySelector('main .error')?.textContent ?? '',
    status: document.querySelector('#status .label').textContent
  })`)
}

async function setUp(shell, address, user, password) {
  await evaluate(shell, `(() => {
    const form = document.querySelector('main form')
    form.address.value = ${JSON.stringify(address)}
    form.user.value = ${JSON.stringify(user)}
    form.password.value = ${JSON.stringify(password)}
    form.requestSubmit()
    return true
  })()`)
}

async function main() {
  const checks = []
  const ok = name => {
    checks.push(name)
    console.log(`ok - ${name}`)
  }

  const port = await freePort()
  const server = `http://127.0.0.1:${port}`
  const demoFolder = path.join(scratch, 'demo')
  const demo = start('python3', [path.join(REPO, 'tests', 'demo_server.py'), demoFolder, '--port', String(port)], {})
  await until('the demo server', async () => (await fetch(`${server}/xrnhub/health`)).ok)
  const password = fs.readFileSync(path.join(demoFolder, 'password'), 'utf8').trim()

  const debugPort = await freePort()
  const appPort = await freePort()
  const first = launch(debugPort, [`--inspect=127.0.0.1:${appPort}`])
  const app = (await until('the app itself', () => targets(appPort)))[0]
  let shell = await shellTarget(debugPort)
  let side = await until('the set-up panel', async () => {
    const s = await sidebar(shell)
    return s.panel ? s : null
  })
  assert.equal(side.panel, 'Sign in to the home server')
  assert.ok(side.locked, 'no page can be opened before setting up')
  ok('the first start asks for the server, and nothing else can be opened')

  await setUp(shell, `http://127.0.0.1:${await freePort()}`, 'tester', password)
  await until('the unreachable error', async () => /Can't reach/.test((await sidebar(shell)).error))
  await setUp(shell, `http://192.0.2.1:${port}`, 'tester', password)
  await until('the https error', async () => /https/.test((await sidebar(shell)).error))
  await setUp(shell, server, 'tester', 'wrong')
  await until('the wrong-password error', async () => /Wrong name or password/.test((await sidebar(shell)).error), 20_000)
  assert.equal((await targets(debugPort)).filter(t => t.url.startsWith(server)).length, 0, 'no page loads until it works')
  ok('a wrong address, plain http to another computer and a wrong password are each refused, with why')

  await setUp(shell, server, 'tester', password)
  let hub = await pageTarget(debugPort, `${server}/xrnhub/`)
  await until('the hub signed in', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  side = await until('the sidebar on Server', async () => {
    const s = await sidebar(shell)
    return s.current === 'server' && !s.panel ? s : null
  })
  await until('the status', async () => (await sidebar(shell)).status !== 'Checking…')
  side = await sidebar(shell)
  assert.ok(!/Can't reach|Signed out/.test(side.status), side.status)
  // Set from the hub's page just after it signs in, so the page can be up a moment before it is.
  await until('the habits and blocks pages will try the cookie', () => evaluate(hub, 'localStorage.getItem("xrn.signedIn") === "true"'))
  ok(`setting up signs the hub in, without its own sign-in form (sidebar: ${side.status})`)

  // The page is drawn exactly on the sheet, in a frame of the theme's colours.
  const frame = () => evaluate(shell, `(() => {
    const sheet = document.getElementById('sheet')
    return { width: sheet.clientWidth, height: sheet.clientHeight, frame: getComputedStyle(document.body).backgroundColor, mode: document.documentElement.dataset.mode }
  })()`)
  let drawn = await frame()
  assert.equal(drawn.frame, 'rgb(16, 19, 21)')
  assert.equal(drawn.mode, 'dark')
  await until('the page on the sheet', async () => {
    const inner = await evaluate(hub, '({ width: innerWidth, height: innerHeight })')
    return inner.width === drawn.width && inner.height === drawn.height
  })
  assert.equal(await evaluate(hub, 'matchMedia("(prefers-color-scheme: dark)").matches'), true)
  // The Server page once opened 74 px down, its sections hidden above the sheet's top edge.
  assert.equal(await evaluate(hub, 'scrollY'), 0, 'the Server page opens at its top')
  ok('the page sits exactly on the sheet, at its top, in a frame of the desktop theme\'s colours')

  // Changing the desktop's theme reaches the frame and the pages, as omarchy theme set does it.
  fs.writeFileSync(themeFile, 'mode = "light"\naccent = "#586e75"\nbackground = "#fdf6e3"\nforeground = "#586e75"\n')
  fs.writeFileSync(path.join(themeDir, '..', 'theme.name'), 'made-up-light\n')
  await until('the light theme', async () => (await frame()).frame === 'rgb(253, 246, 227)')
  assert.equal(await evaluate(hub, 'matchMedia("(prefers-color-scheme: dark)").matches'), false, 'the page turned light too')
  fs.writeFileSync(themeFile, 'mode = "dark"\naccent = "#798186"\nbackground = "#101315"\nforeground = "#cacccc"\n')
  fs.writeFileSync(path.join(themeDir, '..', 'theme.name'), 'made-up-dark\n')
  await until('the dark theme again', async () => (await frame()).mode === 'dark')
  ok('a new desktop theme reaches the frame and the pages while the app is open')

  // The hub's tabs are one page: the sidebar changes its #hash, and the page stays loaded.
  await evaluate(hub, 'window.__sameDocument = true')
  await evaluate(shell, 'document.querySelector(\'.item[data-page="today"]\').click(), true')
  await until('Today', () => evaluate(hub, 'location.hash === "#today"'))
  assert.equal(await evaluate(hub, 'window.__sameDocument === true'), true, 'not loaded again')
  assert.equal((await sidebar(shell)).current, 'today')
  await evaluate(hub, 'location.hash = "#review"')
  await until('the sidebar to follow', async () => (await sidebar(shell)).current === 'review')
  await evaluate(hub, 'location.hash = "#apps"')
  await until('Apps', async () => (await sidebar(shell)).current === 'apps')
  await evaluate(hub, 'location.hash = "#review"')
  await until('Review again', async () => (await sidebar(shell)).current === 'review')
  ok('the sidebar switches the hub\'s tabs without reloading it, and follows the hub\'s own tab changes')

  // Nudges is a tab no more, here or in the hub's own header; an old #nudges address shows Today.
  assert.deepEqual(await evaluate(shell, '[...document.querySelectorAll(".item")].map(item => item.dataset.page)'),
    ['server', 'today', 'review', 'apps', 'search', 'habits', 'blocks', 'home', 'insta', 'photos', 'notes', 'documents', 'cards', 'wallet'])
  assert.equal(await evaluate(hub, 'document.querySelector(\'a[href="#nudges"]\')'), null)
  await evaluate(hub, 'location.hash = "#nudges"')
  await until('Today from #nudges', async () => (await sidebar(shell)).current === 'today' &&
    evaluate(hub, 'location.hash === "#today" && !!document.querySelector("#view .today .slot-habits")'))
  assert.equal(await evaluate(hub, 'window.__sameDocument === true'), true, 'not loaded again')
  ok('Nudges is gone from the sidebar and the hub, and an old #nudges address lands on Today')

  // A nudge card's menu turns its rule off on the server; then the rules sit folded at the foot of
  // Today, where its switch turns it back on and the card comes back.
  const rulesOn = 'fetch("api/rules", { headers: { "X-Xrn-Client": "xrnhub" } }).then(r => r.json()).then(d => Object.fromEntries(d.rules.map(r => [r.id, r.on])))'
  const nudge = await until('a nudge card on Today', () => evaluate(hub, `(() => {
    const menu = document.querySelector('.nudge .menu')
    return menu && { id: menu.id.replace('nudge-menu-', ''), name: menu.closest('.nudge').querySelector('b').textContent }
  })()`))
  assert.equal(await evaluate(hub, 'document.querySelector(".rules")'), null, 'no list of rules while all are on')
  await evaluate(hub, 'document.querySelector(".nudge .more").click(), true')
  await until('the card\'s menu', () => evaluate(hub, `document.getElementById('nudge-menu-${nudge.id}').matches(':popover-open')`))
  assert.deepEqual(await evaluate(hub, `[...document.querySelectorAll('#nudge-menu-${nudge.id} button')].map(b => b.textContent)`), ['Hide today', 'Turn off'])
  await evaluate(hub, `[...document.querySelectorAll('#nudge-menu-${nudge.id} button')].find(b => b.textContent === 'Turn off').click(), true`)
  await until('the rule off on the server', async () => (await evaluate(hub, rulesOn))[nudge.id] === false)
  await until('the card gone, the rules at the foot', () => evaluate(hub,
    `!document.getElementById('nudge-menu-${nudge.id}') && /1 off/.test(document.querySelector('.rules summary')?.textContent)`))
  // From the server, not just this page: a fresh load still has it off.
  await evaluate(hub, 'location.reload(), true')
  await until('Today loaded again', () => evaluate(hub, '!!document.querySelector("#view .today .slot-habits") && !!document.querySelector(".rules summary")'))
  assert.equal(await evaluate(hub, `!!document.getElementById('nudge-menu-${nudge.id}')`), false)
  await evaluate(hub, 'document.querySelector(".rules summary").click(), true')
  const rule = `[...document.querySelectorAll('.rules .switch')].find(s => s.getAttribute('aria-label') === ${JSON.stringify(nudge.name)})`
  await until('its switch, off', () => evaluate(hub, `${rule}?.getAttribute('aria-checked') === 'false'`))
  await evaluate(hub, `${rule}.click(), true`)
  await until('the rule on again', async () => (await evaluate(hub, rulesOn))[nudge.id] === true)
  await until('the card back', () => evaluate(hub, `!!document.getElementById('nudge-menu-${nudge.id}')`))
  ok(`a nudge card's Turn off turns its rule off (${nudge.id}), and the rules at the foot of Today turn it back on`)

  // The hub's header (its tabs, its links, the down count) is the sidebar's job here.
  assert.equal(await evaluate(hub, 'getComputedStyle(document.querySelector(".frame > .top")).display'), 'none')
  ok('the hub page\'s own header is hidden beside the sidebar')

  // Ctrl+F: a bar over the page, whose matches are counted and gone through; leaving the page closes it.
  // The keys go in through the app itself: ones from the debugging port don't pass by its shortcuts.
  const typed = (where, key, ...modifiers) => evaluate(app, `(() => {
    const { webContents } = process.mainModule.require('electron')
    const contents = webContents.getAllWebContents().find(c => c.getURL().startsWith(${JSON.stringify(where)}))
    for (const type of ['keyDown', ...(${JSON.stringify(key)} === 'Enter' ? ['char'] : []), 'keyUp']) contents.sendInputEvent({ type, keyCode: ${JSON.stringify(key)}, modifiers: ${JSON.stringify(modifiers)} })
    return true
  })()`)
  const bar = () => evaluate(shell, `({
    open: !document.getElementById('find').hidden, count: document.getElementById('find-count').textContent,
    typing: document.activeElement === document.getElementById('find-text')
  })`)
  await evaluate(hub, `document.querySelector('.page-title').insertAdjacentHTML('afterend', '<p id="words">quince, quince and one more Quince</p>'), true`)
  await typed(`${server}/xrnhub/`, 'f', 'control')
  await until('the find bar', async () => { const b = await bar(); return b.open && b.typing })
  const type = words => evaluate(shell, `(() => {
    const box = document.getElementById('find-text')
    box.value = ${JSON.stringify(words)}
    box.dispatchEvent(new Event('input'))
    return true
  })()`)
  await type('quince')
  await until('the first of three', async () => (await bar()).count === '1/3')
  drawn = await frame()
  await until('the page under the bar', () => evaluate(hub, `innerHeight === ${drawn.height}`))
  await typed('file:', 'Enter')
  await until('the second', async () => (await bar()).count === '2/3')
  await typed('file:', 'Enter', 'shift')
  await until('the first again', async () => (await bar()).count === '1/3')
  await type('no such words')
  await until('none', async () => (await bar()).count === '0/0')
  await type('quince')
  await until('three again', async () => (await bar()).count === '1/3')
  await typed('file:', 'Escape')
  await until('the bar closed', async () => !(await bar()).open)
  assert.equal(await evaluate(hub, 'getSelection().toString()'), 'quince', 'the match stays selected')
  await typed(`${server}/xrnhub/`, 'f', 'control')
  await until('the bar again', async () => (await bar()).open)
  await evaluate(shell, 'document.querySelector(\'.item[data-page="habits"]\').click(), true')
  await until('it closed with the page left', async () => (await sidebar(shell)).current === 'habits' && !(await bar()).open)
  await evaluate(shell, 'document.querySelector(\'.item[data-page="review"]\').click(), true')
  await until('Review', async () => (await sidebar(shell)).current === 'review')
  ok('Ctrl+F finds words on the open page, counts them and goes through them')

  // A link to another page shows that page instead; another site never opens inside.
  await evaluate(hub, 'location.hash = "#review"; location.href = "/xrnloop/"; true')
  await until('Habits', async () => (await sidebar(shell)).current === 'habits')
  await pageTarget(debugPort, `${server}/xrnloop/`)
  hub = await pageTarget(debugPort, `${server}/xrnhub/`)
  assert.ok(hub.url.endsWith('#review'), `the hub stays where it was (${hub.url})`)
  const before = (await targets(debugPort)).filter(t => t.type === 'page').length
  await evaluate(hub, 'window.open("smb://example.invalid/share", "_blank"); location.href = "smb://example.invalid/share"; true')
  await sleep(800)
  const after = await targets(debugPort)
  assert.equal(after.filter(t => t.type === 'page').length, before, 'no new window')
  assert.equal(after.filter(t => t.url.startsWith('smb:')).length, 0)
  ok('a link from the hub to Habits switches to Habits; another kind of address opens nowhere')

  // Opened directly, an API address answers with a password box, which the kept password fills.
  await evaluate(hub, 'location.href = "/xrnhub/api/services"; true')
  const answered = await until('the API answer', async () => {
    const t = (await targets(debugPort)).find(target => target.url === `${server}/xrnhub/api/services`)
    return t && JSON.parse(await evaluate(t, 'document.body.innerText'))
  })
  assert.ok(Array.isArray(answered.services))
  assert.equal((await sidebar(shell)).panel, null, 'no box was shown')
  ok('the server\'s password box is answered with the kept password, without asking')

  // A second start hands its page to the first and ends.
  const second = launch(await freePort(), ['--page=today'])
  const secondExit = await Promise.race([second.exited, sleep(20_000).then(() => 'still running')])
  assert.notEqual(secondExit, 'still running', 'the second start hands over and ends')
  await until('Today from the second start', async () => (await sidebar(shell)).current === 'today')
  ok('a second start with --page=today shows Today in the first window')

  await search(ok, debugPort, shell, server)

  // Settings covers the page, and says where the app is signed in.
  await evaluate(shell, 'document.getElementById("settings").click(), true')
  await until('settings', async () => (await sidebar(shell)).panel === 'Settings')
  const facts = await evaluate(shell, 'document.querySelector(".facts").textContent')
  assert.ok(facts.includes(server) && facts.includes('tester'), facts)
  await evaluate(shell, 'document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })), true')
  await until('settings closed', async () => (await sidebar(shell)).panel === null)
  ok('settings show the server and the user, and Escape closes them')

  // A page asked for from outside (the bar widget, the launcher) comes up over Settings.
  await evaluate(shell, 'document.getElementById("settings").click(), true')
  await until('settings again', async () => (await sidebar(shell)).panel === 'Settings')
  const third = launch(await freePort(), ['--page=review'])
  await Promise.race([third.exited, sleep(20_000)])
  await until('Review over Settings', async () => {
    const s = await sidebar(shell)
    return s.current === 'review' && s.panel === null
  })
  await evaluate(shell, 'document.querySelector(\'.item[data-page="today"]\').click(), true')
  await until('Today again', async () => (await sidebar(shell)).current === 'today')
  ok('a second start with --page=review closes Settings and shows Review')

  // Signing out tells the server, so the session ends there too; setting up again signs back in.
  await evaluate(shell, 'window.xrnhub.signOut()')
  await until('the set-up panel after signing out', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  await until('the server told', () => /"DELETE \/xrnhub\/api\/session HTTP\/1\.1" 200/.test(demo.output()))
  await setUp(shell, server, 'tester', password)
  await until('the hub signed in after setting up again', async () => {
    hub = await pageTarget(debugPort, `${server}/xrnhub/`)
    return evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")')
  })
  // The sidebar drops its set-up panel in its own time, after the page has signed in: a later wait
  // for that panel to come back must not be answered by this one, still on its way out.
  await until('the set-up panel gone', async () => (await sidebar(shell)).panel === null)
  ok('signing out ends the session on the server, and setting up again signs the pages back in')

  // The hub's own Sign out, inside the window, signs the app out too; the kept password doesn't
  // sign straight back in.
  const pageDelete = 'fetch("api/session", { method: "DELETE", credentials: "same-origin", headers: { "X-Xrn-Client": "xrnhub" } }).then(r => r.status)'
  // The app closes the page as soon as the server has answered, sometimes before the page's own answer
  // gets back here, so the server's log says whether it was signed out.
  const signedOut = () => demo.output().match(/"DELETE \/xrnhub\/api\/session HTTP\/1\.1" 200/g)?.length ?? 0
  const signedOutBefore = signedOut()
  await evaluate(hub, `${pageDelete}, true`)
  await until('the server told by the page', () => signedOut() > signedOutBefore)
  await until('the set-up panel after the page signed out', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(profile, 'secrets.json'), 'utf8')), {})
  ok('the hub page\'s own Sign out signs the window out, and the kept password goes with it')

  await setUp(shell, server, 'tester', password)
  await until('the hub signed in once more', async () => {
    hub = await pageTarget(debugPort, `${server}/xrnhub/`)
    return evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")')
  })
  // The sidebar drops its set-up panel in its own time, after the page has signed in: the checks below
  // that it stays away must not be answered by this one, still on its way out.
  await until('the set-up panel gone again', async () => (await sidebar(shell)).panel === null)
  // A page that signs itself out because its session was just refused (as Habits and Blocks do) is
  // mended by the kept password instead.
  assert.equal(await evaluate(hub, `fetch("api/services", { credentials: "omit", headers: { "X-Xrn-Client": "xrnhub" } }).then(r => r.status)`), 401)
  assert.equal(await evaluate(hub, pageDelete), 200)
  await sleep(500)
  assert.equal((await sidebar(shell)).panel, null, 'still signed in')
  assert.ok(JSON.parse(fs.readFileSync(path.join(profile, 'secrets.json'), 'utf8')).sync, 'the password is still kept')
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('the hub signed in by the kept password', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  assert.equal(await evaluate(hub, `fetch("api/services", { headers: { "X-Xrn-Client": "xrnhub" } }).then(r => r.status)`), 200)
  ok('a page signing out after its session was refused is signed in again by the kept password')

  // Quit, start again: no setting up, the last page, still signed in.
  for (const target of await targets(debugPort)) await fetch(`http://127.0.0.1:${debugPort}/json/close/${target.id}`).catch(() => {})
  const firstExit = await Promise.race([first.exited, sleep(20_000).then(() => 'still running')])
  assert.notEqual(firstExit, 'still running', 'the app ends when its window closes')
  const debugPort2 = await freePort()
  const restarted = launch(debugPort2)
  shell = await shellTarget(debugPort2)
  hub = await pageTarget(debugPort2, `${server}/xrnhub/`)
  assert.ok(hub.url.endsWith('#today'), `opens on the last page (${hub.url})`)
  await until('the hub signed in again', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  assert.equal((await sidebar(shell)).panel, null)
  ok('started again, it opens on the last page, still signed in')

  // The cookie goes while the window is open, and the hub, behind another page, draws its sign-in
  // form. Once the app has signed in again by itself, the hub starts again, signed in.
  await evaluate(shell, 'document.querySelector(\'.item[data-page="habits"]\').click(), true')
  await until('Habits', async () => (await sidebar(shell)).current === 'habits')
  await send(hub, 'Network.deleteCookies', { name: 'xrn_session', url: `${server}/xrnhub/` })
  await evaluate(hub, 'setTimeout(() => location.reload(), 0), true')
  await until('the hub\'s own sign-in form', () => evaluate(hub, '!!document.querySelector(".signin")'))
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('the hub signed in by the app', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  await evaluate(shell, 'document.querySelector(\'.item[data-page="today"]\').click(), true')
  await until('Today', async () => (await sidebar(shell)).current === 'today')
  ok('after the app signs in again by itself, a page showing its sign-in form starts again')

  // The server goes away: a panel says so, not Chromium's error page.
  demo.kill('SIGTERM')
  await demo.exited
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('the problem panel', async () => (await sidebar(shell)).panel === 'Can\'t reach the server')
  await until('the status', async () => (await sidebar(shell)).status === 'Can\'t reach the server')
  ok('with the server gone, the page area says it can\'t be reached, and so does the sidebar')

  // Signing out forgets the passwords, the cookie and the pages' cache, and goes back to setting up.
  const cacheFolder = path.join(profile, 'Partitions', 'hub', 'Cache', 'Cache_Data')
  const cached = () => (fs.existsSync(cacheFolder) ? fs.readdirSync(cacheFolder).filter(name => /^[0-9a-f]{16}_[0-9s]$/.test(name)) : [])
  assert.ok(cached().length > 0, 'the pages were cached')
  await evaluate(shell, 'window.xrnhub.signOut()')
  await until('the set-up panel again', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  assert.equal(await evaluate(shell, 'document.querySelector("main form").address.value'), server, 'the address is kept to sign in again')
  const secrets = JSON.parse(fs.readFileSync(path.join(profile, 'secrets.json'), 'utf8'))
  assert.deepEqual(secrets, {})
  assert.deepEqual(cached(), [], 'nothing the pages showed is left in the cache')
  ok('signing out forgets the kept password and the pages\' cache, and goes back to setting up')

  // A server that takes the connection and never answers, with the session due for renewal: the
  // first page is asked for at once, not after the sign-in has waited out its 15 s.
  const heard = []
  const silent = net.createServer(socket => {
    socket.on('data', chunk => heard.push(...chunk.toString().split('\r\n').filter(line => /^[A-Z]+ \//.test(line))))
    socket.on('error', () => {})
  })
  await new Promise(resolve => silent.listen(0, '127.0.0.1', resolve))
  for (const target of await targets(debugPort2)) await fetch(`http://127.0.0.1:${debugPort2}/json/close/${target.id}`).catch(() => {})
  assert.notEqual(await Promise.race([restarted.exited, sleep(20_000).then(() => 'still running')]), 'still running')
  const kept = new Store(profile, { available: () => true, encrypt: text => Buffer.from(`test:${text}`), decrypt: data => data.toString().replace(/^test:/, '') })
  kept.set({ address: `http://127.0.0.1:${silent.address().port}`, page: 'today' })
  kept.keepLogin('sync', 'tester', password)
  const startedAt = Date.now()
  launch(await freePort())
  // Both go out at once; the sign-in reads the cookie jar first, so it can reach the server a moment
  // after the page. Within 10 s, either way: a page held back by the sign-in would wait out its 15 s.
  await until('the first page and the sign-in asked for', () => heard.some(line => line.startsWith('GET /xrnhub/ ')) &&
    heard.some(line => line.startsWith('POST /xrnhub/api/session ')), 10_000)
  ok(`with a server that never answers, the first page is asked for at once (${Date.now() - startedAt} ms), beside the sign-in`)

  await deviceLogin(ok)
  await unsaved(ok)

  console.log(`all passed (${checks.length})`)
  // The app goes first: still running, it writes its profile back into the folder.
  await stopAll()
  fs.rmSync(scratch, { recursive: true, force: true })
  process.exit(0) // The app's helper processes can hold its output pipes open a while.
}

/** The Search page in the window: an address given at a start, mail, and what its rows open. */
async function search(ok, debugPort, shell, server) {
  const hub = await pageTarget(debugPort, `${server}/xrnhub/`)

  // Search from another page, ready to type in; the digits are where they were. (The keys themselves
  // are in pages.test.js: the app never hears a key sent through the debugging port.)
  assert.deepEqual(await evaluate(shell, '[...document.querySelectorAll(".item")].slice(3, 6).map(item => item.title)'),
    ['Apps · Ctrl+4', 'Search · Ctrl+K', 'Habits · Ctrl+5'])
  await evaluate(shell, 'document.querySelector(\'.item[data-page="habits"]\').click(), true')
  const habits = await pageTarget(debugPort, `${server}/xrnloop/`)
  await until('Habits', async () => (await sidebar(shell)).current === 'habits')
  assert.equal(await evaluate(habits, 'typeof window.xrnhubMail'), 'undefined', 'mail is for the hub\'s page alone')
  await evaluate(shell, 'document.querySelector(\'.item[data-page="search"]\').click(), true')
  await until('Search', async () => (await sidebar(shell)).current === 'search')
  await until('the search box focused', () => evaluate(hub, 'document.activeElement?.type === "search"'))
  ok('Search in the sidebar shows the hub\'s Search page, ready to type in')

  // Typed as by hand: the server's results, and this laptop's mail among them.
  await send(hub, 'Input.insertText', { text: 'dent' })
  const groups = () => evaluate(hub, '[...document.querySelectorAll(".find-group")].map(group => group.getAttribute("aria-label"))')
  await until('mail and the calendar', async () => {
    const found = await groups()
    return found.includes('Mail') && found.includes('Calendar')
  })
  const letter = 'document.querySelector(\'.find-group[aria-label="Mail"] a\')'
  assert.equal(await evaluate(hub, `${letter}.getAttribute('href')`), 'xrnmail://thread/alex%40example.com/t1')
  ok('Search shows the hub\'s results and, from the laptop\'s helper, its mail')

  // A letter opens in xrnmail, through the desktop; nothing in the window moves.
  assert.equal(fs.existsSync(outsideFile), false, 'nothing has been let out until now')
  await evaluate(hub, `${letter}.click(), true`)
  await until('the letter handed to the desktop', () => fs.existsSync(outsideFile))
  assert.equal(fs.readFileSync(outsideFile, 'utf8'), 'xrnmail://thread/alex%40example.com/t1\n')
  assert.equal((await sidebar(shell)).current, 'search')
  ok('a mail result is handed to the desktop as an xrnmail: link')

  // --open= goes to an address of the window's own, in the window that is open.
  const open = async address => {
    const starting = launch(await freePort(), [`--open=${address}`])
    assert.notEqual(await Promise.race([starting.exited, sleep(20_000).then(() => 'still running')]), 'still running')
  }
  await evaluate(hub, 'window.__sameDocument = true')
  await open('/xrnhub/#search/japan')
  await until('the search asked for', () => evaluate(hub, 'document.querySelector("input[type=search]")?.value === "japan"'))
  assert.equal(await evaluate(hub, 'window.__sameDocument === true'), true, 'not loaded again')
  await open('/xrnimg/#search/beach')
  await until('Photos at its address', async () => (await sidebar(shell)).current === 'photos')
  await until('the photos page there', async () => (await targets(debugPort)).some(t => t.url === `${server}/xrnimg/#search/beach`))
  await open('/xrnhub/api/services')
  await open('https://example.invalid/')
  await sleep(500)
  assert.equal((await sidebar(shell)).current, 'photos', 'an address that is no page of the window\'s changes nothing')
  assert.ok((await targets(debugPort)).every(t => !t.url.includes('/api/services') && !t.url.includes('example.invalid')))
  ok('a second start with --open= shows one of the window\'s pages at its address, and no other address')

  await evaluate(shell, 'document.querySelector(\'.item[data-page="today"]\').click(), true')
  await until('Today after searching', async () => (await sidebar(shell)).current === 'today')
}

/** A made-up device login on the demo server, as xrn-device writes it, and its header file. */
function makeDeviceLogin(demoFolder, headerFolder, services) {
  const id = crypto.randomBytes(4).toString('hex')
  const secret = crypto.randomBytes(32).toString('base64url')
  const sha256 = crypto.createHash('sha256').update(secret).digest('hex')
  const entry = { id, user: 'tester', device: 'hub-window', services, sha256, created: Math.floor(Date.now() / 1000) }
  fs.writeFileSync(path.join(demoFolder, 'device-tokens.json'), JSON.stringify({ tokens: [entry] }), { mode: 0o600 })
  fs.mkdirSync(headerFolder, { recursive: true, mode: 0o700 })
  fs.writeFileSync(path.join(headerFolder, 'hub-window.header'), `${['Authorization:', 'Bearer', ['xrndev', id, secret].join('_')].join(' ')}\n`, { mode: 0o600 })
  return id
}

/** The window on a device login, with a profile, a server and an xrn-secret folder of its own. */
async function deviceLogin(ok) {
  const port = await freePort()
  const demoFolder = path.join(scratch, 'demo-device')
  const demo = start('python3', [path.join(REPO, 'tests', 'demo_server.py'), demoFolder, '--port', String(port)], {})
  await until('the second demo server', async () => (await fetch(`http://127.0.0.1:${port}/xrnhub/health`)).ok)
  const { server, logins, wallet, stop } = await withPages(`http://127.0.0.1:${port}`)
  const password = fs.readFileSync(path.join(demoFolder, 'password'), 'utf8').trim()
  const headerFolder = path.join(scratch, 'runtime', 'xrn-secret')
  const id = makeDeviceLogin(demoFolder, headerFolder, ['xrnhub', 'xrnloop'])
  const deviceProfile = path.join(scratch, 'profile-device')
  const environment = { ...env, XRNHUB_DESKTOP_DATA: deviceProfile, XRNHUB_DESKTOP_DEVICE: headerFolder, XRNHUB_DESKTOP_HELPER: '' }
  const sessionPosts = () => demo.output().match(/"POST \/xrnhub\/api\/session /g)?.length ?? 0

  const debugPort = await freePort()
  let app = launch(debugPort, [], environment)
  let shell = await shellTarget(debugPort)
  await until('the set-up panel', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  assert.deepEqual(await evaluate(shell, '[...document.querySelectorAll("main form input")].map(i => i.name)'), ['address'])
  await evaluate(shell, `(() => {
    const form = document.querySelector('main form')
    form.address.value = ${JSON.stringify(server)}
    form.requestSubmit()
    return true
  })()`)
  let hub = await pageTarget(debugPort, `${server}/xrnhub/`)
  await until('the hub signed in by the device login', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  await until('the set-up panel gone', async () => (await sidebar(shell)).panel === null)
  const cookies = (await send(hub, 'Network.getCookies', { urls: [`${server}/xrnhub/`] })).cookies
  assert.deepEqual(cookies.filter(c => c.name === 'xrn_session'), [], 'no session cookie')
  assert.equal(sessionPosts(), 0, 'nothing signed in with a password')
  assert.equal(await evaluate(hub, 'fetch("api/today", { headers: { "X-Xrn-Client": "xrnhub" } }).then(r => r.status)'), 200)
  await until('the habits and blocks pages will try their API', () => evaluate(hub, 'localStorage.getItem("xrn.signedIn") === "true"'))
  const settings = JSON.parse(fs.readFileSync(path.join(deviceProfile, 'settings.json'), 'utf8'))
  assert.equal(settings.deviceId, id)
  assert.ok(!fs.existsSync(path.join(deviceProfile, 'secrets.json')) || !JSON.parse(fs.readFileSync(path.join(deviceProfile, 'secrets.json'), 'utf8')).sync)
  await evaluate(shell, 'document.getElementById("settings").click(), true')
  await until('settings', async () => (await sidebar(shell)).panel === 'Settings')
  const facts = await evaluate(shell, 'document.querySelector(".facts").textContent')
  assert.ok(facts.includes('Device login') && facts.includes(id), facts)
  await evaluate(shell, 'document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })), true')
  assert.equal(await evaluate(hub, 'typeof window.xrnhubMail'), 'undefined', 'no helper, no call to it')
  ok('with a device login, setting up asks only the address, and the pages are signed in with no cookie and no password')

  for (const [page, at] of [['documents', '/xrndoc/'], ['cards', '/xrnlrn/'], ['wallet', '/xrnwal/']]) {
    await evaluate(shell, `document.querySelector('.item[data-page="${page}"]').click(), true`)
    await until(`${page} drawn`, async () => evaluate(await pageTarget(debugPort, `${server}${at}`), 'document.readyState === "complete" && typeof save === "function"'))
  }
  const token = ['Bearer xrndev', id, ''].join('_')
  const walletPage = await pageTarget(debugPort, `${server}/xrnwal/`)
  await until('the Wallet on its Home', () => evaluate(walletPage, 'window.opened === "home"'))
  assert.deepEqual([...new Set(logins.map(([service]) => service))].sort(), ['xrndoc', 'xrnlrn', 'xrnwal'])
  assert.ok(logins.every(([, sentLogin]) => sentLogin?.startsWith(token)), 'Documents, Cards and the Wallet carry the token')
  assert.ok(logins.some(([service, , , asked, client]) => service === 'xrnwal' && asked === 'state' && client === 'xrnwal-web'), 'the Wallet asked for the wallet')
  ok('Documents, Cards and the Wallet are signed in by the device login too, and the Wallet opens on its Home')

  // A device login that doesn't name xrnwal, made before the Wallet's page: xrnwal-sync answers 403,
  // and the Wallet alone goes back to the cookie. A window on a device login has none, so the Wallet
  // shows its own sign-in form; the window stays signed in, and the other pages keep the token.
  wallet.refuses = true
  logins.length = 0
  await evaluate(walletPage, 'setTimeout(() => location.reload()), true')
  await until('the Wallet asked again with no token', () => logins.some(([service, sentLogin, , asked]) => service === 'xrnwal' && asked === 'state' && sentLogin === null))
  await until('the Wallet\'s own sign-in form', () => evaluate(walletPage, 'window.opened === "signin"'))
  await until('Documents loaded again', () => logins.some(([service]) => service === 'xrndoc'))
  assert.ok(logins.filter(([service]) => service !== 'xrnwal').every(([, sentLogin]) => sentLogin?.startsWith(token)), 'the other pages keep the token')
  assert.notEqual((await sidebar(shell)).status, 'Signed out')
  wallet.refuses = false
  await evaluate(shell, 'document.querySelector(\'.item[data-page="today"]\').click(), true')
  ok('a device login that doesn\'t reach xrnwal leaves the Wallet to its own sign-in form, and the rest signed in')

  // Started again: on the token at once, with nothing to sign in.
  for (const target of await targets(debugPort)) await fetch(`http://127.0.0.1:${debugPort}/json/close/${target.id}`).catch(() => {})
  assert.notEqual(await Promise.race([app.exited, sleep(20_000).then(() => 'still running')]), 'still running')
  const debugPort2 = await freePort()
  app = launch(debugPort2, ['--open=/xrnhub/#search/dent'], environment)
  shell = await shellTarget(debugPort2)
  hub = await pageTarget(debugPort2, `${server}/xrnhub/`)
  await until('the hub signed in again', () => evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")'))
  assert.equal(sessionPosts(), 0)
  await until('the search it was started with', () => evaluate(hub, '!!document.querySelector(".find-group") && document.querySelector("input[type=search]").value === "dent"'))
  assert.deepEqual(await evaluate(hub, '[...document.querySelectorAll(".find-group")].filter(group => group.getAttribute("aria-label") === "Mail")'), [], 'no helper, no mail')
  assert.equal((await sidebar(shell)).current, 'search')
  ok('started again with --open=, the device login signs the pages in at once, at that address')

  // Revoked on the server: the window stops sending it at its first refusal, so however often the
  // pages load, the address isn't locked out, and the password still signs in.
  fs.writeFileSync(path.join(demoFolder, 'device-tokens.json'), JSON.stringify({ tokens: [] }), { mode: 0o600 })
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('the hub\'s own sign-in form', () => evaluate(hub, '!!document.querySelector(".signin")'), 30_000)
  await until('signed out in the sidebar', async () => (await sidebar(shell)).status === 'Signed out')
  for (let i = 0; i < 12; i++) {
    await evaluate(shell, 'window.xrnhub.retry()')
    await sleep(150)
  }
  hub = await pageTarget(debugPort2, `${server}/xrnhub/`)
  await until('the hub\'s sign-in form again', () => evaluate(hub, '!!document.querySelector(".signin")'))
  const signedIn = await evaluate(hub, `fetch("api/session", { method: "POST", credentials: "same-origin",
    headers: { "X-Xrn-Client": "xrnhub", Authorization: "Basic " + btoa("tester:${password}") } }).then(r => r.status)`)
  assert.equal(signedIn, 200, 'the password still signs in: the revoked token didn\'t lock the address out')
  ok('a revoked device login stops at its first refusal; the pages fall back to their own sign-in, and the address isn\'t locked out')

  // A new one, and signing out: the token goes nowhere until setting up again, even after a restart.
  const id2 = makeDeviceLogin(demoFolder, headerFolder, ['xrnhub', 'xrnloop'])
  await until('the new login checked', async () => {
    await evaluate(shell, 'window.xrnhub.retry()')
    return JSON.parse(fs.readFileSync(path.join(deviceProfile, 'settings.json'), 'utf8')).deviceId === id2
  })
  await evaluate(shell, 'window.xrnhub.signOut()')
  await until('the set-up panel after signing out', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  for (const target of await targets(debugPort2)) await fetch(`http://127.0.0.1:${debugPort2}/json/close/${target.id}`).catch(() => {})
  assert.notEqual(await Promise.race([app.exited, sleep(20_000).then(() => 'still running')]), 'still running')
  const debugPort3 = await freePort()
  app = launch(debugPort3, [], environment)
  shell = await shellTarget(debugPort3)
  await until('the set-up panel after a restart', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  assert.equal((await targets(debugPort3)).filter(t => t.url.startsWith(server)).length, 0, 'no page loads')
  assert.equal(await evaluate(shell, 'document.querySelector("main form").address.value'), server)
  ok('signed out, the device login waits for setting up again, even after a restart')

  for (const target of await targets(debugPort3)) await fetch(`http://127.0.0.1:${debugPort3}/json/close/${target.id}`).catch(() => {})
  await Promise.race([app.exited, sleep(20_000)])
  stop()
  demo.kill('SIGTERM')
  await demo.exited
}

/**
 * Stand-ins for the Documents, Cards and Wallet pages, before a demo server that has none of them: they
 * answer with the header xrndoc sends (its page in a browsing group of its own), save a made-up file,
 * hold something unsaved when told to, and send a last request as they close. The server takes its time
 * over that one. The Wallet starts as xrnwal's page does: it asks for the wallet (GET state, with its
 * X-Xrn-Client), which a device login or the session cookie opens, and draws Home on 200 or its own
 * sign-in form on 401 or 403 (`opened`). With `wallet.refuses`, a device login gets xrnwal-sync's 403
 * for one that doesn't name xrnwal. Resolves to the server, what it was sent, and for each request the
 * page, the login, the cookies, what it asked for and its X-Xrn-Client.
 */
async function withPages(demo) {
  const sent = []
  const logins = []
  const wallet = { refuses: false }
  const startUp = `fetch('state', { headers: { 'X-Xrn-Client': 'xrnwal-web' }, cache: 'no-store', credentials: 'same-origin' })
      .then(r => { window.opened = r.status === 200 ? 'home' : 'signin' })`
  const page = name => `<!doctype html><meta charset="utf-8"><title>A made-up page</title><script>
    ${name === 'xrnwal' ? startUp : ''}
    addEventListener('beforeunload', e => { if (window.unsaved) e.preventDefault() })
    addEventListener('pagehide', () => fetch('api/last', { method: 'POST', body: document.title, keepalive: true }))
    window.save = () => {
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob(['%PDF-1.7 made up'], { type: 'application/octet-stream' }))
      a.download = 'Lease 2026.pdf'
      a.click()
      URL.revokeObjectURL(a.href)
      return true
    }</script><p>Made up</p>`
  const server = http.createServer((request, reply) => {
    const own = /^\/(xrndoc|xrnlrn|xrnwal)\/(api\/last|state)?$/.exec(request.url)
    if (!own) {
      const onward = http.request(`${demo}${request.url}`, { method: request.method, headers: request.headers }, answer => {
        reply.writeHead(answer.statusCode, answer.headers)
        answer.pipe(reply)
      })
      onward.on('error', () => reply.destroy())
      return void request.pipe(onward)
    }
    const [, name, asked = ''] = own
    const login = request.headers.authorization ?? null
    const cookie = request.headers.cookie ?? ''
    const client = request.headers['x-xrn-client'] ?? null
    logins.push([name, login, cookie, asked, client])
    if (asked === 'state') {
      if (name !== 'xrnwal') return void reply.writeHead(404).end()
      // xrnwal-sync: a device login opens the wallet, or 403s when it doesn't name xrnwal; the cookie
      // counts only with the page's X-Xrn-Client.
      const device = login?.startsWith('Bearer ')
      const status = device ? (wallet.refuses ? 403 : 200) : client === 'xrnwal-web' && /(^|; )xrn_session=/.test(cookie) ? 200 : 401
      return void reply.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end('{}')
    }
    let body = ''
    request.on('data', chunk => { body += chunk })
    request.on('end', () => setTimeout(() => {
      if (asked) sent.push(name)
      reply.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cross-Origin-Opener-Policy': 'same-origin', 'Cache-Control': 'no-store' })
      reply.end(asked ? 'ok' : page(name))
    }, asked ? 700 : 0))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  return { server: `http://127.0.0.1:${server.address().port}`, sent, logins, wallet, stop: () => { server.close(); server.closeAllConnections() } }
}

/** A page with something unsaved: it stays until the window has asked, and may be left. */
async function unsaved(ok) {
  const port = await freePort()
  const demoFolder = path.join(scratch, 'demo-unsaved')
  const demo = start('python3', [path.join(REPO, 'tests', 'demo_server.py'), demoFolder, '--port', String(port)], {})
  await until('the third demo server', async () => (await fetch(`http://127.0.0.1:${port}/xrnhub/health`)).ok)
  const password = fs.readFileSync(path.join(demoFolder, 'password'), 'utf8').trim()
  const { server, sent, logins, stop } = await withPages(`http://127.0.0.1:${port}`)
  const environment = { ...env, XRNHUB_DESKTOP_DATA: path.join(scratch, 'profile-unsaved'), XRNHUB_DESKTOP_HELPER: '' }
  let debugPort = await freePort()
  let app = launch(debugPort, [], environment)
  let shell = await shellTarget(debugPort)
  await until('the set-up panel', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  await setUp(shell, server, 'tester', password)
  const hubDrawn = () => until('the hub', async () => {
    const hub = await pageTarget(debugPort, `${server}/xrnhub/`)
    return evaluate(hub, '!!document.querySelector(".frame") && !document.querySelector(".signin")')
  })
  await hubDrawn()
  await until('the set-up panel gone', async () => (await sidebar(shell)).panel === null)
  const open = async (id, at) => {
    await evaluate(shell, `document.querySelector('.item[data-page="${id}"]').click(), true`)
    await until(id, async () => (await sidebar(shell)).current === id)
    const page = await pageTarget(debugPort, `${server}${at}`)
    await until(`${id} drawn`, () => evaluate(page, 'document.readyState === "complete" && typeof save === "function"'))
    return page
  }
  const asked = () => (fs.existsSync(`${leaveFile}.asked`) ? fs.readFileSync(`${leaveFile}.asked`, 'utf8').trim().split('\n') : [])

  // The Wallet, last in the sidebar, is xrnwal-sync's own page: the window's session cookie reaches it,
  // and no password goes with it.
  const walletPage = await open('wallet', '/xrnwal/')
  await until('the Wallet on its Home', () => evaluate(walletPage, 'window.opened === "home"'))
  const wallet = logins.filter(([service]) => service === 'xrnwal')
  assert.ok(wallet.length > 0 && wallet.every(([, sentLogin, cookie]) => sentLogin === null && /(^|; )xrn_session=/.test(cookie)),
    JSON.stringify(wallet.map(([service, sentLogin, cookie]) => [service, sentLogin, cookie.replace(/=[^;]*/g, '=…')])))
  assert.ok(wallet.some(([, , , asked, client]) => asked === 'state' && client === 'xrnwal-web'), 'the Wallet asked for the wallet')
  ok('the Wallet opens at /xrnwal/ on its Home, signed in by the window\'s session, with no password')

  let documents = await open('documents', '/xrndoc/')
  assert.equal(await evaluate(documents, 'getComputedStyle(document.documentElement, "::-webkit-scrollbar").width'), '10px', 'the window\'s own style reached it')
  await evaluate(documents, 'save()')
  await until('the file', () => fs.existsSync(path.join(savedFolder, 'Lease 2026.pdf')))
  assert.equal(fs.readFileSync(path.join(savedFolder, 'Lease 2026.pdf'), 'utf8'), '%PDF-1.7 made up')
  ok('a page in a browsing group of its own (Documents) opens in the window, and saves a file')

  // A drill on the Cards page goes to full screen and asks for every key: it has the whole window
  // then, and the sheet again afterwards, also when another page comes to the front meanwhile.
  const cards = await open('cards', '/xrnlrn/')
  const size = async of => `${await evaluate(of, '[innerWidth, innerHeight]')}`
  const onSheet = await size(cards)
  const fill = () => evaluate(cards, 'document.documentElement.requestFullscreen().then(() => navigator.keyboard.lock()).then(() => "locked")')
  assert.notEqual(onSheet, await size(shell))
  assert.equal(await fill(), 'locked')
  await until('the whole window', async () => (await size(cards)) === (await size(shell)))
  await evaluate(cards, 'navigator.keyboard.unlock(), document.exitFullscreen()')
  await until('the sheet again', async () => (await size(cards)) === onSheet)
  await fill()
  await until('the whole window again', async () => (await size(cards)) === (await size(shell)))
  documents = await open('documents', '/xrndoc/')
  await until('the page out of full screen', () => evaluate(cards, 'document.fullscreenElement === null'))
  assert.equal(await size(documents), onSheet)
  ok('a page in full screen has the whole window and its keys, until it leaves or another is shown')

  // Loaded again: at once when nothing is unsaved, else only once the answer is to leave.
  await evaluate(documents, 'window.before = true')
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('loaded again', () => evaluate(documents, 'window.before === undefined && typeof save === "function"'))
  assert.deepEqual(asked(), [], 'nothing unsaved, nothing asked')
  await evaluate(documents, 'window.unsaved = window.before = true')
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('the question', () => asked().length === 1)
  assert.deepEqual(asked(), ['Documents: not saved'])
  await sleep(300)
  assert.equal(await evaluate(documents, 'window.before'), true, 'it stayed')
  fs.writeFileSync(leaveFile, 'leave')
  await evaluate(shell, 'window.xrnhub.retry()')
  await until('loaded again after leaving', () => evaluate(documents, 'window.before === undefined && typeof save === "function"'))
  assert.equal(asked().length, 2)
  ok('a page with something unsaved is loaded again only once the window has asked')

  // From another page: signing out and closing the window bring it to the front and ask.
  fs.writeFileSync(leaveFile, 'stay')
  documents = await pageTarget(debugPort, `${server}/xrndoc/`)
  await evaluate(documents, 'window.unsaved = window.before = true')
  await open('cards', '/xrnlrn/')
  assert.equal(await evaluate(shell, 'window.xrnhub.signOut()'), false)
  assert.equal((await sidebar(shell)).current, 'documents', 'shown as it is asked about')
  assert.equal(await evaluate(documents, 'window.before'), true)
  await open('cards', '/xrnlrn/')
  app.kill('SIGTERM')
  await until('the question', () => asked().length === 4)
  await sleep(500)
  assert.equal(app.exitCode, null, 'the window stays')
  assert.equal((await sidebar(shell)).current, 'documents')
  assert.equal(await evaluate(documents, 'window.before'), true)
  ok('signing out and closing the window ask about a page with something unsaved, and go no further when it stays')

  // Signed out with nothing to ask about: what a page sends as it closes goes before the session ends.
  await evaluate(documents, 'window.unsaved = false')
  sent.length = 0
  await evaluate(shell, 'window.xrnhub.signOut()')
  await until('the set-up panel after signing out', async () => (await sidebar(shell)).panel === 'Sign in to the home server')
  assert.deepEqual([...sent].sort(), ['xrndoc', 'xrnlrn', 'xrnwal'])
  assert.equal(asked().length, 4)
  await setUp(shell, server, 'tester', password)
  await until('the set-up panel gone again', async () => (await sidebar(shell)).panel === null)
  ok('signing out, what the pages send as they close arrives first')

  // Left, the window closes, and what both pages sent as they went arrived.
  // (A second SIGTERM ends Electron outright, so this is another start.)
  app.kill('SIGKILL')
  await app.exited
  debugPort = await freePort()
  app = launch(debugPort, ['--page=today'], environment)
  shell = await shellTarget(debugPort)
  await hubDrawn() // signed in: nothing loads the pages again from here
  await evaluate(await open('documents', '/xrndoc/'), 'window.unsaved = true')
  await open('cards', '/xrnlrn/')
  fs.writeFileSync(leaveFile, 'leave')
  sent.length = 0
  app.kill('SIGTERM')
  assert.notEqual(await Promise.race([app.exited, sleep(20_000).then(() => 'still running')]), 'still running')
  assert.equal(asked().length, 5, 'asked once')
  assert.deepEqual([...sent].sort(), ['xrndoc', 'xrnlrn'])
  ok('left, the window closes, after what its pages sent as they closed has arrived')
  stop()
  demo.kill('SIGTERM')
  await demo.exited
}

/** Stops everything the test started and waits for it to end, at most 5 s. */
async function stopAll() {
  const running = launched.filter(child => child.exitCode === null && child.signalCode === null)
  for (const child of running) child.kill('SIGTERM')
  await Promise.race([Promise.all(running.map(child => child.exited)), sleep(5_000)])
}

main().catch(error => {
  console.error(`FAIL - ${error.stack || error}`)
  for (const child of launched) {
    const tail = child.output().slice(-2500)
    if (tail.trim()) console.error(`--- ${child.spawnargs.slice(0, 2).join(' ')}\n${tail}`)
  }
  console.error(`left in ${scratch}`)
  for (const child of launched) if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM')
  setTimeout(() => process.exit(1), 3000)
})
