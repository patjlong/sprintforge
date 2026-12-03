// Demo or Live, chosen once per page load (docs/demo-mode/CONTRACT.md, Contract 1).
//
// Demo answers every interviewer call in the browser from captured fixtures (src/sprintforge/demo/),
// so nothing but the page server has to run. Live is the real prototype: gateway, avatar backend,
// local models. api.js and useAvatarLink.js read the mode once, at module load, so switching
// saves the choice and reloads the page; every component then starts clean in the new mode.
//
// This file imports nothing from the app, so any module can import it without a cycle.
import { ref } from 'vue'

export const MODE_KEY = 'sprintforge-mode' // localStorage, values 'demo' | 'live'
export const DEMO_STATE_KEY = 'sprintforge-demo-state-v1' // the in-browser demo store (demo/demoStore.js)
const MODES = ['demo', 'live']

let current = null // fixed after the first read: stable for the page's lifetime

// ?mode= from the query string, or from a query written after the hash (#/student?mode=demo)
function urlMode() {
  try {
    const fromSearch = new URLSearchParams(window.location.search).get('mode')
    if (MODES.includes(fromSearch)) return fromSearch
    const hash = window.location.hash || ''
    const at = hash.indexOf('?')
    if (at >= 0) {
      const fromHash = new URLSearchParams(hash.slice(at + 1)).get('mode')
      if (MODES.includes(fromHash)) return fromHash
    }
  } catch {
    /* no usable URL: fall through to the saved choice */
  }
  return null
}

function savedMode() {
  try {
    const value = window.localStorage.getItem(MODE_KEY)
    return MODES.includes(value) ? value : null
  } catch {
    return null
  }
}

function save(mode) {
  try {
    window.localStorage.setItem(MODE_KEY, mode)
    return true
  } catch {
    return false // storage blocked: the choice lasts only as long as the URL says so
  }
}

// URL ?mode= wins (and is saved), then the saved choice, else demo. Box builds (VITE_SF_BOX=1, replaced at
// build time) default to live: the services run there under systemd, and the professor link (/prof) carries no
// ?mode=, so a first visit would otherwise land on the sample fixtures instead of the box gateway.
export function getMode() {
  if (current) return current
  // Box builds are the final product on the class server (2026-11-10): always Live. There is no Demo mode
  // there, so neither ?mode= nor an old saved choice can switch the page to the sample fixtures.
  if (import.meta.env.VITE_SF_BOX === '1') {
    current = 'live'
    return current
  }
  const fromUrl = urlMode()
  if (fromUrl) save(fromUrl)
  current = fromUrl || savedMode() || (import.meta.env.VITE_SF_BOX === '1' ? 'live' : 'demo')
  return current
}

export function isDemo() {
  return getMode() === 'demo'
}

// The page URL without any ?mode=, so a reload after switching is not pulled back by an old URL.
// When the choice could not be saved (storage blocked), the URL carries it instead.
function urlForMode(mode, saved) {
  try {
    const url = new URL(window.location.href)
    url.searchParams.delete('mode')
    if (!saved) url.searchParams.set('mode', mode)
    let hash = url.hash || ''
    const at = hash.indexOf('?')
    if (at >= 0) {
      const params = new URLSearchParams(hash.slice(at + 1))
      params.delete('mode')
      const rest = params.toString()
      hash = hash.slice(0, at) + (rest ? `?${rest}` : '')
      url.hash = hash
    }
    return url.toString()
  } catch {
    return null
  }
}

// Saves the choice, then reloads so every component starts clean in the new mode. getMode() keeps
// returning this page's mode until the reload (the API was already picked at load).
export function setMode(mode, { reload = true } = {}) {
  if (!MODES.includes(mode)) throw new Error(`Unknown mode: ${mode}`)
  const saved = save(mode)
  if (!reload) return
  const clean = urlForMode(mode, saved)
  try {
    if (clean && clean !== window.location.href) window.history.replaceState(window.history.state, '', clean)
  } catch {
    /* the reload below still happens */
  }
  window.location.reload()
}

// StudentView sets this true while a session is between Begin and done, so the switch can ask first.
export const examActive = ref(false)

// Clears the in-browser demo store (setup, banks, notes, demo sessions, drafts, decisions) and reloads.
export function resetDemoData() {
  try {
    window.localStorage.removeItem(DEMO_STATE_KEY)
  } catch {
    /* nothing was stored */
  }
  window.location.reload()
}
