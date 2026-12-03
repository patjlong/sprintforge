<template>
  <div class="puppet" :class="{ compact }">
    <canvas v-show="ready" ref="canvasEl" role="img" :aria-label="label"></canvas>
    <img v-if="!ready && fallbackSrc" class="fallback" :src="fallbackSrc" :alt="label" />
  </div>
</template>

<script setup>
// A talking cut-out avatar for faces the lip-sync model cannot animate (Duke Dog, 2026-09-29: Wav2Lip
// left the dog's mouth shut). The rig from controller/make_puppet_avatar.py is a still, a blink still
// and the lower jaw as its own layer. Each frame draws the still, a dark mouth gap along the jaw's top
// edge, then the jaw lowered by the real voice level from the <audio> element's WebRTC stream, all
// under a small head motion: breathing and sway at rest, a bob with the voice, a tilt while listening
// or thinking. Random blinks throughout.
// Used by StudentView.vue for render 'puppet'. The rig loads from the page server (public/avatars/<id>-puppet/)
// in both modes; in Demo the voice level comes from the demoVoice.js MediaStream instead of WebRTC.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  rig: { type: String, required: true }, // folder URL holding puppet.json and its images
  state: { type: String, default: 'idle' }, // idle | listen | think | talk
  media: { type: Object, default: null }, // the <audio> element whose srcObject carries the voice
  compact: { type: Boolean, default: false }, // card preview: no audio analysis, gentle idle only
  cutout: { type: Boolean, default: false }, // over an exam background: draw the rig's transparent set (files_cutout)
  fallbackSrc: { type: String, default: '' },
  label: { type: String, default: 'Avatar' }
})

const canvasEl = ref(null)
const ready = ref(false)
let reduced = false
let spec = null
let images = {}
let lip = 0
let raf = 0
let alive = true
let lastTime = 0
// pose, eased toward targets every frame
let open = 0
let tilt = 0
let lean = 0
let bob = 0
let blinkStart = -1
let nextBlinkAt = 0
let talkSince = 0
// voice level
let audioCtx = null
let analyser = null
let attached = null
let samples = null
let envelope = 0
let peak = 0.05
let heardSignal = false
let analyserFailed = false
let levelAt = 0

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

function voiceLevel(now) {
  if (!analyser) return null
  analyser.getFloatTimeDomainData(samples)
  let sum = 0
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
  const rms = Math.sqrt(sum / samples.length)
  if (rms > 1e-4) heardSignal = true
  const dt = Math.min(1000, now - (levelAt || now))
  levelAt = now
  // time-based decay so the jaw closes about 0.1 s after the voice stops, however often this runs
  envelope = Math.max(rms, envelope * Math.exp(-dt / 90))
  peak = Math.max(0.04, envelope, peak * Math.exp(-dt / 6000))
  return envelope
}

// how far the jaw should be open, 0 to 1
function targetOpen(now) {
  if (props.state !== 'talk') return 0
  const level = voiceLevel(now)
  const measured = level !== null && (heardSignal || now - talkSince < 1500)
  if (measured) {
    if (canvasEl.value) canvasEl.value.dataset.mouth = `voice ${level.toFixed(3)}`
    if (level < 0.008) return 0
    return Math.pow(Math.min(1, Math.max(0, (level / peak - 0.12) / 0.78)), 0.8)
  }
  // no usable level (no stream yet, or Web Audio blocked): a syllable-like flap so it still reads as talking
  if (canvasEl.value) canvasEl.value.dataset.mouth = 'cycle'
  const t = (now - talkSince) / 1000
  const flap = 0.5 + 0.35 * Math.sin(t * 2 * Math.PI * 3.1) + 0.2 * Math.sin(t * 2 * Math.PI * 1.3 + 1)
  return Math.min(1, Math.max(0, flap))
}

// the jaw drops a little less toward the corners of the mouth
function taper(x) {
  const u = Math.min(1, Math.abs(x - spec.jaw.cx) / spec.jaw.rx)
  return 0.6 + 0.4 * Math.cos((u * Math.PI) / 2)
}

// critically damped step toward a target; `ms` is the time to cover most of the gap
const ease = (value, target, dt, ms) => value + (target - value) * (1 - Math.exp(-dt / ms))

