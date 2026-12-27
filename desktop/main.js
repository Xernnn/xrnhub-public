'use strict'
// xrnhub as a desktop app: one window over every page the home server has, so none of them needs
// a browser tab. The sidebar is this app's own page (shell/); each server page is the server's own,
// loaded into a view beside it, and kept loaded once opened, so going back to it is instant and it
// keeps what it was showing, until it has been in the background for half an hour: then it is
// closed and loaded again where it was when it's next shown (pages.idleViews). The pages share one
// sign-in: the window's device login when the keyring holds one (device.js), so the window keeps no
// password, else the sync password, kept between starts.

const { app, BrowserWindow, Menu, WebContentsView, dialog, ipcMain, nativeTheme, safeStorage, session, shell } = require('electron')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const device = require('./device')
const installed = require('./installed')
const mail = require('./mail')
const pages = require('./pages')
const themes = require('./theme')
const { Logins } = require('./logins')
const { Store } = require('./store')

const SHELL_PAGE = path.join(__dirname, 'shell', 'index.html')
const PRELOAD = path.join(__dirname, 'preload.js')
const HUB_PRELOAD = path.join(__dirname, 'hub-preload.js')
// What the hub's own view has beside the others', with the mail helper installed: the one call to it.
const HUB_EXTRA = { preload: HUB_PRELOAD, additionalArguments: ['--xrnhub-mail'] }
const PARTITION = 'persist:hub'
const CLIENT = 'xrnhub' // the X-Xrn-Client the hub's own page sends; a cookie counts only with it
// Where the pages go before the sidebar has said (shell.css: the sidebar's width, the frame's gap).
const SHEET_GUESS = { left: 216, gap: 8 }
const SHEET_RADIUS = 11
const STATUS_EVERY_MS = 60_000
const STATUS_IDLE_MS = 5 * 60_000
const RENEW_WITHIN_S = 3 * 86400
const REQUEST_TIMEOUT_MS = 15_000
const SIGN_OUT_TIMEOUT_MS = 4_000 // signing out goes on without the server
const IDLE_CHECK_MS = 5 * 60_000
const HOLDS_WAIT_MS = 1_000 // a page that can't say whether it holds something unsaved holds nothing back
const LAST_WORDS_MS = 4_000 // what the pages send as they close, before the window goes
// The laptop apps' versions, for the hub's Apps page: a while after the start, so the pages load
// first, then a few times a day while the window stays open (installed.js).
const VERSIONS_FIRST_MS = 30_000
const VERSIONS_EVERY_MS = 6 * 3600_000
const FIND_MAX = 200 // characters looked for on a page

// Its own folder, not ~/.config/xrnhub, which holds the bar widget's netrc. The window test moves
// it to a throwaway one; a packaged app never reads that.
app.setPath('userData', !app.isPackaged && process.env.XRNHUB_DESKTOP_DATA ? process.env.XRNHUB_DESKTOP_DATA : path.join(app.getPath('appData'), 'xrnhub-desktop'))

// A debugging port would let any program running as this user read the pages and their cookie.
const DEBUG_SWITCHES = ['remote-debugging-port', 'remote-debugging-pipe', 'inspect', 'inspect-brk']
if (app.isPackaged && DEBUG_SWITCHES.some(name => app.commandLine.hasSwitch(name))) app.exit(1)

// Electron picks the Linux password store from XDG_CURRENT_DESKTOP and gives desktops it doesn't
// know (Hyprland among them) basic_text, a key built into every copy of Chromium, which this app
// refuses. Anywhere but KDE the Secret Service is the keyring. An explicit --password-store wins.
if (process.platform === 'linux' && !app.commandLine.hasSwitch('password-store') && !/kde/i.test(process.env.XDG_CURRENT_DESKTOP ?? '')) {
  app.commandLine.appendSwitch('password-store', 'gnome-libsecret')
}

// The pages have their own keys (t, r, 1-9 on the hub); Electron's default menu would take Alt and
// the zoom keys, and show a menu bar.
Menu.setApplicationMenu(null)

let win = null
let store = null
let logins = null
let hub = null // the pages' session
let origin = null // the server, once the app is set up
let active = 'server'
let panel = null // null, 'setup', 'settings' or 'sign-in'
let question = null // the password box's question, while panel is 'sign-in'
let status = { reachable: null, signedIn: null, down: [], at: 0 }
let theme = null // the frame's colours (theme.js)
let sheet = null // where the pages go: the sidebar page's sheet, in window pixels
let statusTimer = null
let idleTimer = null
let lastRenew = 0
let versionsSent = null // the versions the hub last took since this start, as JSON
let mailSearch = null // this laptop's mail, when the helper is installed
const login = new device.DeviceLogin() // the device login, when the keyring holds one
let deviceCheck = null // the hub being asked about it
let finding = null // the find bar while it's open: { view, text, request, found, at, asked }
const views = new Map() // view name -> { view, failed, leftAt: when it last left the front, or null while there }
const parked = new Map() // view name -> where its page was when it was closed for being idle
const outside = new pages.OutsideGate()
const writing = new Set() // the pages' requests on their way that write something
const letGo = new WeakSet() // pages being closed, asked about already
let closing = null // null, 'asking' (the pages, whether they hold something unsaved) or 'sure'
const pageSignOut = new pages.PageSignOut()

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', (_event, argv) => {
    if (win) {
      if (win.isMinimized()) win.restore()
      win.show()
      win.focus()
    }
    const asked = askedFor(argv)
    if (asked && origin && pages.takesPage(panel)) {
      panel = null
      show(asked.page, asked.url)
    }
  })
  app.whenReady().then(ready)
}

app.on('window-all-closed', () => app.quit())
app.on('will-quit', () => mailSearch?.stop())
app.on('before-quit', () => {
  hub?.cookies.flushStore().catch(() => {})
})
// No page may put a <webview> of its own in.
app.on('web-contents-created', (_event, contents) => {
  contents.on('will-attach-webview', event => event.preventDefault())
})

