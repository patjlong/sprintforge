<template>
  <div ref="boxEl" class="pixel" :class="{ compact }">
    <canvas v-show="ready" ref="canvasEl" role="img" :aria-label="label"></canvas>
    <img v-if="!ready && fallbackSrc" class="fallback" :src="fallbackSrc" :alt="label" />
  </div>
</template>

<script setup>
// A retro pixel-art avatar: native frames from its sheet, drawn at a whole-number scale with no
// smoothing, on a flat panel. It plays the move the assessor's local model picked for each line,
// then talks (a one-pixel shake with the mouth opening and closing) while the voice plays, listens
// while the student answers and thinks while the next line is prepared. The move logic lives in
// pixelPlayer.js, shared with docs/sprites/pixel-preview.html.
// Used by StudentView.vue (the stage) and AvatarsTab.vue (compact cards). Its files come from api.pixelUrl:
// GET /gw/catalog/avatar/pixel in Live, /demo/avatars/<id>/pixel/ in Demo.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from './api.js'
import { createPixelPlayer, fitScale } from './pixelPlayer.js'

const props = defineProps({
  avatarId: { type: String, required: true },
  state: { type: String, default: 'idle' }, // idle | talk | listen | think
  move: { type: Object, default: null }, // { name, seq } from the interview state; a new seq plays it
  version: { type: [Number, String], default: 0 },
  compact: { type: Boolean, default: false }, // avatar cards: idle only
  fallbackSrc: { type: String, default: '' },
  label: { type: String, default: 'Avatar' }
})

const boxEl = ref(null)
const canvasEl = ref(null)
const ready = ref(false)
let player = null
let spec = null
let observer = null
let motionQuery = null
let lastSeq = null
let alive = true

function reducedMotion() {
  return Boolean(motionQuery && motionQuery.matches)
}

function fit() {
  if (!player || !boxEl.value || !spec) return
  const box = boxEl.value.getBoundingClientRect()
  const ratio = window.devicePixelRatio || 1
  // whole native pixels per device pixel, so every sprite pixel is the same size on screen
  const scale = fitScale(box.width * ratio, box.height * ratio, spec)
  player.resize(scale)
  canvasEl.value.style.width = `${canvasEl.value.width / ratio}px`
  canvasEl.value.style.height = `${canvasEl.value.height / ratio}px`
}

async function load() {
  ready.value = false
  if (player) player.destroy()
  player = null
  try {
    const response = await fetch(api.pixelUrl(props.avatarId, 'json', props.version), { cache: 'no-store' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const loaded = await response.json()
    const image = new Image()
    await new Promise((resolve, reject) => {
      image.onload = resolve
      image.onerror = reject
      image.src = api.pixelUrl(props.avatarId, 'sheet', loaded.built)
    })
    if (!alive) return
    spec = loaded
    player = createPixelPlayer({ canvas: canvasEl.value, spec, sheet: image, reduced: reducedMotion() })
    player.setState(props.compact ? 'idle' : props.state)
    ready.value = true
    fit()
    if (!props.compact && props.move && props.move.name) {
      lastSeq = props.move.seq
      player.play(props.move.name)
    }
  } catch {
    ready.value = false // the fallback image stays up
  }
}

watch(() => props.state, (next) => player && !props.compact && player.setState(next))
watch(
  () => props.move && props.move.seq,
  () => {
    if (!player || props.compact || !props.move || !props.move.name || props.move.seq === lastSeq) return
    lastSeq = props.move.seq
    player.play(props.move.name)
  }
)
watch(() => [props.avatarId, props.version], load)

const onMotion = () => player && player.setReduced(reducedMotion())

onMounted(() => {
  motionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null
  if (motionQuery && motionQuery.addEventListener) motionQuery.addEventListener('change', onMotion)
  if (window.ResizeObserver) {
    observer = new ResizeObserver(fit)
    observer.observe(boxEl.value)
  }
  load()
})

onBeforeUnmount(() => {
  alive = false
  if (player) player.destroy()
  if (observer) observer.disconnect()
  if (motionQuery && motionQuery.removeEventListener) motionQuery.removeEventListener('change', onMotion)
})
</script>

<style scoped>
/* a flat stone panel, one solid fill; the canvas is scaled by whole numbers in pixelPlayer.js */
.pixel {
  position: relative;
  width: 100%;
  height: 100%;
  display: grid;
  place-items: end center;
  background: var(--sf-stage);
  overflow: hidden;
}
.pixel canvas {
  display: block;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
  margin-bottom: 4%;
}
.pixel .fallback { width: 100%; height: 100%; object-fit: contain; image-rendering: pixelated; }
.compact { background: var(--sf-stage); }
.compact canvas { margin-bottom: 0; }
</style>
