// SprintForge live-services launcher for the Vite dev server (2026-09-30, demo mode).
// Contract 2 in docs/demo-mode/CONTRACT.md. The page's Live switch uses it to start and stop the heavy
// local services (gateway, lip sync backend, retrieval agent) without a terminal:
//   GET  /__sf/live/status   which services answer, plus the state of the last start or stop
//   POST /__sf/live/start    runs an explicitly configured Windows runtime launcher, hidden
//   POST /__sf/live/stop     runs its matching stop script, hidden
// Both POSTs take ?dry=1 to return the command without running it.
// The shared contributor checkout has no Windows GPU launcher configured. Its status is unavailable,
// and both actions fail with setup directions before probing ports or creating a child process.
//
// Security: the caller's address must be loopback; the Host header must be 127.0.0.1:<port> or localhost:<port>; POSTs need the header
// "X-SprintForge: launcher"; an Origin, when present, must be this same host; no CORS headers are ever
// sent; only one start or stop runs at a time. The plugin applies to `vite serve` only, so `vite build`
// is unaffected. Its middleware runs before Vite's own (cors, host check, proxy) and never calls next()
// for /__sf/live/ paths, so those never see these requests.
//
// The script runs as a hidden child (windowsHide, stdio to runtime/launcher-<action>.log), never in a
// visible console window. Compatible services started by the configured script outlive this child.

import { execFile, spawn } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const PREFIX = '/__sf/live/'
const HEADER_NAME = 'x-sprintforge'
const HEADER_VALUE = 'launcher'
const PROBE_TIMEOUT_MS = 1500
const ACTION_TIMEOUT_MS = 10 * 60 * 1000   // a start waits at most ~3 min, a stop's finalize at most 3 min
const WARMING_GRACE_MS = 3 * 60 * 1000     // a recorded session younger than this may still be loading
const LOG_TAIL_LINES = 40
const LOG_TAIL_BYTES = 16 * 1024
const PORTS = { gateway: 38100, backend: 38110, retrieval: 38120, ollama: 11434 }

// Per-folder settings (config/instance.json, 2026-10-01). The keys and defaults are listed in
// controller/instance_config.py; this plugin only uses the stop shortcut's name, for a message.
const INSTANCE_DEFAULTS = { instance_label: 'SprintForge', stop_shortcut: 'Stop SprintForge' }
const SETUP_MESSAGE = 'Windows live runtime launch is not configured in this contributor checkout. ' +
  'Use Demo for frontend work. Run python tools/team.py doctor from the repository root and read ' +
  'docs/team/WORKFLOW.md for the verified Ubuntu USB workflow. No local services were started or stopped.'

function readInstance(root) {
  const out = { ...INSTANCE_DEFAULTS }
  try {
    const data = JSON.parse(fs.readFileSync(path.join(root, 'config', 'instance.json'), 'utf8').replace(/^\uFEFF/, ''))
    for (const key of Object.keys(INSTANCE_DEFAULTS)) {
      if (data && typeof data[key] === 'string' && data[key].trim()) out[key] = data[key].trim()
    }
  } catch (err) {
    if (!err || err.code !== 'ENOENT') console.warn(`[sprintforge-launcher] config/instance.json was not read (${err && err.message}); using the default names.`)
  }
  return out
}

function ownsPageMessage(stopShortcut) {
  return 'These live services were started together with this page by the full launcher, ' +
    `so stopping them here would also close this page. Use the "${stopShortcut}" shortcut instead.`
}

// Another copy of the prototype (the development folder or the Sprint 1 copy) runs the same services on
// the same ports, so a port that answers is not proof that the service is this folder's (2026-09-30 fix).
const FOREIGN_MESSAGE = 'Live services from another copy of SprintForge are ' +
  'answering on ports 38100, 38110 or 38120. This page does not use or stop them. Stop them where they were ' +
  'started, then switch Live on again.'

