// Demo mode's voice: the pre-generated Kokoro clips under /demo/audio/<voiceKey>/<lineKey>.<ext>,
// played through one AudioContext into one MediaStreamAudioDestinationNode. demoLink.js hands that
// stream to the student view's <audio> element, so the element plays the voice and the puppet and
// sprite avatars read the same stream with their own analysers, exactly as they read the WebRTC
// stream in Live mode. Nothing is connected to the context's own speakers, so nothing plays twice.
//
// A line with no clip (or a clip that fails to load or decode) is "spoken" silently: the speaking
// state stays on for about as long as reading it aloud would take (2.6 words a second), so the
// exam flow never waits on audio that is not there.
import { ref } from 'vue'
import { audioExtensions, audioUrl, demoUrl, manifest } from './demoStore.js'

const WORDS_PER_SECOND = 2.6
const LOAD_TIMEOUT_MS = 6000

export const speaking = ref(false) // true from the first sound of a run of lines until the last one ends

let ctx = null
let destination = null
let unlockBound = false
const buffers = new Map() // "<voiceKey>/<lineKey>" -> Promise<AudioBuffer | null>
let queue = []
let running = false
let generation = 0
let current = null // { stop() } for the line playing now

function AudioContextClass() {
  return window.AudioContext || window.webkitAudioContext
}

// The one context and destination, made on first use. A context made outside a click starts
// suspended; it is resumed on the next click or key press (and in connect, inside Begin's click).
export function ensureContext() {
  if (!ctx) {
    const Ctx = AudioContextClass()
    if (!Ctx) return null
    try {
      ctx = new Ctx()
      destination = ctx.createMediaStreamDestination()
    } catch {
      ctx = null
      destination = null
      return null
    }
  }
  bindUnlock()
  return ctx
}

function bindUnlock() {
  if (unlockBound) return
  unlockBound = true
  const unlock = () => {
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {})
  }
  for (const type of ['pointerdown', 'keydown', 'touchstart']) {
    try {
      window.addEventListener(type, unlock, { capture: true, passive: true })
    } catch {
      /* no window events: resume() in connect still runs */
    }
  }
}

// Call inside a click (Begin) so the browser lets the voice play.
export function resume() {
  const c = ensureContext()
  if (c && c.state === 'suspended') return c.resume().catch(() => {})
  return Promise.resolve()
}

// The stream the student view's <audio> element plays.
export function stream() {
  ensureContext()
  return destination ? destination.stream : null
}

const words = (text) => String(text || '').trim().split(/\s+/).filter(Boolean).length
export const speakingMs = (text) => Math.min(20000, Math.max(800, Math.round((words(text) / WORDS_PER_SECOND) * 1000)))

const withTimeout = (promise, ms) =>
  Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve(null), ms))])

// Fetch and decode one clip, trying the extension the manifest names first. Null when there is none.
function clip(voiceKey, lineKey) {
  const id = `${voiceKey}/${lineKey}`
  if (!buffers.has(id)) {
    const pending = (async () => {
      const c = ensureContext()
      if (!c) return null
      try {
        await manifest()
      } catch {
        /* no manifest: try the usual extensions */
      }
      // the URL the manifest records first, then the usual layout with each likely extension
      const recorded = audioUrl(voiceKey, lineKey)
      const base = `audio/${encodeURIComponent(voiceKey)}/${encodeURIComponent(lineKey)}`
      const urls = [...new Set([...(recorded ? [recorded] : []), ...audioExtensions().map((ext) => demoUrl(`${base}.${ext}`))])]
      for (const url of urls) {
        let response
        try {
          response = await fetch(url, { headers: { Accept: 'audio/*' } })
        } catch {
          return null
        }
        if (!response.ok) continue
        const type = response.headers.get('content-type') || ''
        if (type.includes('text/html')) continue // the page fallback, not a clip
        try {
          const data = await response.arrayBuffer()
          return await new Promise((resolve, reject) => {
            const result = c.decodeAudioData(data, resolve, reject)
            if (result && typeof result.then === 'function') result.then(resolve, reject)
          })
        } catch {
          return null // a clip that cannot be decoded is spoken silently
        }
      }
      return null
    })()
    buffers.set(id, pending)
  }
  return buffers.get(id)
}

// Start fetching clips now so the first line plays without a gap.
export function preload(lineKeys, voiceKey) {
  if (!voiceKey) return
  for (const key of lineKeys || []) if (key) clip(voiceKey, key)
}

function normalize(item, voiceKey) {
  if (item && typeof item === 'object') return { key: item.key || null, text: item.text || '', voiceKey: item.voiceKey || voiceKey || null }
  const value = String(item || '')
  // a line key is a short identifier; anything with spaces is text to speak silently
  return /^[\w.-]{1,80}$/.test(value) ? { key: value, text: '', voiceKey: voiceKey || null } : { key: null, text: value, voiceKey: voiceKey || null }
}

async function canPlay() {
  const c = ensureContext()
  if (!c) return false
  if (c.state !== 'running') await withTimeout(c.resume().catch(() => {}), 400)
  return c.state === 'running'
}

// One line on air: a clip through the destination, or a silent wait. Resolves when it ends or is
// stopped; a stalled context never holds the exam (the guard ends it a little after its length).
function onAir(gen, start, ms) {
  return new Promise((resolve) => {
    let guard = null
    let stopSource = () => {}
    const handle = {
      stop() {
        stopSource()
        finish()
      }
    }
    function finish() {
      if (handle.done) return
      handle.done = true
      clearTimeout(guard)
      if (current === handle) current = null
      resolve()
    }
    current = handle
    try {
      stopSource = start(finish) || stopSource
    } catch {
      finish()
      return
    }
    guard = setTimeout(finish, ms)
    if (gen !== generation) handle.stop()
  })
}

function playBuffer(buffer, gen) {
  return onAir(gen, (finish) => {
    const source = ctx.createBufferSource()
    source.buffer = buffer
    source.connect(destination)
    source.onended = finish
    source.start()
    return () => {
      try {
        source.stop()
      } catch {
        /* already stopped */
      }
    }
  }, Math.round(buffer.duration * 1000) + 1500)
}

const simulate = (ms, gen) => onAir(gen, () => null, ms)

async function run() {
  running = true
  const gen = generation
  while (queue.length && gen === generation) {
    const entry = queue.shift()
    const buffer = entry.buffer ? await withTimeout(entry.buffer, LOAD_TIMEOUT_MS) : null
    if (gen !== generation) return
    const audible = buffer ? await canPlay() : false
    if (gen !== generation) return
    speaking.value = true
    if (buffer && audible) await playBuffer(buffer, gen)
    else await simulate(buffer ? Math.round(buffer.duration * 1000) : speakingMs(entry.text), gen)
  }
  if (gen === generation) {
    speaking.value = false
    running = false
  }
}

// Speak one line: a line key (its clip), text (spoken silently), or { key, text } (the clip, or the
// text silently when the clip is missing). Lines queue and play in order.
export function say(item, voiceKey) {
  const entry = normalize(item, voiceKey)
  if (entry.key && entry.voiceKey) entry.buffer = clip(entry.voiceKey, entry.key)
  if (!entry.text && !entry.buffer) entry.text = entry.key ? entry.key.replace(/[_-]+/g, ' ') : ''
  queue.push(entry)
  if (!running) run()
}

// Stop the line playing now and drop the rest (the student started answering over it).
export function stop() {
  generation += 1
  queue = []
  running = false
  if (current) current.stop()
  current = null
  speaking.value = false
}

export function isSpeaking() {
  return speaking.value
}
