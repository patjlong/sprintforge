// Demo mode's data: the captured fixtures under public/demo/ (read-only, fetched lazily and cached),
// plus a small mutable store in localStorage for everything a professor can change while clicking
// around (setup, banks, courses, notes, demo sessions, drafting settings, drafts and decisions).
// Contract 3 in docs/demo-mode/CONTRACT.md describes the fixture layout.
//
// Nothing here talks to the gateway or the avatar backend. Demo code never imports api.js.
import { DEMO_STATE_KEY, resetDemoData as resetAndReload } from '../mode.js'

const BASE = (import.meta.env && import.meta.env.BASE_URL) || '/'
export const DEMO_ROOT = `${BASE}demo/`
export const demoUrl = (path) => DEMO_ROOT + String(path || '').replace(/^\/+/, '')

// A fixture that is missing or unreadable. The message is plain, because components show it as is.
export class DemoDataError extends Error {
  constructor(message, path) {
    super(message)
    this.name = 'DemoDataError'
    this.path = path
  }
}

const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)))
const fixtures = new Map() // path -> Promise of the parsed body

// One JSON file under /demo/. Asked for as JSON so the dev server's page fallback never answers a
// missing file with index.html; anything that is not JSON counts as missing.
function load(path) {
  if (!fixtures.has(path)) {
    const pending = (async () => {
      let response
      try {
        response = await fetch(demoUrl(path), { headers: { Accept: 'application/json' }, cache: 'no-cache' })
      } catch {
        throw new DemoDataError(`The demo data could not be read (${path}). Reload the page.`, path)
      }
      if (!response.ok) {
        throw new DemoDataError(`The demo data is missing ${path}. Rebuild it with controller/build_demo_fixtures.py, or turn Live on.`, path)
      }
      const text = await response.text()
      try {
        return JSON.parse(text)
      } catch {
        throw new DemoDataError(`The demo data file ${path} is not readable. Rebuild it with controller/build_demo_fixtures.py, or turn Live on.`, path)
      }
    })()
    pending.catch(() => fixtures.delete(path)) // a later call may try again
    fixtures.set(path, pending)
  }
  return fixtures.get(path)
}

// A fixture body the caller may change freely.
export async function fixture(path) {
  return clone(await load(path))
}

// A fixture that may legitimately not exist (an exam with no materials): the fallback instead.
export async function optionalFixture(path, fallback) {
  try {
    return await fixture(path)
  } catch (error) {
    if (error instanceof DemoDataError) return clone(fallback)
    throw error
  }
}

export const examKey = (course, exam) => `${course}__${exam}`

// ---------------------------------------------------------------- manifest
let manifestCache = null // the parsed manifest once loaded, for synchronous lookups

export async function manifest() {
  const body = await load('manifest.json')
  manifestCache = body
  return body
}

export function manifestNow() {
  return manifestCache
}

// Every string inside the manifest, with the key path that led to it (the file map's shape is the
// fixture builder's choice, so lookups search it instead of assuming one layout).
function strings(node, trail = [], out = [], depth = 0) {
  if (depth > 6 || node == null) return out
  if (typeof node === 'string') out.push({ value: node, trail })
  else if (Array.isArray(node)) node.forEach((item, i) => strings(item, [...trail, String(i)], out, depth + 1))
  else if (typeof node === 'object') for (const [key, value] of Object.entries(node)) strings(value, [...trail, key], out, depth + 1)
  return out
}