function defaultRoot() {
  try { return path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..') }
  catch { return path.resolve(process.cwd(), '..', '..') }
}

function powershellExe() {
  const systemRoot = process.env.SystemRoot || process.env.windir || 'C:\\Windows'
  const full = path.join(systemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
  return fs.existsSync(full) ? full : 'powershell.exe'
}

function quoteArg(arg) {
  return /[\s"]/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg
}

function buildCommand(file, args, cwd) {
  return { file, args, cwd, command_line: [file, ...args].map(quoteArg).join(' ') }
}

// State lives on globalThis so a Vite config restart (which re-imports this module) keeps tracking a
// child that is still running.
function stateFor(root) {
  const all = globalThis.__sfLauncherStates || (globalThis.__sfLauncherStates = new Map())
  if (!all.has(root)) {
    all.set(root, {
      running: null,       // { action, child, startedAt, timedOut, finished }
      lock: null,          // 'start' | 'stop' while a request decides whether to spawn
      last_action: null,
      last_exit: null,
      last_error: null,
      last_log: null,
    })
  }
  return all.get(root)
}

// ---- health probes (Node http, short timeouts) ----

function probe(port, urlPath, { readBody = false } = {}) {
  return new Promise((resolve) => {
    let done = false
    let timer = null
    const finish = (value) => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve(value)
    }
    let req
    try {
      req = http.get({ host: '127.0.0.1', port, path: urlPath, agent: false, timeout: PROBE_TIMEOUT_MS, headers: { Connection: 'close' } }, (res) => {
        if (!readBody) {
          res.resume()
          finish({ answered: true, status: res.statusCode })
          return
        }
        const chunks = []
        let size = 0
        res.on('data', (chunk) => { size += chunk.length; if (size <= 65536) chunks.push(chunk) })
        res.on('end', () => finish({ answered: true, status: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }))
        res.on('error', () => finish({ answered: true, status: res.statusCode, body: '' }))
      })
    } catch {
      finish({ answered: false })
      return
    }
    timer = setTimeout(() => { req.destroy(); finish({ answered: false }) }, PROBE_TIMEOUT_MS)
    req.on('timeout', () => { req.destroy(); finish({ answered: false }) })
    req.on('error', () => finish({ answered: false }))
  })
}

function gatewayOk(result) {
  if (!result.answered || result.status < 200 || result.status >= 300) return false
  try { return JSON.parse(result.body || '').ok === true } catch { return false }
}

async function probeAll() {
  const [gateway, backend, retrieval, ollama] = await Promise.all([
    probe(PORTS.gateway, '/health', { readBody: true }),
    probe(PORTS.backend, '/health'),
    probe(PORTS.retrieval, '/health'),
    probe(PORTS.ollama, '/api/version'),
  ])
  return { gateway: gatewayOk(gateway), backend: backend.answered, retrieval: retrieval.answered, ollama: ollama.answered }
}

// ---- the live session manifest (runtime/active-session.json, written by a compatible launcher) ----

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try { process.kill(pid, 0); return true } catch (err) { return !!err && err.code === 'EPERM' }
}

function readSession(root) {
  const file = path.join(root, 'runtime', 'active-session.json')
  let text
  let writtenAt = 0
  try {
    text = fs.readFileSync(file, 'utf8')
    writtenAt = fs.statSync(file).mtimeMs
  } catch {
    return { exists: false, live: [], writtenAt: 0 }
  }
  try {
    const record = JSON.parse(text.replace(/^\uFEFF/, ''))
    const list = Array.isArray(record.processes) ? record.processes : (record.processes ? [record.processes] : [])
    const live = list
      .map((entry) => ({ name: String((entry && entry.name) || ''), pid: Number(entry && entry.pid) }))
      .filter((entry) => pidAlive(entry.pid))
    // 'started' is written by the compatible launcher after it launched the processes ("o" format, 7
    // fractional digits, which Date.parse may not take); the file time is the fallback
    const parsed = Date.parse(String(record.started || '').replace(/(\.\d{3})\d+/, '$1'))
    const startedAt = Number.isFinite(parsed) ? parsed : writtenAt
    return { exists: true, live, writtenAt, startedAt }
  } catch {
    return { exists: true, live: [], writtenAt, startedAt: writtenAt, unreadable: true }
  }
}

// ---- ownership of a recorded PID ----
// Windows reuses PIDs, so a recorded PID that is alive may now belong to any other process. A recorded
// entry still counts as this project's live service only when its process was created no later than
// the record (plus a little slack), and its command line names the project root and the program
// recorded for it. A compatible launcher pair must apply the same ownership rule.
const OWNED_SLACK_MS = 5000
const OWNERSHIP_CACHE_MS = 10000
const OWNERSHIP_TIMEOUT_MS = 6000
const PROGRAM_FOR = {
  gateway: 'gateway.py',
  backend: 'app.py',
  'retrieval-agent': 'retrieval_agent.py',
  frontend: 'vite.js',
  'asset-setup': 'asset_wizard.py',
  'coordinator-only-readiness': 'fallback_ui.py',
}
const ownershipCache = new Map()

const normPath = (text) => String(text || '').replace(/\//g, '\\').toLowerCase()

// One hidden PowerShell call for all the PIDs: { pid: { cmd, created } }, or null when it fails.
function queryProcesses(pids) {
  const ids = pids.filter((pid) => Number.isInteger(pid) && pid > 0)
  if (!ids.length) return Promise.resolve({})
  const script = [
    '[Console]::OutputEncoding = [Text.Encoding]::UTF8',
    `$rows = @(Get-CimInstance Win32_Process -Filter '${ids.map((pid) => `ProcessId = ${pid}`).join(' OR ')}' -ErrorAction SilentlyContinue | ForEach-Object {`,
    '  $created = $null; if ($_.CreationDate) { $created = $_.CreationDate.ToUniversalTime().ToString(\'o\') }',
    '  [pscustomobject]@{ pid = [int]$_.ProcessId; cmd = [string]$_.CommandLine; created = $created } })',
    'ConvertTo-Json -InputObject $rows -Compress',
  ].join('\n')
  // -EncodedCommand (UTF-16LE base64) keeps the script clear of command-line quoting
  const encoded = Buffer.from(script, 'utf16le').toString('base64')
  return new Promise((resolve) => {
    try {
      execFile(powershellExe(), ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
        { windowsHide: true, timeout: OWNERSHIP_TIMEOUT_MS, maxBuffer: 1024 * 1024 }, (err, stdout) => {
          if (err) { resolve(null); return }
          try {
            const text = String(stdout || '').trim()
            const parsed = text ? JSON.parse(text) : []
            const rows = Array.isArray(parsed) ? parsed : [parsed]
            const out = {}
            for (const row of rows) if (row && Number.isInteger(row.pid)) out[row.pid] = { cmd: String(row.cmd || ''), created: row.created ? Date.parse(row.created) : NaN }
            resolve(out)
          } catch {
            resolve(null)
          }
        })
    } catch {
      resolve(null)
    }
  })
}

function ownsEntry(root, entry, info, startedAt) {
  if (entry.pid === process.pid) return true   // this page server, started by the full launcher
  if (!info) return false                      // gone since the alive check
  const cmd = normPath(info.cmd)
  if (!cmd.includes(normPath(root))) return false
  const program = PROGRAM_FOR[entry.name]
  if (program && !cmd.includes(program)) return false
  if (Number.isFinite(info.created) && Number.isFinite(startedAt) && info.created > startedAt + OWNED_SLACK_MS) return false
  return true
}

// The recorded session with only the entries that are still this project's. When ownership cannot be
// checked (PowerShell failed), it falls back to "alive" and says so; the stop script checks again.
async function readOwnedSession(root) {
  const session = readSession(root)
  if (!session.live.length) return session
  const key = `${session.writtenAt}|${session.live.map((e) => `${e.name}:${e.pid}`).join(',')}`
  const cached = ownershipCache.get(root)
  let owned = cached && cached.key === key && Date.now() - cached.at < OWNERSHIP_CACHE_MS ? cached.owned : undefined
  if (owned === undefined) {
    const info = await queryProcesses(session.live.map((e) => e.pid))
    owned = info === null ? null : session.live.filter((e) => ownsEntry(root, e, info[e.pid], session.startedAt)).map((e) => e.pid)
    ownershipCache.set(root, { key, at: Date.now(), owned })
  }
  if (owned === null) return { ...session, unverified: true }
  return { ...session, live: session.live.filter((e) => owned.includes(e.pid)), stale: session.live.filter((e) => !owned.includes(e.pid)) }
}

// Services that answer on their port but are not in this project's owned session record: another copy
// of the prototype started them. When ownership could not be checked, the answers are trusted.
function foreignServices(health, session) {
  const none = { gateway: false, backend: false, retrieval: false, any: false }
  if (session.unverified) return none
  const names = new Set(session.live.map((entry) => entry.name))
  const out = {
    gateway: !!health.gateway && !names.has('gateway'),
    backend: !!health.backend && !names.has('backend'),
    retrieval: !!health.retrieval && !names.has('retrieval-agent'),
  }
  out.any = out.gateway || out.backend || out.retrieval
  return out
}

// ---- logs ----

function readTail(file) {
  if (!file) return []
  let fd
  try {
    fd = fs.openSync(file, 'r')
    const size = fs.fstatSync(fd).size
    const length = Math.min(size, LOG_TAIL_BYTES)
    const buffer = Buffer.alloc(length)
    fs.readSync(fd, buffer, 0, length, size - length)
    let lines = buffer.toString('utf8').split(/\r?\n/)
    if (size > length) lines = lines.slice(1)   // the first line may be cut
    return lines
      .map((line) => line.replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, '').trimEnd())
      .filter((line) => line.length > 0)
      .slice(-LOG_TAIL_LINES)
  } catch {
    return []
  } finally {
    if (fd !== undefined) { try { fs.closeSync(fd) } catch { /* ignore */ } }
  }
}

// PowerShell -File writes an uncaught error as the message, wrapped at the console width (120), then
// "At C:\...\Script.ps1:<line> char:<col>". Take the line just above the first "At" line, plus the
// lines above it that are full width (wrapped parts of the same message), never the log header or a
// WARNING line.
const WRAPPED_LINE_MIN = 90
function errorFromLog(lines) {
  const at = lines.findIndex((line) => /^At (line:\d+ char:\d+|[A-Za-z]:\\)/.test(line))
  if (at <= 0) return null
  const message = []
  for (let i = at - 1; i >= 0 && message.length < 6; i--) {
    const line = lines[i]
    if (/^\[\d{4}-\d\d-\d\dT/.test(line) || /^WARNING:/.test(line)) break
    if (message.length > 0 && line.length < WRAPPED_LINE_MIN) break
    message.unshift(line.trim())
  }
  const text = message.join(' ').replace(/\s+/g, ' ').trim()
  return text || null
}

// ---- actions ----

function answer(status, body) { return { status, body } }

function busyAnswer(state, action) {
  const current = state.running ? state.running.action : state.lock
  if (!current) return null
  if (current === action) {
    return answer(200, action === 'start'
      ? { ok: true, started: false, already_running: true, in_progress: true }
      : { ok: true, started: false, already_stopping: true, in_progress: true })
  }
  return answer(409, {
    ok: false,
    busy: true,
    error: current === 'start'
      ? 'Live services are still starting. Wait for that to finish, then stop them.'
      : 'Live services are stopping. Start them again when that finishes.',
  })
}

// An accepted request that runs nothing still becomes the latest action, so an older failure is not
// reported as if it belonged to this request.
function settleWithoutRun(state, action, body) {
  state.last_action = action
  state.last_exit = null
  state.last_error = null
  state.last_log = null
  return answer(200, body)
}

function runAction(ctx, action) {
  const state = ctx.state
  const command = ctx.commands[action]
  const logFile = ctx.logs[action]
  const label = path.basename(ctx.scripts[action])
  const logName = `runtime/${path.basename(logFile)}`
  let child
  try {
    fs.mkdirSync(path.dirname(logFile), { recursive: true })
    const fd = fs.openSync(logFile, 'w')
    try {
      fs.writeSync(fd, `[${new Date().toISOString()}] ${action}: ${command.command_line}\r\n`)
      child = spawn(command.file, command.args, { cwd: command.cwd, windowsHide: true, stdio: ['ignore', fd, fd], env: process.env })
    } finally {
      fs.closeSync(fd)   // the child holds its own copy of the handle
    }
  } catch (err) {
    state.last_action = action
    state.last_exit = null
    state.last_error = `Could not run ${label}: ${err && err.message ? err.message : String(err)}`
    state.last_log = logFile
    return answer(500, { ok: false, error: state.last_error })
  }

  const run = { action, child, startedAt: Date.now(), timedOut: false, finished: false }
  state.running = run
  state.last_action = action
  state.last_exit = null
  state.last_error = null
  state.last_log = logFile

  const timer = setTimeout(() => {
    run.timedOut = true
    try { child.kill() } catch { /* already gone */ }
  }, ACTION_TIMEOUT_MS)
  if (typeof timer.unref === 'function') timer.unref()

  const finish = (code, spawnError) => {
    if (run.finished) return
    run.finished = true
    clearTimeout(timer)
    if (state.running === run) state.running = null
    if (state.last_log !== logFile) return   // a newer action has taken over the record
    state.last_exit = code
    if (spawnError) {
      state.last_error = `Could not run ${label}: ${spawnError.message || String(spawnError)}`
    } else if (run.timedOut) {
      state.last_error = `${label} did not finish within ${Math.round(ACTION_TIMEOUT_MS / 60000)} minutes and was ended. See ${logName}.`
    } else if (code !== 0) {
      state.last_error = errorFromLog(readTail(logFile)) || `${label} exited with code ${code}. See ${logName}.`
    } else {
      state.last_error = null
    }
  }
  child.on('error', (err) => finish(null, err))
  child.on('exit', (code) => finish(code === null || code === undefined ? -1 : code, null))

  return answer(200, { ok: true, started: true })
}

function dryAnswer(ctx, action) {
  const command = ctx.commands[action]
  return answer(200, {
    ok: true,
    dry: true,
    action,
    command: { file: command.file, args: command.args, cwd: command.cwd },
    command_line: command.command_line,
    log: `runtime/${path.basename(ctx.logs[action])}`,
  })
}

function runtimeUnavailable(ctx) {
  // Never interpret a root-level legacy script as a compatible headless runtime launcher.
  // Compatible start/stop scripts must be supplied together in Vite's plugin options.
  return process.platform !== 'win32' || !ctx.scriptsExplicit ||
    !Object.values(ctx.scripts).every((file) => {
      try { return fs.statSync(file).isFile() } catch { return false }
    })
}

async function doStart(ctx, dry) {
  if (runtimeUnavailable(ctx)) return answer(503, { ok: false, available: false, error: SETUP_MESSAGE })
  if (dry) return dryAnswer(ctx, 'start')
  const state = ctx.state
  const busy = busyAnswer(state, 'start')
  if (busy) return busy
  state.lock = 'start'
  try {
    // only entries that are still this project's count: a stale record whose PID Windows gave to an
    // unrelated process must not block the start (a compatible launcher also applies this check)
    const [health, session] = await Promise.all([probeAll(), readOwnedSession(ctx.root)])
    if (foreignServices(health, session).any) {
      return answer(409, { ok: false, foreign: true, error: FOREIGN_MESSAGE })
    }
    if (health.gateway && health.backend) {
      return settleWithoutRun(state, 'start', { ok: true, started: false, already_running: true })
    }
    if (session.live.length > 0) {
      if (Date.now() - session.writtenAt < WARMING_GRACE_MS) {
        return settleWithoutRun(state, 'start', {
          ok: true, started: false, already_running: true,
          note: 'A live session started moments ago and its services are still loading.',
        })
      }
      return answer(409, {
        ok: false,
        error: 'A live session is already recorded as running, but its services are not all answering. Stop live services, then start them again.',
      })
    }
    return runAction(ctx, 'start')
  } finally {
    state.lock = null
  }
}

async function doStop(ctx, dry) {
  if (runtimeUnavailable(ctx)) return answer(503, { ok: false, available: false, error: SETUP_MESSAGE })
  if (dry) return dryAnswer(ctx, 'stop')
  const state = ctx.state
  const busy = busyAnswer(state, 'stop')
  if (busy) return busy
  state.lock = 'stop'
  try {
    // owned entries only: a stale record whose PIDs now belong to other processes is nothing to stop
    // (a compatible launcher checks again before it stops or finalizes anything)
    const session = await readOwnedSession(ctx.root)
    if (session.live.length === 0) {
      const health = await probeAll()
      if (health.gateway || health.backend || health.retrieval) {
        return answer(409, {
          ok: false,
          error: 'No live session is recorded, so there is nothing this page can stop. The services that answer were started some other way; stop them where they were started.',
        })
      }
      return settleWithoutRun(state, 'stop', { ok: true, started: false, already_stopped: true })
    }
    if (session.live.some((entry) => entry.pid === process.pid)) {
      return answer(409, { ok: false, error: ctx.messages.ownsPage })
    }
    return runAction(ctx, 'stop')
  } finally {
    state.lock = null
  }
}

async function statusBody(ctx) {
  if (runtimeUnavailable(ctx)) {
    return { available: false, error: SETUP_MESSAGE, setup_required: true }
  }
  const state = ctx.state
  const [health, session] = await Promise.all([probeAll(), readOwnedSession(ctx.root)])
  const current = state.running ? state.running.action : state.lock
  // another copy's services are reported as off here, so the page never switches over to them
  const foreign = foreignServices(health, session)
  return {
    available: true,
    gateway: health.gateway && !foreign.gateway,
    backend: health.backend && !foreign.backend,
    retrieval: health.retrieval && !foreign.retrieval,
    ollama: health.ollama,
    starting: current === 'start',
    stopping: current === 'stop',
    last_action: state.last_action,
    last_exit: state.last_exit,
    last_error: state.last_error,
    log_tail: readTail(state.last_log),
    // extras beyond Contract 2, for the panel
    session_active: session.live.length > 0,
    stop_blocked: session.live.some((entry) => entry.pid === process.pid) ? ctx.messages.ownsPage : null,
    foreign_services: foreign.any ? FOREIGN_MESSAGE : null,
  }
}

// ---- HTTP ----

function send(res, status, body, { headers = {}, head = false } = {}) {
  const text = JSON.stringify(body)
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('X-Content-Type-Options', 'nosniff')
  for (const [name, value] of Object.entries(headers)) res.setHeader(name, value)
  res.end(head ? undefined : text)
}

function forbidden(res, reason) {
  send(res, 403, { ok: false, error: `Forbidden: ${reason}` })
}

async function handle(ctx, req, res) {
  const url = new URL(req.url, 'http://127.0.0.1')
  const route = url.pathname.slice(PREFIX.length)
  if (req.method !== 'GET' && req.method !== 'HEAD') req.resume()   // discard any request body

  // The caller must be this computer. A non-browser client can send any Host header, so the Host check
  // below is not enough when Vite listens on every interface (plain `npm run dev` binds 0.0.0.0).
  const remote = String((req.socket && req.socket.remoteAddress) || '').toLowerCase()
  if (!(remote === '::1' || /^(::ffff:)?127\./.test(remote))) {
    return forbidden(res, 'this endpoint only answers to this computer.')
  }

  const port = req.socket ? req.socket.localPort : 0
  const host = String(req.headers.host || '').trim().toLowerCase()
  if (!port || (host !== `127.0.0.1:${port}` && host !== `localhost:${port}`)) {
    return forbidden(res, 'this endpoint only answers to 127.0.0.1 or localhost on this port.')
  }
  if (req.headers.origin !== undefined) {
    const scheme = req.socket.encrypted ? 'https' : 'http'
    if (String(req.headers.origin).trim().toLowerCase() !== `${scheme}://${host}`) {
      return forbidden(res, 'cross-origin requests are not allowed.')
    }
  }
  if (String(req.headers['sec-fetch-site'] || '').toLowerCase() === 'cross-site') {
    return forbidden(res, 'cross-site requests are not allowed.')
  }

  if (route === 'status') {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      return send(res, 405, { ok: false, error: 'Use GET.' }, { headers: { Allow: 'GET, HEAD' } })
    }
    return send(res, 200, await statusBody(ctx), { head: req.method === 'HEAD' })
  }
  if (route === 'start' || route === 'stop') {
    if (req.method !== 'POST') {
      return send(res, 405, { ok: false, error: 'Use POST.' }, { headers: { Allow: 'POST' } })
    }
    if (String(req.headers[HEADER_NAME] || '').trim() !== HEADER_VALUE) {
      return forbidden(res, 'the X-SprintForge header is missing or wrong.')
    }
    const dry = ['1', 'true', 'yes'].includes(String(url.searchParams.get('dry') || '').toLowerCase())
    const result = route === 'start' ? await doStart(ctx, dry) : await doStop(ctx, dry)
    return send(res, result.status, result.body)
  }
  return send(res, 404, { ok: false, error: 'Not found.' })
}

/**
 * @param {object} [options]
 * @param {string} [options.root]     project root (the folder holding controller/ and runtime/)
 * @param {{start: string, stop: string}} [options.scripts] explicit compatible Windows runtime script pair.
 * No pair is configured by default. The Windows start script must support -NoFrontend -NoBrowser.
 */
export default function sfLauncher(options = {}) {
  const root = path.resolve(options.root || defaultRoot())
  const scripts = {
    start: path.resolve(root, (options.scripts && options.scripts.start) || path.join('controller', 'Start-SprintForge.ps1')),
    stop: path.resolve(root, (options.scripts && options.scripts.stop) || path.join('controller', 'Stop-SprintForge.ps1')),
  }
  const ps = powershellExe()
  const base = ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File']
  const instance = readInstance(root)
  const ctx = {
    root,
    scripts,
    scriptsExplicit: Boolean(options.scripts && options.scripts.start && options.scripts.stop),
    state: stateFor(root),
    messages: { ownsPage: ownsPageMessage(instance.stop_shortcut) },
    commands: {
      start: buildCommand(ps, [...base, scripts.start, '-NoFrontend', '-NoBrowser'], root),
      stop: buildCommand(ps, [...base, scripts.stop], root),
    },
    logs: {
      start: path.join(root, 'runtime', 'launcher-start.log'),
      stop: path.join(root, 'runtime', 'launcher-stop.log'),
    },
  }
  const middleware = (req, res, next) => {
    const pathname = String(req.url || '').split('?')[0]
    if (!pathname.startsWith(PREFIX)) return next()
    handle(ctx, req, res).catch((err) => {
      try {
        if (!res.headersSent) send(res, 500, { ok: false, error: `Launcher error: ${err && err.message ? err.message : String(err)}` })
        else res.end()
      } catch { /* the connection is gone */ }
    })
  }
  return {
    name: 'sprintforge-launcher',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use(middleware)
    },
    // exposed for tests
    api: { middleware, ctx, readOwnedSession: () => readOwnedSession(root) },
  }
}