function draw(now, dt) {
  const canvas = canvasEl.value
  const ctx = canvas.getContext('2d')
  const { w, h, jaw, neck } = spec
  const t = now / 1000
  const still = !props.compact && !reduced

  const want = targetOpen(now)
  open = ease(open, want, dt, want > open ? 35 : 70) // opens fast, closes a touch slower
  tilt = ease(tilt, props.state === 'listen' ? 1.1 : props.state === 'think' ? -0.9 : 0, dt, 380)
  lean = ease(lean, props.state === 'listen' ? 3 : 0, dt, 420)
  bob = ease(bob, props.state === 'talk' ? open : 0, dt, 90)

  const breath = still ? Math.sin(t * ((2 * Math.PI) / 3.8)) * 1.4 : 0
  const sway = still ? Math.sin(t * ((2 * Math.PI) / 7.1)) * 0.35 + Math.sin(t * ((2 * Math.PI) / 11.3)) * 0.2 : 0
  const angle = ((reduced ? 0 : tilt + sway + bob * 0.5) * Math.PI) / 180
  const dy = breath + lean + (reduced ? 0 : bob * 3)

  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, w, h)
  // tilt and bob about the neck, slightly zoomed so the frame edges never show
  ctx.translate(neck[0], neck[1])
  ctx.rotate(angle)
  ctx.scale(1.045, 1.045)
  ctx.translate(-neck[0], -neck[1] + dy)
  ctx.drawImage(images.base, 0, 0)

  // blink: a quick fade to the shut-eye still and back, about 150 ms
  if (blinkStart < 0 && now >= nextBlinkAt) blinkStart = now
  if (blinkStart >= 0) {
    const k = (now - blinkStart) / (reduced ? 220 : 150)
    if (k >= 1) {
      blinkStart = -1
      scheduleBlink(now)
    } else {
      ctx.globalAlpha = k < 0.3 ? k / 0.3 : k > 0.7 ? (1 - k) / 0.3 : 1
      ctx.drawImage(images.blink, 0, 0)
      ctx.globalAlpha = 1
    }
  }

  const drop = open * spec.max_drop
  if (drop > 0.4) {
    // the mouth gap: from the jaw's top edge down to where the dropped jaw now starts
    const top = spec.top
    ctx.beginPath()
    let started = false
    for (let i = 0; i < top.length; i++) {
      if (top[i] < 0) continue
      if (!started) ctx.moveTo(jaw.x + i, top[i])
      else ctx.lineTo(jaw.x + i, top[i])
      started = true
    }
    for (let i = top.length - 1; i >= 0; i--) {
      if (top[i] < 0) continue
      ctx.lineTo(jaw.x + i + 1, top[i] + drop * taper(jaw.x + i) + 1)
    }
    ctx.closePath()
    ctx.fillStyle = spec.mouth
    ctx.fill()
    ctx.save()
    ctx.clip()
    ctx.beginPath()
    ctx.ellipse(jaw.cx, lip + drop + 4, jaw.rx * 0.5, Math.max(3, drop * 0.45), 0, 0, Math.PI * 2)
    ctx.fillStyle = spec.tongue
    ctx.fill()
    ctx.restore()
  }
  // the jaw, two pixel columns at a time, each lowered by its share of the drop
  for (let i = 0; i < jaw.w; i += 2) {
    const off = drop * taper(jaw.x + i)
    ctx.drawImage(images.jaw, i, 0, 2, jaw.h, jaw.x + i, jaw.y + off, 2, jaw.h)
  }
  canvas.dataset.open = open.toFixed(2)
}

function scheduleBlink(now) {
  const [lo, hi] = reduced ? [4500, 8000] : [2800, 6000]
  nextBlinkAt = now + lo + Math.random() * (hi - lo)
}

function tick(now) {
  if (!alive) return
  raf = requestAnimationFrame(tick)
  const dt = Math.min(250, now - (lastTime || now))
  lastTime = now
  attachAnalyser()
  draw(now, dt)
}

watch(
  () => props.state,
  (next) => {
    if (next === 'talk') talkSince = performance.now()
  }
)

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.decoding = 'async'
    image.onload = () => resolve(image)
    image.onerror = reject
    image.src = src
  })
}

let loadToken = 0
async function load() {
  const token = ++loadToken // a newer load (rig or cut-out changed) wins; never two animation loops
  ready.value = false
  cancelAnimationFrame(raf)
  spec = null
  try {
    const root = props.rig.endsWith('/') ? props.rig : `${props.rig}/`
    const response = await fetch(`${root}puppet.json`, { cache: 'no-store' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const loaded = await response.json()
    const files = (props.cutout && loaded.files_cutout) || loaded.files
    const entries = await Promise.all(Object.entries(files).map(async ([key, file]) => [key, await loadImage(root + file)]))
    if (!alive || token !== loadToken) return
    spec = loaded
    images = Object.fromEntries(entries)
    lip = Math.min(...spec.top.filter((v) => v >= 0))
    const canvas = canvasEl.value
    canvas.width = spec.w
    canvas.height = spec.h
    ready.value = true
    if (props.state === 'talk') talkSince = performance.now()
    scheduleBlink(performance.now() - (props.compact ? 1500 : 0))
    lastTime = 0
    raf = requestAnimationFrame(tick)
  } catch {
    ready.value = false // the fallback image stays up
  }
}

let motionQuery = null
const onMotion = () => (reduced = Boolean(motionQuery && motionQuery.matches))

watch(() => [props.rig, props.cutout], load)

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
.puppet {
  position: relative;
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  background: var(--sf-stage);
  overflow: hidden;
}
.puppet canvas, .puppet .fallback { width: 100%; height: 100%; object-fit: contain; display: block; }
</style>