/** The page a start asks for: `--open=` at an address, `--page=` where it was. */
function askedFor(argv) {
  const opened = pages.openFromArgs(argv, origin)
  if (opened) return opened
  const page = pages.pageFromArgs(argv)
  return page && { page }
}

/** The mail helper, for the hub's Search page (mail.js). The window test names a stand-in, or none. */
function mailHelper() {
  if (!app.isPackaged && process.env.XRNHUB_DESKTOP_HELPER !== undefined) return process.env.XRNHUB_DESKTOP_HELPER || null
  return mail.helperFile(os.homedir())
}

/** Hands an address to the desktop. The window test has them written down instead, and opens nothing. */
function openOutside(url) {
  if (!app.isPackaged && process.env.XRNHUB_DESKTOP_OUTSIDE) fs.appendFileSync(process.env.XRNHUB_DESKTOP_OUTSIDE, `${url}\n`)
  else shell.openExternal(url).catch(() => {})
}

/**
 * Asks whether to leave a page that holds something unsaved, and answers whether to. The window test
 * names a file with the answer instead, and has what was asked written beside it.
 */
function leaves(name) {
  const asked = pages.leaveQuestion(pages.PAGES.find(page => page.view === name).label)
  if (!app.isPackaged && process.env.XRNHUB_DESKTOP_LEAVE) {
    fs.appendFileSync(`${process.env.XRNHUB_DESKTOP_LEAVE}.asked`, `${asked.message}\n`)
    return fs.readFileSync(process.env.XRNHUB_DESKTOP_LEAVE, 'utf8').trim() === 'leave'
  }
  return dialog.showMessageBoxSync(win, asked) === pages.LEAVE
}

/** Whether a page holds something it hasn't saved. One that failed, is loading or doesn't answer doesn't. */
async function holds({ view, failed }) {
  const contents = view.webContents
  if (failed || contents.isDestroyed() || contents.isCrashed() || contents.isLoadingMainFrame() || !origin || !contents.getURL().startsWith(origin)) return false
  const wait = new Promise(resolve => setTimeout(resolve, HOLDS_WAIT_MS, false))
  return (await Promise.race([contents.executeJavaScript(pages.HOLDS).catch(() => false), wait])) === true
}

/** The pages that hold something unsaved, by view name. */
async function holding() {
  const asked = [...views]
  const held = await Promise.all(asked.map(([, entry]) => holds(entry)))
  return asked.filter((_entry, i) => held[i]).map(([name]) => name)
}

/** Shows each page that holds something unsaved and asks about it. Resolves to whether all may go. */
async function mayLeaveAll() {
  for (const name of await holding()) {
    const page = pages.PAGES.find(p => p.view === name)
    if (pages.takesPage(panel) && pages.pageById(active)?.view !== name) {
      panel = null
      show(page.id)
    }
    if (!leaves(name)) return false
  }
  return true
}

/**
 * Closes a page as leaving it would, so it can send what it has left (its pagehide): a plain close()
 * ends it at once, unheard. Resolves once it is gone; one that doesn't answer is ended.
 */
function closeView(view) {
  const contents = view.webContents
  win?.contentView.removeChildView(view)
  if (contents.isDestroyed()) return Promise.resolve()
  letGo.add(contents)
  return new Promise(resolve => {
    const late = setTimeout(() => contents.close(), HOLDS_WAIT_MS)
    contents.once('destroyed', () => {
      clearTimeout(late)
      resolve()
    })
    contents.close({ waitForBeforeUnload: true })
  })
}

/** Closes every page, and waits for what they send as they go. */
async function leaveViews() {
  await closeViews()
  const until = Date.now() + LAST_WORDS_MS
  // The last requests start as the pages end; the app hears of them a moment later.
  do await new Promise(resolve => setTimeout(resolve, 50))
  while (writing.size && Date.now() < until)
}

/**
 * Closing the window closes its pages first, once those with something unsaved have been asked
 * about: a view is otherwise gone with the app, without a question or its last request.
 */
async function closeWindow() {
  if (closing) return
  closing = 'asking'
  try {
    if (!(await mayLeaveAll())) {
      closing = null
      return
    }
    await leaveViews()
  } catch (error) {
    console.error(error) // whatever went wrong, the window can still be closed
  }
  closing = 'sure'
  win?.close()
}

function keyring() {
  if (!app.isPackaged && process.env.XRNHUB_DESKTOP_KEYRING === 'memory') {
    // The window test's stand-in: kept only while the test runs, never in the real keyring.
    return { available: () => true, encrypt: text => Buffer.from(`test:${text}`), decrypt: data => data.toString().replace(/^test:/, '') }
  }
  return {
    available: () => {
      try {
        if (!safeStorage.isEncryptionAvailable()) return false
        return !(process.platform === 'linux' && safeStorage.getSelectedStorageBackend() === 'basic_text')
      } catch {
        return false
      }
    },
    encrypt: text => safeStorage.encryptString(text),
    decrypt: data => safeStorage.decryptString(data)
  }
}

/** xrn-secret's RAM folder, where the keyring's device logins are copied at login. */
function deviceFolder() {
  if (!app.isPackaged && process.env.XRNHUB_DESKTOP_DEVICE !== undefined) return process.env.XRNHUB_DESKTOP_DEVICE || null
  return process.env.XDG_RUNTIME_DIR ? path.join(process.env.XDG_RUNTIME_DIR, 'xrn-secret') : null
}

/** Reads the device login's file again; returns whether it changed (a new one, or none now). */
function readDevice() {
  return login.load(device.findToken(device.headerFiles(deviceFolder())), store.get('deviceId'))
}

