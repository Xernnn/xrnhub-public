'use strict'
// A folder of a test's own in the system's temporary one, gone when its file's tests are over.
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

function scratchDir(name) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `xrnhub-${name}-`))
  process.on('exit', () => fs.rmSync(dir, { recursive: true, force: true }))
  return dir
}

module.exports = { scratchDir }