// The file extension and content type the fixture builder recorded for a session's export.
export function exportInfo(sessionId) {
  const fallback = { path: `fixtures/export/${sessionId}.md`, contentType: 'text/markdown; charset=utf-8' }
  const m = manifestCache
  if (!m) return fallback
  // the builder's own layout: fixtures.export[id] = { url, content_type, filename }
  const entry = m.fixtures && m.fixtures.export && m.fixtures.export[sessionId]
  if (entry && typeof entry.url === 'string') {
    return { path: entry.url.replace(/^\/?demo\//, ''), contentType: entry.content_type || fallback.contentType, filename: entry.filename }
  }
  const hit = strings(m).find((s) => new RegExp(`export/${sessionId.replace(/[^\w-]/g, '')}\\.[a-z0-9]+$`, 'i').test(s.value))
  if (!hit) return fallback
  const file = hit.value.replace(/^.*?(export\/)/, 'fixtures/export/').replace(/^fixtures\/fixtures\//, 'fixtures/')
  // a content type recorded beside it, when there is one
  let contentType = fallback.contentType
  const siblings = strings(m).filter((s) => s.trail.slice(0, -1).join('/') === hit.trail.slice(0, -1).join('/'))
  const typed = siblings.find((s) => /^[a-z]+\/[\w.+-]+/i.test(s.value) && !s.value.includes('/demo/') && !s.value.includes('export/'))
  if (typed) contentType = typed.value
  return { path: file, contentType }
}

// The clip's URL as the builder recorded it: audio[voiceKey][lineKey].url, else null.
export function audioUrl(voiceKey, lineKey) {
  const m = manifestCache
  const entry = m && m.audio && m.audio[voiceKey] && m.audio[voiceKey][lineKey]
  const url = entry && (typeof entry === 'string' ? entry : entry.url)
  if (!url) return null
  return url.startsWith('/') || /^https?:/.test(url) ? url : demoUrl(url)
}

// The extension the voice clips use, read from the preview URLs (/demo/audio/<voice>/preview.<ext>).
export function audioExtensions() {
  const found = []
  const m = manifestCache
  if (m) {
    for (const s of strings(m)) {
      const match = /\/demo\/audio\/[^/]+\/[^/]+\.([a-z0-9]+)$/i.exec(s.value) || /^audio\/[^/]+\/[^/]+\.([a-z0-9]+)$/i.exec(s.value)
      if (match && !found.includes(match[1].toLowerCase())) found.push(match[1].toLowerCase())
    }
    const named = m.audio_ext || m.audio_format || (m.audio && (m.audio.ext || m.audio.format))
    if (typeof named === 'string' && !found.includes(named.replace(/^\./, ''))) found.unshift(named.replace(/^\./, ''))
  }
  for (const ext of ['ogg', 'opus', 'wav', 'mp3']) if (!found.includes(ext)) found.push(ext)
  return found
}

// The Markdown fixture for one material: markdown/<course>__<exam>__<n>.json, where the manifest maps
// the file name to n. When the map cannot be read, the numbered files are scanned for that name.
export async function markdownFixture(course, exam, name, count = 8) {
  const key = examKey(course, exam)
  let m = null
  try {
    m = await manifest()
  } catch {
    m = null
  }
  const candidates = []
  // the builder's own layout: fixtures.markdown["<course>__<exam>"][name] = { n, url }
  const entry = m && m.fixtures && m.fixtures.markdown && m.fixtures.markdown[key] && m.fixtures.markdown[key][name]
  if (entry && entry.url) candidates.push(entry.url)
  if (entry && entry.n != null) candidates.push(`fixtures/markdown/${key}__${entry.n}.json`)
  if (m) {
    for (const s of strings(m)) {
      const path = s.value
      if (path.includes(`markdown/${key}__`) && s.trail.some((part) => part === name)) candidates.push(path)
    }
    // { ...: { "<course>__<exam>": { "<name>": n } } } or { "<course>__<exam>__<name>": n }
    const visit = (node, depth = 0) => {
      if (!node || typeof node !== 'object' || depth > 6) return
      for (const [k, v] of Object.entries(node)) {
        if ((k === name || k === `${key}__${name}`) && (typeof v === 'number' || (typeof v === 'string' && /^\d+$/.test(v)))) {
          candidates.push(`fixtures/markdown/${key}__${v}.json`)
        }
        if (v && typeof v === 'object' && !Array.isArray(v) && v.name === name && (v.n != null || v.file || v.path)) {
          if (v.file || v.path) candidates.push(String(v.file || v.path))
          if (v.n != null) candidates.push(`fixtures/markdown/${key}__${v.n}.json`)
        }
        if (typeof v === 'string' && v === name && /__\d+(\.json)?$/.test(k) && k.includes(key)) {
          candidates.push(k.includes('/') ? k : `fixtures/markdown/${k.endsWith('.json') ? k : `${k}.json`}`)
        }
        visit(v, depth + 1)
      }
    }
    visit(m)
  }
  const normalize = (path) => {
    let p = String(path).replace(/^\/?demo\//, '').replace(/^\/+/, '')
    if (!p.startsWith('fixtures/')) p = `fixtures/${p.replace(/^.*?markdown\//, 'markdown/')}`
    return p
  }
  for (const path of [...new Set(candidates.map(normalize))]) {
    try {
      const body = await fixture(path)
      if (!body.name || body.name === name) return body
    } catch {
      /* try the next one */
    }
  }
  for (let n = 0; n <= count; n++) {
    try {
      const body = await fixture(`fixtures/markdown/${key}__${n}.json`)
      if (body && body.name === name) return body
    } catch {
      /* not this number */
    }
  }
  throw new DemoDataError(`The demo data has no Markdown for ${name}. Turn Live on to convert it.`)
}

// ---------------------------------------------------------------- the mutable store
const blank = () => ({
  version: 1,
  config: null, // the professor's setup, once saved in demo
  banks: {}, // bank id -> bank, once saved in demo
  courses: null, // the whole course list (ids, titles, exams), once a course or exam is added in demo
  notes: {}, // captured session id -> professor notes written in demo
  sessions: {}, // demo session id -> full session record
  draftSettings: {}, // "<course>__<exam>" -> drafting settings
  drafts: {}, // "<course>__<exam>" -> { drafts (pending), last_run }
  decisions: {}, // "<course>__<exam>" -> { draft id -> 'accepted' | 'rejected' }
  acceptedTexts: {}, // "<course>__<exam>" -> question texts accepted from drafts in demo
  draftRuns: 0
})

let state = null
let listening = false
let storageOk = true // false once storage throws: from then on the store lives in this page only

// What is stored now, or null when storage cannot be used (then the in-page copy is the truth).
function read() {
  if (!storageOk) return null
  try {
    const raw = window.localStorage.getItem(DEMO_STATE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (parsed && parsed.version === 1) return { ...blank(), ...parsed }
    }
    return blank()
  } catch {
    storageOk = false // blocked or broken storage
    return null
  }
}

function write(next) {
  if (!storageOk) return
  try {
    window.localStorage.setItem(DEMO_STATE_KEY, JSON.stringify(next))
  } catch {
    storageOk = false // not remembered across reloads, but this page keeps working
  }
}

// Another tab (the student view opened from Setup) wrote the store: read it again next time.
function listen() {
  if (listening) return
  listening = true
  try {
    window.addEventListener('storage', (event) => {
      if (storageOk && (event.key === DEMO_STATE_KEY || event.key === null)) state = null
    })
  } catch {
    /* single tab only */
  }
}

export function getState() {
  listen()
  if (!state) state = read() || blank()
  return state
}

// Read, change, write in one step, starting from what is stored now, so two open tabs do not
// overwrite each other's changes.
export function mutate(change) {
  listen()
  const fresh = read() || getState()
  const result = change(fresh)
  state = fresh
  write(fresh)
  return result
}

export function resetDemoData() {
  state = blank()
  resetAndReload()
}

export { clone }