async function ready() {
  store = new Store(app.getPath('userData'), keyring())
  // A password typed into a server's box isn't kept while the device login stands in for it.
  logins = new Logins(store, group => !(group === 'sync' && login.usable()))
  hub = session.fromPartition(PARTITION)
  hub.setPermissionRequestHandler((_contents, permission, callback, details) => callback(!!origin && pages.allowedPermission(permission, details.requestingUrl, origin)))
  hub.setPermissionCheckHandler((_contents, permission, requestingOrigin) => !!origin && pages.allowedPermission(permission, requestingOrigin, origin))
  // The spellchecker would fetch its dictionaries from Google on first use; nothing here needs it.
  hub.setSpellCheckerEnabled(false)
  session.defaultSession.setSpellCheckerEnabled(false)
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false))
  session.defaultSession.setPermissionCheckHandler(() => false)
  // A page's own Sign out ends the session for every page: the app signs out with it, rather than
  // sign straight back in with the kept password at the next status check.
  // The device login goes on each request to the window's pages, and comes off one sent elsewhere.
  hub.webRequest.onBeforeSendHeaders({ urls: ['http://*/*', 'https://*/*'] }, (details, callback) => {
    const headers = origin ? login.prepare(details.id, details.url, origin, details.requestHeaders) : null
    callback(headers ? { requestHeaders: headers } : {})
  })
  hub.webRequest.onSendHeaders({ urls: ['http://*/*', 'https://*/*'] }, details => {
    if (!['GET', 'HEAD', 'OPTIONS'].includes(details.method)) writing.add(details.id)
    if (origin && details.webContentsId) pageSignOut.sending(details.webContentsId, details.method, details.url, origin)
  })
  hub.webRequest.onCompleted({ urls: ['http://*/*', 'https://*/*'] }, details => {
    writing.delete(details.id)
    if (!origin) return
    const said = login.answered(details.id, details.url, origin, details.statusCode)
    if (said) setImmediate(() => deviceFailed(said))
    if (!details.webContentsId) return
    if (pageSignOut.heard(details.webContentsId, details.method, details.url, details.statusCode, origin)) setImmediate(() => signOut(false))
  })
  hub.webRequest.onErrorOccurred({ urls: ['http://*/*', 'https://*/*'] }, details => {
    writing.delete(details.id)
    login.dropped(details.id)
  })
  hub.on('will-download', (_event, item) => {
    // The window test has files saved in its own folder: the save dialog would open on the desktop.
    if (!app.isPackaged && process.env.XRNHUB_DESKTOP_DOWNLOADS) item.setSavePath(path.join(process.env.XRNHUB_DESKTOP_DOWNLOADS, path.basename(item.getFilename())))
    else item.setSaveDialogOptions({ defaultPath: path.join(app.getPath('downloads'), item.getFilename()) })
  })
  app.on('login', onLogin)
  loadTheme()
  watchTheme()
  registerIpc()
  const helper = mailHelper()
  mailSearch = helper && new mail.MailSearch(helper)

  const saved = pages.normaliseAddress(store.get('address') ?? '')
  origin = saved.origin ?? null
  readDevice()
  // Signed out with a device login at hand: setting up again is one press.
  if (origin && login.token && store.get('device') === 'off') panel = 'setup'
  const asked = askedFor(process.argv)
  active = asked?.page ?? pages.currentId(store.get('page')) ?? 'server'
  createWindow()
  if (!origin || panel === 'setup') {
    panel = 'setup'
    return layout()
  }
  if (app.isPackaged) {
    setTimeout(reportVersions, VERSIONS_FIRST_MS)
    setInterval(reportVersions, VERSIONS_EVERY_MS)
  }
  // Beside the first page, not before it: a server that doesn't answer would hold the window on its
  // loading dots until the sign-in timed out. Pages loaded before a renewal start again after it.
  const renewing = signInPages()
  show(active, asked?.url)
  startStatus()
  renewing.then(renewed => renewed && reloadViews()).catch(() => {})
}

function themePath() {
  return !app.isPackaged && process.env.XRNHUB_DESKTOP_THEME ? process.env.XRNHUB_DESKTOP_THEME : themes.themeFile(os.homedir())
}

/**
 * The frame in the desktop theme's colours, and the pages in its light or dark, so the window looks
 * like the rest of the desktop. Without a theme, both follow the system.
 */
function loadTheme() {
  const colors = themes.readColors(themePath())
  const source = themes.themeSource(colors)
  if (nativeTheme.themeSource !== source) nativeTheme.themeSource = source
  const next = themes.frameColours(colors, nativeTheme.shouldUseDarkColors)
  const changed = JSON.stringify(next) !== JSON.stringify(theme)
  theme = next
  if (!changed) return
  win?.setBackgroundColor(theme.frame)
  for (const { view } of views.values()) view.setBackgroundColor(theme.sheet)
  broadcast()
}

/** `omarchy theme set` replaces the theme's folder and rewrites theme.name beside it. */
function watchTheme() {
  let timer = null
  const again = () => {
    clearTimeout(timer)
    timer = setTimeout(loadTheme, 300)
  }
  try {
    fs.watch(path.dirname(path.dirname(themePath())), again).on('error', () => {})
  } catch {
    // No Omarchy here: the system's light or dark still reaches the window.
  }
  // The system turning light or dark matters only when the theme doesn't say which it is.
  nativeTheme.on('updated', () => {
    if (nativeTheme.themeSource === 'system') again()
  })
}

/** The window's first size. Hyprland tiles it straight away; the screenshot runs ask for a tile's size. */
function firstSize() {
  const asked = !app.isPackaged && /^(\d{3,4})x(\d{3,4})$/.exec(process.env.XRNHUB_DESKTOP_SIZE ?? '')
  return asked ? { width: Number(asked[1]), height: Number(asked[2]) } : { width: 1320, height: 880 }
}

