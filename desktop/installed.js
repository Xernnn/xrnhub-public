'use strict'
// What the laptop has of the family's laptop apps, for the hub's Apps page ("On the laptop"). The
// window reads it at its start and every few hours after, and posts each app's to the hub's
// /api/events as app xrnlaptop, kind state.version.<app>, detail {version, running}: `version` is
// what is installed, `running` any other version still open from an earlier install. Only numbers
// go: nothing about what the apps hold.
//
// An AppImage can't say its version without being run. But each one here starts through its
// launcher with --appimage-extract-and-run and TMPDIR=<cache>/<app>, so it unpacks itself into
// <cache>/<app>/appimage_extracted_<MD5 of the AppImage>/, and that copy's <app>.desktop says
// X-AppImage-Version. So the installed version is the one in the copy named after the installed
// file's MD5, there once it has been started since it was installed; a running window is a process
// whose program is in one of those copies. xrnkey is a pacman package: its folder in pacman's
// database is named after its version.

const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const APPIMAGES = ['xrncal', 'xrnmail', 'xrnsheet', 'xrnhub']
const PACKAGES = ['xrnkey']
const APP = 'xrnlaptop'
const KIND = 'state.version.'
const VERSION = /^[0-9]{1,6}(\.[0-9]{1,6}){0,3}$/
const COPY = /^appimage_extracted_([0-9a-f]{32})$/

/** "1.3.0" out of an AppImage's .desktop file, or null. */
function desktopVersion(text) {
  const found = /^X-AppImage-Version=(.+)$/m.exec(String(text ?? ''))
  const version = found?.[1].trim()
  return version && VERSION.test(version) ? version : null
}

function readText(file) {
  try {
    return fs.readFileSync(file, 'utf8')
  } catch {
    return null
  }
}

/** The version an unpacked copy of [name] says, or null. */
function copyVersion(folder, name) {
  return desktopVersion(readText(path.join(folder, `${name}.desktop`)))
}

/**
 * The MD5 of [file], as the AppImage runtime names its unpacked copy; kept in [known] (path ->
 * {key, md5}) against the file's size, time and inode, so an unchanged AppImage isn't read again.
 */
async function md5Of(file, known) {
  let st
  try {
    st = await fs.promises.stat(file)
  } catch {
    return null
  }
  if (!st.isFile()) return null
  const key = `${st.size}:${st.mtimeMs}:${st.ino}`
  if (known[file]?.key === key) return known[file].md5
  const hash = crypto.createHash('md5')
  try {
    for await (const chunk of fs.createReadStream(file)) hash.update(chunk)
  } catch {
    return null
  }
  const md5 = hash.digest('hex')
  known[file] = { key, md5 }
  return md5
}

/** The unpacked copies the laptop's processes run from: {app name: Set of copy folders}. */
function runningCopies(proc, cache) {
  const found = {}
  let entries = []
  try {
    entries = fs.readdirSync(proc)
  } catch {
    return found
  }
  for (const pid of entries) {
    if (!/^[0-9]+$/.test(pid)) continue
    let exe
    try {
      exe = fs.readlinkSync(path.join(proc, pid, 'exe'))
    } catch {
      continue // gone, or another user's
    }
    const rel = path.relative(cache, exe).split(path.sep)
    // <app>/appimage_extracted_<md5>/<program>
    if (rel.length !== 3 || !APPIMAGES.includes(rel[0]) || !COPY.test(rel[1])) continue
    ;(found[rel[0]] ??= new Set()).add(path.join(cache, rel[0], rel[1]))
  }
  return found
}

/** A pacman package's installed version ("1.3.0" of xrnkey-1.3.0-1), or null. */
function packageVersion(name, pacmanLocal) {
  let entries = []
  try {
    entries = fs.readdirSync(pacmanLocal)
  } catch {
    return null
  }
  for (const entry of entries) {
    if (!entry.startsWith(`${name}-`)) continue
    const rest = entry.slice(name.length + 1).split('-')
    if (rest.length !== 2 || !/^[0-9]+$/.test(rest[1])) continue // another package, such as xrnkey-data
    const version = rest[0].replace(/^[0-9]+:/, '') // no epoch
    if (VERSION.test(version)) return version
  }
  return null
}

/**
 * [{name, version, running}] for each app the laptop has: [home]'s ~/Applications AppImages, the
 * copies under [cache] (XDG_CACHE_HOME), the processes under [proc], pacman's database. An app with
 * nothing known isn't listed. [known] is md5Of's memory.
 */
async function laptopVersions({ home, cache, proc = '/proc', pacmanLocal = '/var/lib/pacman/local', known = {} }) {
  const running = runningCopies(proc, cache)
  const found = []
  for (const name of APPIMAGES) {
    const md5 = await md5Of(path.join(home, 'Applications', `${name}.AppImage`), known)
    const version = md5 ? copyVersion(path.join(cache, name, `appimage_extracted_${md5}`), name) : null
    const open = [...(running[name] ?? [])].map(folder => copyVersion(folder, name)).filter(v => v && v !== version)
    const others = [...new Set(open)].sort()
    if (version || others.length) found.push({ name, version, running: others })
  }
  for (const name of PACKAGES) {
    const version = packageVersion(name, pacmanLocal)
    if (version) found.push({ name, version, running: [] })
  }
  return found
}

/** The body for POST /api/events. */
function eventsBody(found, now = Date.now()) {
  return { events: found.map(({ name, version, running }) => ({ app: APP, kind: KIND + name, at: now, detail: { version, running } })) }
}

module.exports = { APPIMAGES, PACKAGES, desktopVersion, md5Of, runningCopies, packageVersion, laptopVersions, eventsBody }
