// Client for the SprintForge live-services launcher (2026-09-30, demo mode).
// The endpoints are served by the Vite dev middleware in vite-plugin-sf-launcher.js (Contract 2 in
// docs/demo-mode/CONTRACT.md). Nothing here throws: every call resolves to JSON.
//   launcher.status()          -> the status JSON, or { available: false } on 404, a non-JSON answer,
//                                 a timeout or a network failure (the page was not served by our Vite)
//   launcher.start({ dry })    -> { ok: true, started: true } | { ok: true, started: false, already_running: true }
//                                 | { ok: false, error } ; with dry: { ok: true, dry: true, command_line, ... }
//   launcher.stop({ dry })     -> { ok: true, started: true } | { ok: true, started: false, already_stopped: true }
//                                 | { ok: false, error } ; with dry: the same dry shape
//                                 | { ok: false, managed: true, stop_blocked, error } from the box edge
//
// On the Ubuntu box (2026-10-13, box contract section 9) controller/edge.py answers these paths instead: status
// is always available, start says already_running, and stop is refused with 409 { stop_blocked }, because
// systemd runs the services there. Box builds (VITE_SF_BOX=1) send X-SprintForge: 1 like every other POST;
// the Vite plugin on the laptop wants the value launcher. Since 2026-10-15 the edge's status also carries
// "feedback": true|false (contract 10f), read by FeedbackButton.vue; the laptop's Vite never sends it.

const BASE = '/__sf/live'
const HEADERS = { 'X-SprintForge': import.meta.env.VITE_SF_BOX === '1' ? '1' : 'launcher' }
const STATUS_TIMEOUT_MS = 6000   // the server probes each service for at most 1.5 s, in parallel
const ACTION_TIMEOUT_MS = 15000  // start and stop answer as soon as the script is launched

// Contributor diagnostics when no compatible local runtime launcher is configured.
export const MANUAL_START_COMMAND = 'python tools/team.py doctor'
export const MANUAL_STOP_COMMAND = 'python tools/team.py recover'

async function request(path, { method = 'GET', timeoutMs }) {
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null
  try {
    const res = await fetch(BASE + path, {
      method,
      headers: HEADERS,
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller ? controller.signal : undefined,
    })
    let body = null
    try { body = await res.json() } catch { body = null }
    return { res, body }
  } finally {
    if (timer) clearTimeout(timer)
  }
}

function unavailable(error) {
  return { ok: false, available: false, error }
}

async function post(action, dry) {
  try {
    const { res, body } = await request(`/${action}${dry ? '?dry=1' : ''}`, { method: 'POST', timeoutMs: ACTION_TIMEOUT_MS })
    if (res.status === 404 || !body || typeof body !== 'object') {
      return unavailable('The live launcher is not available on this page server.')
    }
    // the box edge: the services are managed there (systemd), so the page cannot stop them
    if (!res.ok && typeof body.stop_blocked === 'string' && body.stop_blocked) {
      return { ...body, ok: false, managed: true, error: body.stop_blocked }
    }
    if (!res.ok && body.ok !== false) return { ...body, ok: false, error: body.error || `The launcher answered HTTP ${res.status}.` }
    return body
  } catch (err) {
    const timedOut = err && err.name === 'AbortError'
    return unavailable(timedOut ? 'The live launcher did not answer in time.' : 'The live launcher could not be reached.')
  }
}

export const launcher = {
  async status() {
    try {
      const { res, body } = await request('/status', { timeoutMs: STATUS_TIMEOUT_MS })
      if (!res.ok || !body || body.available !== true) {
        return { available: false, error: body && typeof body.error === 'string' ? body.error : null }
      }
      return body
    } catch {
      return { available: false }
    }
  },
  start({ dry = false } = {}) {
    return post('start', dry)
  },
  stop({ dry = false } = {}) {
    return post('stop', dry)
  },
}

export default launcher