function createWindow() {
  win = new BrowserWindow({
    ...firstSize(),
    minWidth: 480,
    minHeight: 400,
    title: 'xrnhub',
    show: false,
    backgroundColor: theme.frame,
    webPreferences: { preload: PRELOAD, contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false }
  })
  win.once('ready-to-show', () => win?.show())
  win.on('close', event => {
    if (closing === 'sure') return
    event.preventDefault()
    closeWindow()
  })
  win.on('closed', () => {
    win = null
    clearInterval(statusTimer)
    clearInterval(idleTimer)
  })
  idleTimer = setInterval(closeIdle, IDLE_CHECK_MS)
  win.on('resize', layout)
  win.on('focus', () => {
    if (Date.now() - status.at > 15_000) pollStatus()
  })
  const contents = win.webContents
  // The sidebar is this app's own file and stays it; its links are buttons.
  contents.on('will-navigate', event => event.preventDefault())
  contents.setWindowOpenHandler(() => ({ action: 'deny' }))
  contents.on('before-input-event', (event, input) => shortcut(event, input, null))
  contents.on('did-finish-load', () => broadcast())
  win.loadFile(SHELL_PAGE).catch(() => {})
}

/** Where the pages go: the sheet the sidebar page draws, or a guess at it until it says. */
function sheetBounds() {
  if (sheet) return sheet
  const [width, height] = win.getContentSize()
  const { left, gap } = SHEET_GUESS
  return { x: left + 1, y: gap + 1, width: Math.max(0, width - left - gap - 2), height: Math.max(0, height - 2 * gap - 2) }
}

/** Places the views on the sheet, and shows only the page in front, unless a panel covers it. */
/** A page goes to full screen or back: it has the whole window then, not the sheet, and its keys to itself. */
function setFull(entry, full) {
  if (!win || !!entry.full === full) return
  entry.full = full
  win.setFullScreen(full)
  layout()
}

/** Out of full screen from here, where the page doesn't do it: another one came to the front, or it stopped. */
function leaveFull(entry) {
  entry.full = false
  win.setFullScreen(false)
  if (!entry.view.webContents.isCrashed()) entry.view.webContents.executeJavaScript('document.fullscreenElement && document.exitFullscreen()').catch(() => {})
}

function layout() {
  if (!win) return
  const bounds = sheetBounds()
  const front = frontView()
  const now = Date.now()
  // The bar is about the page it was opened on, in the frame that one stands in.
  const found = finding && views.get(finding.view)
  if (finding && (finding.view !== front || !found || found.failed || found.full)) endFind()
  for (const [name, entry] of views) {
    if (entry.full && (name !== front || entry.failed)) leaveFull(entry)
    const [width, height] = win.getContentSize()
    entry.view.setBounds(entry.full ? { x: 0, y: 0, width, height } : bounds)
    entry.view.setBorderRadius(entry.full ? 0 : SHEET_RADIUS)
    entry.view.setVisible(name === front && !entry.failed)
    if (name === front) entry.leftAt = null
    else entry.leftAt ??= now
  }
  broadcast()
}

/** Opens the find bar for the page in front, or goes back to it with what it holds selected. */
function startFind() {
  const view = frontView()
  const entry = view && views.get(view)
  if (!entry || entry.failed) return
  finding ??= { view, text: '', request: 0, found: 0, at: 0, asked: 0 }
  finding.asked += 1
  broadcast()
  win.webContents.focus()
}

/** Looks for `text` on the page: the first match for new words, else the next one, or the one before. */
function findText(text, back) {
  const contents = finding && views.get(finding.view)?.view.webContents
  if (!contents) return false
  const fresh = text !== finding.text
  finding.text = text
  if (text) {
    finding.request = contents.findInPage(text, { forward: !back, findNext: fresh })
  } else {
    contents.stopFindInPage('clearSelection')
    Object.assign(finding, { request: 0, found: 0, at: 0 })
    broadcast()
  }
  return true
}

/** Closes the bar; the match it was on stays selected, as in a browser. */
function endFind() {
  const contents = finding && views.get(finding.view)?.view.webContents
  finding = null
  if (contents && !contents.isDestroyed() && !contents.isCrashed()) contents.stopFindInPage('keepSelection')
}

function frontView() {
  return origin && !panel ? pages.pageById(active)?.view ?? null : null
}

/**
 * Closes the pages left in the background a while, keeping where each was for when it comes back.
 * One that holds something unsaved stays.
 */
async function closeIdle() {
  if (!win) return
  // The page asked for stays even under a panel: a password box may be answering for it.
  for (const name of pages.idleViews(views, pages.pageById(active)?.view ?? null, Date.now())) {
    const entry = views.get(name)
    if (!entry || (await holds(entry)) || views.get(name) !== entry || entry.leftAt === null || !win) continue
    const { view } = entry
    const url = view.webContents.getURL()
    if (url && origin && url.startsWith(origin)) parked.set(name, url)
    views.delete(name)
    closeView(view)
  }
}

function snapshot() {
  const entry = views.get(pages.pageById(active)?.view)
  return {
    address: origin,
    user: store?.get('user') ?? null,
    active,
    theme,
    panel,
    question: question && { ...question, label: questionLabel(question) },
    find: finding && { text: finding.text, found: finding.found, at: finding.at, asked: finding.asked },
    problem: panel ? null : entry?.failed ?? null,
    status,
    keyring: store?.canKeep() ?? false,
    device: login.token ? { id: login.id, state: login.state } : null,
    pages: pages.PAGES.map(page => ({ id: page.id, label: page.label, group: page.group, icon: page.icon, key: pages.keyOf(page) }))
  }
}

function questionLabel(asked) {
  const page = origin && pages.pageById(pages.pageFor(asked.url, origin, null))
  return page ? page.label : asked.realm || 'the server'
}

