'use strict'
// The window's device login: an `Authorization: Bearer xrndev_…` header put on its requests to the
// server's pages, so no page signs in and the window keeps no password. The token is a login of its
// own for this window, limited to the services it names; it is made on the server with xrn-device
// and kept in the desktop's keyring, which xrn-secret copies into a RAM file at login:
// $XDG_RUNTIME_DIR/xrn-secret/hub-window.header (the window's own), else hub.header (the bar
// widgets'). Each holds one line, `Authorization: Bearer xrndev_<id>_<secret>`. Without either file
// the window signs in with the sync password as before.
//
// A wrong or revoked token counts as a wrong password on the server, and enough of them lock out
// the laptop's address. So a token is sent to the pages only once one request has found it right
// (or it was found right on an earlier start), and the first 401 to a request carrying it stops it
// for good, until the file changes or an hour has passed. A 403 says it is right but doesn't name
// that service: that service's pages go back to the cookie, and the rest keep the token.
// Nothing here touches Electron, so the tests can check every rule without a window.

const fs = require('node:fs')
const path = require('node:path')
const { PAGES } = require('./pages')

const TOKEN = /^xrndev_([0-9a-f]{8})_[A-Za-z0-9_-]{43}$/
const LINE = /^Authorization: Bearer (\S+)[ \t]*\r?\n?$/
// The window's own first: the bar widgets' reaches only the hub and the habits.
const FILES = ['hub-window.header', 'hub.header']
const MAX_BYTES = 512
const RETRY_MS = 3600_000
// The services the window has pages on, as the first part of their address on the server. The
// token goes to these only: not to Radicale (/), nor to a service the window doesn't show.
const SERVICES = new Set(PAGES.map(page => page.path.split('/')[1]))

/** Where the header files are: xrn-secret's RAM folder, or none without $XDG_RUNTIME_DIR. */
function headerFiles(folder) {
  return folder ? FILES.map(name => path.join(folder, name)) : []
}

/** { token, id } from a header file, or null if it isn't there or isn't exactly one such line. */
function readToken(file) {
  let text
  try {
    const fd = fs.openSync(file, 'r')
    try {
      const buffer = Buffer.alloc(MAX_BYTES + 1)
      const size = fs.readSync(fd, buffer, 0, buffer.length, 0)
      if (size > MAX_BYTES) return null
      text = buffer.toString('utf8', 0, size)
    } finally {
      fs.closeSync(fd)
    }
  } catch {
    return null
  }
  const token = LINE.exec(text)?.[1]
  const id = token && TOKEN.exec(token)?.[1]
  return id ? { token, id } : null
}

/** The first file of `files` that holds a device login: { token, id, file }, or null. */
function findToken(files) {
  for (const file of files) {
    const found = readToken(file)
    if (found) return { ...found, file: path.basename(file) }
  }
  return null
}

/** The service of the window's pages `url` is on, or null for anything else. */
function serviceOf(url, origin) {
  let parsed
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  if (parsed.origin !== origin) return null
  const first = parsed.pathname.split('/')[1]
  return SERVICES.has(first) ? first : null
}

class DeviceLogin {
  constructor(now = Date.now) {
    this.now = now
    this.token = null
    this.id = null
    this.file = null
    this.state = 'none' // 'none', 'unchecked', 'on' or 'refused'
    this.refusedAt = 0
    this.off = new Set() // services that answered 403: its pages go on the cookie
    this.carried = new Set() // ids of requests on their way with the token
  }

  /**
   * Takes what findToken found. A token found right before (`trustedId`, kept in the settings) is
   * used at once; a new one waits for checked(). Returns whether the token changed.
   */
  load(found, trustedId = null) {
    if ((found?.token ?? null) === this.token) return false
    this.token = found?.token ?? null
    this.id = found?.id ?? null
    this.file = found?.file ?? null
    this.state = !this.token ? 'none' : this.id === trustedId ? 'on' : 'unchecked'
    this.refusedAt = 0
    this.off.clear()
    this.carried.clear()
    return true
  }

  /** The pages are on the token now. */
  usable() {
    return this.state === 'on'
  }

  /** Worth checking: there, and not refused within the last hour. */
  due() {
    if (this.state === 'refused' && this.now() - this.refusedAt >= RETRY_MS) this.state = 'unchecked'
    return this.state === 'unchecked' || this.state === 'on'
  }

  /** The Authorization to send to `url`, or null. */
  headerFor(url, origin) {
    if (!this.usable()) return null
    const service = serviceOf(url, origin)
    return service && !this.off.has(service) ? `Bearer ${this.token}` : null
  }

  /**
   * A request's headers on their way: the token put in where it belongs, unless the page sent its
   * own login, and taken out where it doesn't (a redirect elsewhere). Returns the headers to send,
   * or null to leave them as they are.
   */
  prepare(id, url, origin, headers) {
    const key = Object.keys(headers).find(name => name.toLowerCase() === 'authorization')
    const ours = this.token ? `Bearer ${this.token}` : null
    if (key) {
      if (!ours || headers[key] !== ours) return null // the page's own sign-in
      if (serviceOf(url, origin)) {
        this.carried.add(id)
        return null
      }
      const { [key]: _gone, ...rest } = headers
      return rest
    }
    const header = this.headerFor(url, origin)
    if (!header) return null
    this.carried.add(id)
    return { ...headers, Authorization: header }
  }

  /**
   * A request came back. For one that carried the token: 401, it is wrong or revoked, and goes
   * ('refused'); 403, it doesn't reach that service, whose pages go back to the cookie ('off').
   */
  answered(id, url, origin, status) {
    if (!this.carried.delete(id)) return null
    if (status === 401) return this.refuse()
    if (status === 403) {
      const service = serviceOf(url, origin)
      if (service && !this.off.has(service)) {
        this.off.add(service)
        return 'off'
      }
    }
    return null
  }

  /** A request that never got an answer. */
  dropped(id) {
    this.carried.delete(id)
  }

  /** The hub's answer to the token alone: 'on', 'refused', or null when it said neither. */
  checked(status) {
    if (!this.token) return null
    if (status === 401) return this.refuse()
    if (status === 403) this.off.add('xrnhub') // right, but not for the hub: its pages keep the cookie
    else if (status < 200 || status >= 300) return null
    this.state = 'on'
    return 'on'
  }

  refuse() {
    if (this.state === 'refused') return null
    this.state = 'refused'
    this.refusedAt = this.now()
    this.off.clear()
    return 'refused'
  }

  /** Signed out: the token stays known, for setting up again, but goes nowhere until checked. */
  pause() {
    if (this.token) this.state = 'unchecked'
    this.reset()
  }

  /** Another server: what the old one said about the token's services doesn't hold. */
  reset() {
    this.off.clear()
    this.carried.clear()
  }
}

module.exports = { DeviceLogin, SERVICES, findToken, headerFiles, readToken, serviceOf }
