'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const installed = require('../installed')

/** A made-up laptop: AppImages, their unpacked copies, processes and pacman's database. */
function laptop(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xrnhub-installed-'))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const home = path.join(root, 'home')
  const cache = path.join(home, '.cache')
  const proc = path.join(root, 'proc')
  const pacmanLocal = path.join(root, 'pacman')
  for (const dir of [path.join(home, 'Applications'), cache, proc, pacmanLocal]) fs.mkdirSync(dir, { recursive: true })
  let pid = 100
  const appImage = (name, bytes) => {
    fs.writeFileSync(path.join(home, 'Applications', `${name}.AppImage`), bytes)
    return crypto.createHash('md5').update(bytes).digest('hex')
  }
  const copy = (name, md5, version) => {
    const folder = path.join(cache, name, `appimage_extracted_${md5}`)
    fs.mkdirSync(folder, { recursive: true })
    fs.writeFileSync(path.join(folder, `${name}.desktop`), `[Desktop Entry]\nName=${name}\nX-AppImage-Version=${version}\n`)
    return folder
  }
  const run = (program) => {
    pid += 1
    fs.mkdirSync(path.join(proc, String(pid)))
    fs.symlinkSync(program, path.join(proc, String(pid), 'exe'))
  }
  return { home, cache, proc, pacmanLocal, appImage, copy, run }
}

test('an AppImage\'s version is in the unpacked copy named after its MD5', async (t) => {
  const l = laptop(t)
  const md5 = l.appImage('xrncal', 'new build')
  l.copy('xrncal', md5, '1.3.0')
  l.copy('xrncal', 'a'.repeat(32), '1.2.4') // an earlier install's copy, closed
  const found = await installed.laptopVersions(l)
  assert.deepEqual(found, [{ name: 'xrncal', version: '1.3.0', running: [] }])
})

test('a window still open from an earlier install says its version too', async (t) => {
  const l = laptop(t)
  const md5 = l.appImage('xrnmail', 'reinstalled')
  const now = l.copy('xrnmail', md5, '1.3.0')
  const before = l.copy('xrnmail', 'b'.repeat(32), '1.2.3')
  l.run(path.join(before, 'xrnmail'))
  l.run(path.join(before, 'chrome_crashpad_handler'))
  l.run(path.join(now, 'xrnmail'))
  l.run('/usr/bin/bash')
  const found = await installed.laptopVersions(l)
  assert.deepEqual(found, [{ name: 'xrnmail', version: '1.3.0', running: ['1.2.3'] }])
})

test('installed but not started since: only what runs is known, and nothing at all is left out', async (t) => {
  const l = laptop(t)
  l.appImage('xrnsheet', 'never started')
  l.appImage('xrnhub', 'never started either')
  l.run(path.join(l.copy('xrnhub', 'c'.repeat(32), '1.1.2'), 'xrnhub'))
  const found = await installed.laptopVersions(l)
  assert.deepEqual(found, [{ name: 'xrnhub', version: null, running: ['1.1.2'] }])
})

test('the keyboard\'s version is its folder in pacman\'s database', async (t) => {
  const l = laptop(t)
  for (const entry of ['xrnkey-data-2-1', 'xrnkey-1:1.3.0-2', 'zsh-5.9-5']) fs.mkdirSync(path.join(l.pacmanLocal, entry))
  assert.deepEqual(await installed.laptopVersions(l), [{ name: 'xrnkey', version: '1.3.0', running: [] }])
  assert.equal(installed.packageVersion('xrnkey', path.join(l.pacmanLocal, 'none')), null)
})

test('an AppImage that hasn\'t changed isn\'t read again', async (t) => {
  const l = laptop(t)
  const file = path.join(l.home, 'Applications', 'xrncal.AppImage')
  const md5 = l.appImage('xrncal', 'first')
  const known = {}
  assert.equal(await installed.md5Of(file, known), md5)
  known[file].md5 = 'f'.repeat(32) // what a second read would have to overwrite
  assert.equal(await installed.md5Of(file, known), 'f'.repeat(32))
  const next = l.appImage('xrncal', 'second build, longer')
  assert.equal(await installed.md5Of(file, known), next)
  assert.equal(await installed.md5Of(path.join(l.home, 'Applications', 'none.AppImage'), known), null)
})

test('only a version-shaped X-AppImage-Version counts', () => {
  assert.equal(installed.desktopVersion('X-AppImage-Version=1.2.0\n'), '1.2.0')
  assert.equal(installed.desktopVersion('Name=x\nX-AppImage-Version=1.2.0-beta\n'), null)
  assert.equal(installed.desktopVersion('Name=x\n'), null)
  assert.equal(installed.desktopVersion(null), null)
})

test('each app is one state event of the laptop\'s', () => {
  const body = installed.eventsBody([{ name: 'xrncal', version: '1.3.0', running: ['1.2.4'] }], 1_800_000_000_000)
  assert.deepEqual(body, { events: [{ app: 'xrnlaptop', kind: 'state.version.xrncal', at: 1_800_000_000_000, detail: { version: '1.3.0', running: ['1.2.4'] } }] })
})

test('the packed window carries every file of its own that main.js loads', () => {
  const here = path.join(__dirname, '..')
  const packed = JSON.parse(fs.readFileSync(path.join(here, 'package.json'), 'utf8')).build.files
  const loads = [...fs.readFileSync(path.join(here, 'main.js'), 'utf8').matchAll(/require\('\.\/([a-z]+)'\)/g)].map((m) => `${m[1]}.js`)
  assert.ok(loads.includes('installed.js'))
  for (const file of loads) assert.ok(packed.includes(file), `${file} is left out of the AppImage`)
})