function broadcast() {
  if (!win || win.webContents.isLoading()) return
  win.webContents.send('xrnhub:changed', snapshot())
}

function viewFor(name) {
  let entry = views.get(name)
  if (entry) return entry
  const view = new WebContentsView({
    webPreferences: { partition: PARTITION, contextIsolation: true, nodeIntegration: false, sandbox: true, webSecurity: true, safeDialogs: true, spellcheck: false, ...(name === 'hub' && mailSearch ? HUB_EXTRA : {}) }
  })
  view.setBackgroundColor(theme.sheet)
  entry = { view, failed: null, full: false, leftAt: Date.now() }
  views.set(name, entry)
  win.contentView.addChildView(view)
  guard(name, entry)
  return entry
}

/**
 * Keep each view on its own page. A link to another page shows that page instead (the hub's
 * Habits icon, xrnloop's link to Blocks); another site opens in the usual browser, at most one a
 * second, and never because the server redirected there.
 */
function guard(name, entry) {
  const contents = entry.view.webContents
  const follow = (url, event, redirect = false) => {
    const where = origin ? pages.route(url, origin, name) : { action: 'block' }
    if (where.action === 'stay') return true
    event?.preventDefault()
    if (where.action === 'switch') show(where.page, where.url)
    else if (where.action === 'outside' && !redirect && outside.allow(name)) openOutside(where.url)
    return false
  }
  contents.setWindowOpenHandler(({ url }) => {
    // A window of its own: the server's pages open in their view, nothing opens a second window.
    if (follow(url)) contents.loadURL(url).catch(() => {})
    return { action: 'deny' }
  })
  contents.on('will-navigate', event => follow(event.url, event))
  contents.on('will-redirect', event => {
    if (event.isMainFrame) follow(event.url, event, true)
  })
  // A frame inside a page may load only that page's own addresses; it never switches the window.
  contents.on('will-frame-navigate', event => {
    if (event.isMainFrame) return
    if (!origin || pages.route(event.url, origin, name).action !== 'stay') event.preventDefault()
  })
  // A page with something unsaved is being loaded again, or left: without an answer here it would
  // just stay, and Ctrl+R do nothing.
  contents.on('will-prevent-unload', event => {
    if (letGo.has(contents) || leaves(name)) event.preventDefault()
  })
  contents.on('dom-ready', () => {
    const url = contents.getURL()
    if (!origin || !url.startsWith(origin) || url.includes('/api/')) return
    contents.insertCSS(pages.PAGE_CSS).catch(() => {})
    if (pages.viewOf(url, origin) === 'hub') contents.insertCSS(pages.HUB_CSS).catch(() => {})
  })
  contents.on('did-navigate', (_event, url) => {
    if (finding?.view === name) {
      endFind()
      layout()
    }
    followed(name, url)
  })
  contents.on('found-in-page', (_event, result) => {
    // Counts come as the page is read through, and one asked for before the words changed says nothing now.
    if (finding?.view !== name || result.requestId !== finding.request) return
    finding.found = result.matches
    // The place among them comes in answers of its own, without one in the rest.
    if (result.activeMatchOrdinal || !result.matches) finding.at = result.activeMatchOrdinal
    broadcast()
  })
  contents.on('did-navigate-in-page', (_event, url, isMainFrame) => {
    if (isMainFrame) followed(name, url)
  })
  contents.on('did-fail-load', (_event, code, description, url, isMainFrame) => {
    // -3 is a load that was replaced by another one, which is no failure.
    if (!isMainFrame || code === -3) return
    entry.failed = { code, description, url }
    layout()
  })
  contents.on('render-process-gone', (_event, details) => {
    if (details.reason === 'clean-exit') return
    entry.failed = { code: 0, description: 'The page stopped.', url: contents.getURL() }
    layout()
  })
  contents.on('enter-html-full-screen', () => setFull(entry, true))
  contents.on('leave-html-full-screen', () => setFull(entry, false))
  // One that hangs while it has the keyboard would keep the desktop's shortcuts with it.
  contents.on('unresponsive', () => entry.full && contents.forcefullyCrashRenderer())
  contents.on('before-input-event', (event, input) => shortcut(event, input, name))
}

/** A page went somewhere by itself (the hub's own tabs): the sidebar follows. */
function followed(name, url) {
  if (!origin || pages.pageById(active)?.view !== name) return
  const page = pages.pageFor(url, origin, active)
  if (page && page !== active) {
    active = page
    store.set({ page })
    win?.setTitle(`${pages.pageById(page).label} · xrnhub`)
    broadcast()
  }
}

/** Brings a page to the front, at `url` if given, else where it was (or its start, the first time). */
function show(id, url) {
  const page = pages.pageById(id)
  if (!page || !origin || !win) return
  active = id
  store.set({ page: id })
  const entry = viewFor(page.view)
  const contents = entry.view.webContents
  const current = contents.getURL()
  let target = url
  if (!target && !current) target = parked.get(page.view) ?? pages.pageUrl(origin, page)
  parked.delete(page.view)
  // The hub's tabs are its #hash: changing only that keeps the page as it is, without loading again.
  if (!target && page.view === 'hub' && pages.pageFor(current, origin, null) !== id) target = pages.pageUrl(origin, page)
  if (target) {
    entry.failed = null
    contents.loadURL(target).catch(() => {})
  }
  win.setTitle(`${page.label} · xrnhub`)
  layout()
  if (!panel && !entry.failed) contents.focus()
}

function reload(entry, hard) {
  entry.failed = null
  const contents = entry.view.webContents
  const url = contents.getURL()
  // After a failed first load there is nothing to reload: start the page again.
  if (!url || url.startsWith('chrome-error:')) contents.loadURL(pages.pageUrl(origin, pages.pageById(active))).catch(() => {})
  else if (hard) contents.reloadIgnoringCache()
  else contents.reload()
  layout()
}

