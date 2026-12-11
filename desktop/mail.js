'use strict'
// This laptop's mail on the hub's Search page: asked of the helper `xrn-search`, which reads xrnmail's
// own file. One JSON line in per question, one out per answer (docs/search.md, "The helper"). It runs
// while someone is searching and ends soon after. No helper installed: no mail, and nothing runs.

const childProcess = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')

const ARGUMENTS = ['--serve', '--only', 'mail']
const ANSWER_MS = 3000
const IDLE_MS = 60_000
const MAX_QUERY = 200
const MOST = 50

/** Where the helper is installed for this user, or null when it isn't. */
function helperFile(home) {
  const file = path.join(home, '.local', 'bin', 'xrn-search')
  try {
    fs.accessSync(file, fs.constants.X_OK)
    return fs.statSync(file).isFile() ? file : null
  } catch {
    return null
  }
}

/** The Mail group of an answer: {source, count, results}, or null for anything that isn't one. */
function mailGroup(answer) {
  const group = Array.isArray(answer?.groups) ? answer.groups.find(g => g?.source === 'mail') : null
  if (!group || !Array.isArray(group.results) || !Number.isInteger(group.count)) return null
  const results = group.results.filter(r => r && typeof r === 'object' && r.source === 'mail' && typeof r.id === 'string' && typeof r.title === 'string')
  return results.length ? { source: 'mail', count: Math.max(group.count, results.length), results: results.slice(0, MOST) } : null
}

class MailSearch {
  constructor(file, { spawn = childProcess.spawn, answerMs = ANSWER_MS, idleMs = IDLE_MS } = {}) {
    this.file = file
    this.spawn = spawn
    this.answerMs = answerMs
    this.idleMs = idleMs
    this.child = null
    this.last = 0
    this.waiting = new Map() // question id -> what takes its answer
    this.idle = null
  }

  /** The Mail group for [q], or null: nothing found, no answer in time, or no helper. */
  search(q, limit) {
    if (!this.file || typeof q !== 'string' || !q.trim() || q.length > MAX_QUERY) return Promise.resolve(null)
    const most = Number.isInteger(limit) && limit > 0 && limit <= MOST ? limit : 5
    return new Promise(resolve => {
      const child = this.child ?? this.start()
      const id = ++this.last
      const timer = setTimeout(() => this.settle(id, null), this.answerMs)
      this.waiting.set(id, group => {
        clearTimeout(timer)
        resolve(group)
      })
      child.stdin.write(`${JSON.stringify({ id, q, limit: most })}\n`)
      clearTimeout(this.idle)
      this.idle = setTimeout(() => this.stop(), this.idleMs)
      this.idle.unref?.()
    })
  }

  start() {
    // A fixed argument list: what's typed goes in on its input only, where `ps` doesn't show it.
    const child = this.spawn(this.file, ARGUMENTS, { stdio: ['pipe', 'pipe', 'ignore'] })
    this.child = child
    const gone = () => {
      if (this.child !== child) return
      this.child = null
      for (const id of [...this.waiting.keys()]) this.settle(id, null)
    }
    child.on('error', gone)
    child.on('exit', gone)
    child.stdin.on('error', () => {}) // it ended first: `gone` answers
    readline.createInterface({ input: child.stdout }).on('line', line => {
      let answer = null
      try {
        answer = JSON.parse(line)
      } catch {
        return
      }
      this.settle(answer?.id, mailGroup(answer))
    })
    return child
  }

  settle(id, group) {
    const take = this.waiting.get(id)
    this.waiting.delete(id)
    take?.(group)
  }

  stop() {
    clearTimeout(this.idle)
    const { child } = this
    if (!child) return
    this.child = null
    for (const id of [...this.waiting.keys()]) this.settle(id, null)
    child.stdin.end()
    child.kill()
  }
}

module.exports = { ARGUMENTS, MailSearch, helperFile, mailGroup }
