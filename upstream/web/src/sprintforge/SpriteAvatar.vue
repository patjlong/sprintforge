<template>
  <div class="sprite" :class="{ compact, talking: state === 'talk' && !reduced }">
    <canvas v-show="ready" ref="canvasEl" role="img" :aria-label="label"></canvas>
    <img v-if="!ready && fallbackSrc" class="fallback" :src="fallbackSrc" :alt="label" />
  </div>
</template>

<script setup>
// A 2D sprite avatar drawn from its sheet on a canvas. States: idle (breathing, random blinks),
// listen (head tilt while the student answers), think (waiting on the assessor) and talk (mouth
// frames driven by the real voice level from the <audio> element's WebRTC stream).
// Used by StudentView.vue and AvatarsTab.vue for render 'sprite', an older type that no preset or demo fixture
// uses now. In Demo the voice level comes from the demoVoice.js MediaStream instead of WebRTC.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from './api.js'

const props = defineProps({
  avatarId: { type: String, required: true },
  state: { type: String, default: 'idle' }, // idle | listen | think | talk
  media: { type: Object, default: null }, // the <audio> element whose srcObject carries the voice
  compact: { type: Boolean, default: false }, // card preview: no audio analysis
  fallbackSrc: { type: String, default: '' },
  label: { type: String, default: 'Avatar' }
})

const canvasEl = ref(null)
const ready = ref(false)
const reduced = ref(false)
let spec = null
let sheet = null
let raf = 0
let alive = true
let current = null // { name, frames, fps, loop, index, elapsed }
let queue = [] // one-shot animations to play before the state's loop: [{ name, reverse }]
let resume = null // where the loop was when a blink interrupted it
let drawn = -1
let lastTime = 0
let nextBlinkAt = 0
let talkSince = 0
let mouthAt = 0
let mouth = 'closed'
// voice level
let audioCtx = null
let analyser = null
let attached = null
let samples = null
let envelope = 0
let peak = 0.05
let heardSignal = false
let analyserFailed = false

const BASE = { idle: 'idle', listen: 'listen', think: 'think', talk: 'talk' }
const ENTER = { listen: 'listen_enter', think: 'think_enter' }
const BLINK = { idle: 'blink', listen: 'listen_blink' }

function anim(name) {
  return spec && spec.animations[name]
}

function framesOf(name, reverse = false) {
  const a = anim(name)
  if (!a) return []
  let frames = a.frames
  if (reduced.value && name === 'idle') frames = frames.filter((_, i) => i % 2 === 0) // fewer, slower frames
  return reverse ? [...frames].reverse() : frames
}

function start(name, { reverse = false, loop } = {}) {
  const a = anim(name)
  if (!a) return false
  current = { name, frames: framesOf(name, reverse), fps: a.fps * (reduced.value ? 0.5 : 1), loop: loop ?? a.loop, index: 0, elapsed: 0 }
  return true
}

function baseLoop() {
  const name = BASE[props.state] || 'idle'
  if (name === 'talk') {
    talkSince = performance.now()
    current = { name: 'talk', frames: [], fps: 0, loop: true, index: 0, elapsed: 0 }
  } else if (!start(name, { loop: true })) {
    start('idle', { loop: true })
  }
  if (resume && resume.name === current.name) current.index = resume.index % Math.max(1, current.frames.length) // pick up the breath after a blink
  resume = null
}

function advance() {
  while (queue.length) {
    const step = queue.shift()
    if (start(step.name, { reverse: step.reverse, loop: false })) return
  }
  baseLoop()
}

function scheduleBlink(now) {
  const [lo, hi] = reduced.value ? [4500, 8000] : [3000, 6000]
  nextBlinkAt = now + lo + Math.random() * (hi - lo)
}

watch(
  () => props.state,
  (next, prev) => {
    if (!spec) return
    queue = []
    resume = null
    if (ENTER[prev] && anim(ENTER[prev])) queue.push({ name: ENTER[prev], reverse: true }) // ease out of the old pose
    if (prev === 'talk' && next !== 'talk' && !reduced.value && Math.random() < 0.6 && anim('nod')) queue.push({ name: 'nod' })
    if (ENTER[next] && anim(ENTER[next])) queue.push({ name: ENTER[next] })
    advance()
  }
)

// ---------------------------------------------------------------- voice level
function attachAnalyser() {
  if (props.compact || analyserFailed || !props.media) return
  const stream = props.media.srcObject
  if (!stream || stream === attached || !stream.getAudioTracks || !stream.getAudioTracks().length) return
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)()
    const source = audioCtx.createMediaStreamSource(stream)
    analyser = audioCtx.createAnalyser()
    analyser.fftSize = 1024
    source.connect(analyser) // analysis only: the <audio> element still plays the voice
    samples = new Float32Array(analyser.fftSize)
    attached = stream
    heardSignal = false
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {})
  } catch {
    analyserFailed = true
    analyser = null
  }
}

let levelAt = 0
function voiceLevel(now) {
  if (!analyser) return null
  analyser.getFloatTimeDomainData(samples)
  let sum = 0
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
  const rms = Math.sqrt(sum / samples.length)
  if (rms > 1e-4) heardSignal = true
  const dt = Math.min(1000, now - (levelAt || now))
  levelAt = now
  // time-based decay: the mouth closes about 0.1 s after the voice stops, however often this runs
  envelope = Math.max(rms, envelope * Math.exp(-dt / 90))
  peak = Math.max(0.04, envelope, peak * Math.exp(-dt / 6000))
  return envelope
}