function activeEntry() {
  return views.get(pages.pageById(active)?.view) ?? null
}

/** The window's keys, pressed in the view [from], or in the sidebar (null). */
function shortcut(event, input, from) {
  if (input.type !== 'keyDown') return
  const ctrl = input.control || input.meta
  const key = input.key.length === 1 ? input.key.toLowerCase() : input.key
  const entry = activeEntry()
  if (entry?.full) return
  const contents = entry?.view.webContents
  const asked = ctrl && !input.alt && !input.shift ? pages.pageForKey(key, from) : null
  if (ctrl && !input.alt && !input.shift && key === 'f' && !pages.findsHere(from)) return
  if (asked) {
    if (origin && pages.takesPage(panel)) {
      panel = null
      show(asked)
    }
  } else if ((ctrl && !input.alt && key === 'r') || key === 'F5') {
    if (entry && !panel) reload(entry, input.shift)
  } else if (input.alt && !ctrl && (key === 'ArrowLeft' || key === 'ArrowRight')) {
    const history = contents?.navigationHistory
    if (key === 'ArrowLeft' && history?.canGoBack()) history.goBack()
    if (key === 'ArrowRight' && history?.canGoForward()) history.goForward()
  } else if (ctrl && !input.shift && !input.alt && key === 'f') {
    startFind()
  } else if (ctrl && !input.shift && !input.alt && key === 'q') {
    app.quit()
  } else if (ctrl && input.shift && key === 'i') {
    contents?.toggleDevTools()
  } else if (ctrl && !input.alt && (key === '=' || key === '+' || key === '-' || key === '0')) {
    // The pages are all on one server, so Chromium zooms them together.
    if (contents) contents.setZoomLevel(key === '0' ? 0 : contents.getZoomLevel() + (key === '-' ? -0.5 : 0.5))
  } else {
    return
  }
  event.preventDefault()
}

/** The hub's sign-in, which every cookie page shares. Resolves to the server's answer. */
function signInHub(server, user, password) {
  return hub.fetch(`${server}/xrnhub/api/session`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'X-Xrn-Client': CLIENT, Authorization: `Basic ${Buffer.from(`${user}:${password}`).toString('base64')}` },
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  })
}

/** The headers for the window's own request to `url`: the device login's where it belongs. */
function serverHeaders(url, headers) {
  const header = origin ? login.headerFor(url, origin) : null
  return header ? { ...headers, Authorization: header } : headers
}

/** Asks the hub with the device login alone (no cookie counts beside it). Resolves to its answer. */
function askWithDevice(server) {
  return hub.fetch(`${server}/xrnhub/api/services`, {
    headers: { 'X-Xrn-Client': CLIENT, Authorization: `Bearer ${login.token}` },
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  })
}

/**
 * Checks the device login with the hub, when there is one to check. Found right: kept as found
 * right, so the next start uses it at once, and the sync password is no longer kept, since nothing
 * here needs it now. Refused: forgotten as found right. Returns the login's state.
 */
function checkDevice() {
  deviceCheck ??= askDevice().finally(() => {
    deviceCheck = null
  })
  return deviceCheck
}

async function askDevice() {
  // Signed out of the window: the device login waits for setting up again.
  if (!origin || store.get('device') === 'off' || !login.due()) return login.state
  const server = origin
  const token = login.token
  const reply = await askWithDevice(server).catch(() => null)
  if (server !== origin || token !== login.token || !reply) return login.state
  login.checked(reply.status)
  if (login.state === 'on') {
    if (store.get('deviceId') !== login.id) store.set({ deviceId: login.id })
    if (reply.ok) store.forgetLogin('sync')
  } else if (login.state === 'refused' && store.get('deviceId') === login.id) {
    store.set({ deviceId: null })
  }
  broadcast()
  return login.state
}

/**
 * Signs the pages in: with the device login when there is one the hub takes, else with the kept
 * password (renewSession). Resolves to whether the pages loaded so far should start again.
 */
async function signInPages() {
  const before = login.state
  if ((await checkDevice()) === 'on') {
    if (before === 'on') return false
    await markSignedIn()
    return true
  }
  const renewed = await renewSession()
  return renewed || before === 'on'
}

/**
 * A request with the device login came back refused (401: it was revoked) or, for one service, not
 * reaching it (403). The pages it reached start again on the cookie, signed in by the kept password
 * where there is one.
 */
async function deviceFailed(said) {
  if (said === 'refused') {
    if (store.get('deviceId') === login.id) store.set({ deviceId: null })
    broadcast()
    await renewSession(true)
  }
  reloadViews()
  pollStatus()
}

/**
 * The session lasts 30 days. With the password kept, sign in again when it is nearly over, so a page
 * never meets its own sign-in form. Without one, the pages ask, as in a browser. With the device
 * login on, there is nothing to renew.
 */
async function renewSession(force = false) {
  const kept = store.login('sync')
  if (!kept || !origin || login.usable()) return false
  if (!force) {
    const cookies = await hub.cookies.get({ url: origin, name: 'xrn_session' }).catch(() => [])
    const expires = cookies[0]?.expirationDate ?? 0
    if (expires - Date.now() / 1000 > RENEW_WITHIN_S) return false
  }
  lastRenew = Date.now()
  const reply = await signInHub(origin, kept.user, kept.password).catch(() => null)
  if (reply?.status === 401) store.forgetLogin('sync')
  if (!reply?.ok) return false
  await markSignedIn()
  return true
}

/**
 * Every page loaded while signed out drew its sign-in form, or nothing: they start again. One that
 * holds something unsaved was signed in, and stays.
 */
async function reloadViews() {
  const held = await holding()
  for (const [name, entry] of views) {
    if (held.includes(name)) continue
    const url = entry.view.webContents.getURL()
    if (!url || url.startsWith('chrome-error:')) continue
    entry.failed = null
    entry.view.webContents.reload()
  }
  layout()
}

/**
 * The habits and blocks pages show their own sign-in form unless the server's localStorage holds
 * their hint, xrn.signedIn, that the cookie is worth trying; their own form sets it, and a cookie
 * that stops working clears it. After signing in here, set it as they would, from the hub's page on
 * the same server, before either of them starts and reads it.
 */
async function markSignedIn() {
  if (!origin || !win) return
  const contents = viewFor('hub').view.webContents
  try {
    if (pages.viewOf(contents.getURL(), origin) !== 'hub') {
      const page = pages.pageById(active)?.view === 'hub' ? pages.pageById(active) : pages.PAGES[0]
      await contents.loadURL(pages.pageUrl(origin, page))
    }
    await contents.executeJavaScript('localStorage.setItem("xrn.signedIn", "true")')
  } catch {
    // The hub didn't load: the pages show their own form, which works as well.
  }
}

function startStatus() {
  clearInterval(statusTimer)
  pollStatus()
  // Every minute while the window has focus, every five otherwise: the hub's own pages refresh the rest.
  statusTimer = setInterval(() => {
    if (win?.isFocused() || Date.now() - status.at >= STATUS_IDLE_MS) pollStatus()
  }, STATUS_EVERY_MS)
}

async function pollStatus() {
  if (!origin) return
  const server = origin
  // The keyring's file comes and goes with the session (xrn-secret runtime), and may be replaced;
  // one not checked yet (the server didn't answer), or refused an hour ago, is asked about again.
  const wasOn = login.usable()
  const changed = readDevice()
  if (!deviceCheck && (changed || (login.due() && login.state === 'unchecked'))) {
    signInPages().then(restart => (restart || (changed && wasOn)) && reloadViews()).catch(() => {})
  }
  let reply = null
  let signedIn = null
  try {
    const url = `${server}/xrnhub/api/services`
    const carried = login.headerFor(url, server)
    const answer = await hub.fetch(url, {
      credentials: 'include',
      headers: serverHeaders(url, { 'X-Xrn-Client': CLIENT }),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
    })
    signedIn = answer.status !== 401
    if (carried && carried === login.headerFor(url, server) && (answer.status === 401 || answer.status === 403)) {
      const said = answer.status === 401 ? login.refuse() : (login.off.add('xrnhub'), 'off')
      if (said) setImmediate(() => deviceFailed(said))
    }
    reply = answer.ok ? await answer.json() : {}
  } catch {
    reply = null
  }
  if (server !== origin) return
  status = { ...pages.readStatus(reply), signedIn, at: Date.now() }
  broadcast()
  // Signed out underneath (the cookie ran out, or was cleared): sign in again, at most hourly.
  if (signedIn === false && store.login('sync') && Date.now() - lastRenew > 3600_000) {
    if (await renewSession(true)) reloadViews()
    pollStatus()
  }
}

/**
 * Tells the hub which version of each laptop app is installed, and which older one still runs: once
 * after the start, then only when that changes. Signed out, it waits for the next turn. The AppImages'
 * MD5s are kept in the profile against each file's size and time, so an unchanged one isn't read.
 */
async function reportVersions() {
  if (!origin) return
  const server = origin
  const memory = path.join(app.getPath('userData'), 'installed.json')
  let known = {}
  try {
    const kept = JSON.parse(fs.readFileSync(memory, 'utf8'))
    if (kept && typeof kept === 'object' && !Array.isArray(kept)) known = kept
  } catch {
    // none yet: every AppImage is read once
  }
  const home = os.homedir()
  const found = await installed.laptopVersions({ home, cache: process.env.XDG_CACHE_HOME || path.join(home, '.cache'), known })
  try {
    fs.writeFileSync(memory, JSON.stringify(known), { mode: 0o600 })
  } catch {
    // read again next time
  }
  const said = JSON.stringify(found)
  if (!found.length || said === versionsSent) return
  try {
    const url = `${server}/xrnhub/api/events`
    const reply = await hub.fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: serverHeaders(url, { 'X-Xrn-Client': CLIENT, 'Content-Type': 'application/json' }),
      body: JSON.stringify(installed.eventsBody(found)),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
    })
    if (reply.ok) versionsSent = said
  } catch {
    // the server didn't answer: the next turn tries again
  }
}

function onLogin(event, contents, details, authInfo, callback) {
  // Only the server's own boxes are answered; anything else is refused, as Electron does by default.
  if (!origin || !pages.answersLogin(authInfo, details.url, origin)) return
  event.preventDefault()
  const asked = logins.challenge(details.url, pages.loginGroup(authInfo.realm), authInfo.realm, callback, details.firstAuthAttempt !== false)
  if (asked) ask(asked)
}

function ask(asked) {
  question = asked
  panel = asked ? 'sign-in' : null
  layout()
  if (asked) win?.webContents.focus()
}