function mouthFor(level) {
  if (level < 0.008) return 'closed'
  const norm = level / peak
  if (norm < 0.3) return 'slight'
  if (norm < 0.62 || reduced.value) return mouth === 'round' || Math.random() < 0.12 ? (reduced.value ? 'open' : 'round') : 'open'
  return 'wide'
}

function talkFrame(now) {
  const interval = reduced.value ? 160 : 70
  if (now - mouthAt < interval) return null
  mouthAt = now
  const levels = spec.talk_levels || {}
  const level = voiceLevel(now)
  const measured = level !== null && (heardSignal || now - talkSince < 1500)
  if (canvasEl.value) canvasEl.value.dataset.mouth = measured ? `voice ${level.toFixed(3)}` : 'cycle' // for debugging in devtools
  if (measured) {
    mouth = mouthFor(level)
    return levels[mouth] ?? levels.closed
  }
  // no usable level (no stream, or Web Audio is blocked): cycle the talk frames instead
  const cycle = framesOf('talk')
  if (!cycle.length) return null
  const step = Math.floor((now - talkSince) / (reduced.value ? 240 : 110)) % cycle.length
  return reduced.value ? cycle[step - (step % 2)] : cycle[step]
}

// ---------------------------------------------------------------- drawing loop
function draw(frameIndex) {
  if (frameIndex === drawn || frameIndex == null) return
  const rect = spec.frames[frameIndex]
  const canvas = canvasEl.value
  if (!rect || !canvas) return
  const ctx = canvas.getContext('2d')
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  ctx.drawImage(sheet, rect.x, rect.y, rect.w, rect.h, 0, 0, canvas.width, canvas.height)
  drawn = frameIndex
}

function tick(now) {
  if (!alive) return
  raf = requestAnimationFrame(tick)
  const dt = Math.min(250, now - (lastTime || now))
  lastTime = now
  attachAnalyser()
  if (!current) baseLoop()
  const inLoop = !queue.length && current.loop
  // random blinks while idle or listening
  if (inLoop && now >= nextBlinkAt) {
    scheduleBlink(now)
    const blink = BLINK[props.state]
    if (blink && anim(blink) && current.name === BASE[props.state]) {
      resume = { name: current.name, index: current.index + 1 }
      start(blink, { loop: false })
    }
  }
  if (current.name === 'talk') {
    draw(talkFrame(now))
    return
  }
  current.elapsed += dt
  const frameMs = 1000 / Math.max(0.5, current.fps)
  while (current.elapsed >= frameMs) {
    current.elapsed -= frameMs
    current.index += 1
    if (current.index >= current.frames.length) {
      if (current.loop) current.index = 0
      else {
        advance()
        if (current.name === 'talk') return
        break
      }
    }
  }
  draw(current.frames[Math.min(current.index, current.frames.length - 1)])
}

async function load() {
  ready.value = false
  cancelAnimationFrame(raf)
  spec = null
  current = null
  queue = []
  drawn = -1
  try {
    const response = await fetch(api.spriteUrl(props.avatarId, 'json'), { cache: 'no-store' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const loaded = await response.json()
    const image = new Image()
    image.decoding = 'async'
    await new Promise((resolve, reject) => {
      image.onload = resolve
      image.onerror = reject
      image.src = api.spriteUrl(props.avatarId, 'sheet', loaded.built)
    })
    if (!alive) return
    spec = loaded
    sheet = image
    const canvas = canvasEl.value
    canvas.width = spec.frame_width
    canvas.height = spec.frame_height
    ready.value = true
    const now = performance.now()
    scheduleBlink(now - (props.compact ? 1500 : 0))
    if (ENTER[props.state]) queue = [{ name: ENTER[props.state] }]
    advance()
    draw(spec.neutral)
    lastTime = 0
    raf = requestAnimationFrame(tick)
  } catch {
    ready.value = false // the fallback image stays up
  }
}

let motionQuery = null
const onMotion = () => (reduced.value = Boolean(motionQuery && motionQuery.matches))

watch(() => props.avatarId, load)

onMounted(() => {
  motionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null
  onMotion()
  if (motionQuery && motionQuery.addEventListener) motionQuery.addEventListener('change', onMotion)
  load()
})

onBeforeUnmount(() => {
  alive = false
  cancelAnimationFrame(raf)
  if (motionQuery && motionQuery.removeEventListener) motionQuery.removeEventListener('change', onMotion)
  if (audioCtx) audioCtx.close().catch(() => {})
})
</script>

<style scoped>
/* a flat stone panel behind the sprite: one solid fill, no glow */
.sprite {
  position: relative;
  width: 100%;
  height: 100%;
  display: grid;
  place-items: end center;
  background: var(--sf-stage);
  overflow: hidden;
}
.sprite canvas, .sprite .fallback { width: 100%; height: 100%; object-fit: contain; display: block; }
.sprite.talking canvas { animation: sprite-bob 0.6s var(--sf-ease-in-out) infinite; transform-origin: 50% 100%; }
@keyframes sprite-bob { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-2px); } }
.compact { background: var(--sf-stage); }
@media (prefers-reduced-motion: reduce) { .sprite.talking canvas { animation: none; } }
</style>