function registerIpc() {
  // Only the sidebar, this app's own file, may call these, and every argument is checked.
  const handle = (channel, fn) => {
    ipcMain.handle(channel, (event, ...args) => {
      const frame = event.senderFrame
      if (!win || event.sender !== win.webContents || !frame || frame !== win.webContents.mainFrame || !frame.url.startsWith('file://')) {
        throw new Error('not allowed')
      }
      return fn(...args)
    })
  }
  // The hub's own page, in its own view, asking for this laptop's mail; no other page of the server's.
  ipcMain.handle('xrnhub:mail', (event, q, limit) => {
    const contents = views.get('hub')?.view.webContents
    const frame = event.senderFrame
    if (!contents || event.sender !== contents || !frame || frame !== contents.mainFrame || !origin || pages.viewOf(frame.url, origin) !== 'hub') {
      throw new Error('not allowed')
    }
    return mailSearch?.search(q, limit) ?? null
  })
  const text = (value, max) => (typeof value === 'string' && value.length <= max ? value : null)

  handle('xrnhub:state', () => snapshot())
  handle('xrnhub:sheet', rect => {
    const [width, height] = win.getContentSize()
    const ok = rect && ['x', 'y', 'width', 'height'].every(key => Number.isInteger(rect[key]) && rect[key] >= 0)
    if (!ok || rect.x + rect.width > width + 1 || rect.y + rect.height > height + 1) return false
    sheet = { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
    layout()
    return true
  })
  handle('xrnhub:open', id => {
    if (typeof id !== 'string' || !pages.pageById(id) || !pages.takesPage(panel)) return false
    panel = null
    show(id)
    return true
  })
  handle('xrnhub:setup', async form => {
    const address = text(form?.address, 300)
    const user = text(form?.user, 64)
    const password = text(form?.password, 1024)
    if (address === null || user === null || password === null) return { error: 'Something in the form isn\'t right' }
    const found = pages.normaliseAddress(address)
    if (found.error) return { error: found.error, field: 'address' }
    readDevice()
    if (login.token && login.state !== 'refused' && !password) return setUpWithDevice(found.origin)
    if (!user.trim() || !password) return { error: 'Type your name and password', field: user.trim() ? 'password' : 'user' }
    let reply
    try {
      reply = await signInHub(found.origin, user.trim(), password)
    } catch {
      return { error: 'Can\'t reach that address', field: 'address' }
    }
    if (reply.status === 401) return { error: 'Wrong name or password', field: 'password' }
    if (reply.status === 429) return { error: 'Too many tries' }
    if (!reply.ok) return { error: `The server answered ${reply.status}`, field: 'address' }
    if (origin && origin !== found.origin) closeViews()
    if (origin !== found.origin) login.reset()
    origin = found.origin
    store.set({ address: origin, user: user.trim(), device: null })
    const kept = store.keepLogin('sync', user.trim(), password)
    panel = null
    await markSignedIn()
    show(active)
    startStatus()
    return { ok: true, kept }
  })
  handle('xrnhub:sign-in', form => {
    if (panel !== 'sign-in') return false
    let next
    if (form === null) {
      next = logins.cancel()
    } else {
      const user = text(form?.user, 64)
      const password = text(form?.password, 1024)
      if (!user || password === null) return false
      next = logins.answer(user.trim(), password).next
    }
    ask(next)
    if (!next) activeEntry()?.view.webContents.focus()
    return true
  })
  handle('xrnhub:retry', () => {
    const entry = activeEntry()
    if (entry) reload(entry, false)
    pollStatus()
    return true
  })
  handle('xrnhub:panel', name => {
    if (panel === 'setup' || panel === 'sign-in') return false
    if (name !== 'settings' && name !== null) return false
    panel = name
    layout()
    if (!panel) activeEntry()?.view.webContents.focus()
    return true
  })
  handle('xrnhub:find', (words, back) => {
    const asked = text(words, FIND_MAX)
    return asked !== null && findText(asked, back === true)
  })
  handle('xrnhub:find-close', () => {
    if (!finding) return false
    endFind()
    broadcast()
    activeEntry()?.view.webContents.focus()
    return true
  })
  handle('xrnhub:sign-out', () => signOut(true))
}

/** Setting up with the device login: only the address is asked, and the hub checks the login. */
async function setUpWithDevice(server) {
  login.reset()
  let reply
  try {
    reply = await askWithDevice(server)
  } catch {
    return { error: 'Can\'t reach that address', field: 'address' }
  }
  if (reply.status === 429) return { error: 'Too many tries' }
  login.checked(reply.status)
  if (login.state === 'refused') {
    broadcast() // the panel asks for the name and password instead
    return { error: 'Device login refused' }
  }
  if (login.state !== 'on') return { error: `The server answered ${reply.status}`, field: 'address' }
  if (origin && origin !== server) closeViews()
  origin = server
  store.set({ address: origin, deviceId: login.id, device: null })
  if (reply.ok) store.forgetLogin('sync')
  panel = null
  await markSignedIn()
  show(active)
  startStatus()
  return { ok: true, kept: false }
}

/**
 * Forgets the kept passwords, the pages' sign-in and what they cached, and goes back to setting up.
 * `tellServer` is false when a page has told it already.
 */
async function signOut(tellServer) {
  if (!origin || panel === 'setup') return false
  if (tellServer && !(await mayLeaveAll())) return false
  clearInterval(statusTimer)
  // Before the session ends, or what the pages send as they close would be refused.
  if (tellServer) await leaveViews()
  // The kept password goes first, so a status check on its way can't sign in again with it; the
  // device login stops, and waits for setting up again, even after a restart.
  logins.reset()
  store.forgetAll()
  login.pause()
  store.set({ deviceId: null, device: login.token ? 'off' : null })
  if (tellServer) {
    // The server ends the session too, so a copy of the cookie stops working; offline, it ends here only.
    await hub.fetch(`${origin}/xrnhub/api/session`, {
      method: 'DELETE',
      credentials: 'include',
      headers: { 'X-Xrn-Client': CLIENT },
      signal: AbortSignal.timeout(SIGN_OUT_TIMEOUT_MS)
    }).catch(() => {})
  }
  closeViews()
  await hub.clearStorageData().catch(() => {})
  // The HTTP cache and compiled scripts are kept apart from the storage above.
  await hub.clearCache().catch(() => {})
  await hub.clearCodeCaches({}).catch(() => {})
  await hub.clearAuthCache().catch(() => {})
  status = { reachable: null, signedIn: null, down: [], at: 0 }
  panel = 'setup'
  layout()
  return true
}

function closeViews() {
  const gone = [...views.values()].map(({ view }) => closeView(view))
  views.clear()
  parked.clear()
  return Promise.all(gone)
}
