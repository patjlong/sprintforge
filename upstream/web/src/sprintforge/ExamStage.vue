<template>
  <!-- The examiner's stage, in layers like a Zoom or Teams call (back to front):
       1. the exam background   2. the examiner avatar   3. the professor's live camera (reserved)   4. labels -->
  <div class="exam-stage" :class="{ 'has-bg': Boolean(background), soft, blended: Boolean(background) && !cutout && !keyed, keyed }">
    <div class="layer bg" aria-hidden="true">
      <transition name="bg-fade">
        <img
          v-if="background"
          :key="background.image_url"
          class="bg-img"
          :src="background.image_url"
          alt=""
          decoding="async"
          draggable="false"
        />
      </transition>
    </div>
    <div class="layer avatar">
      <!-- the avatar keeps its own 3:4 shape, standing at the bottom centre of the wide stage -->
      <div ref="box" class="avatar-box"><slot /></div>
    </div>
    <!-- Reserved for the professor's live face and mic (a later sprint): a person cut out in the browser
         and drawn here sits over the same background, so the professor and the avatar share one room. -->
    <div class="layer live"><slot name="live" /></div>
    <div class="layer overlay"><slot name="overlay" /></div>
  </div>
</template>

<script setup>
// Presentation only. A background is { id, name, image_url } or null (the plain stage colour).
// `cutout`: the avatar draws on a transparent background (pixel, sprite, cut-out puppet), so the picture
// shows all around it. Other avatars (photos, lip-sync video) keep their own backdrop; their edges are
// faded into the exam background so they do not look like a pasted rectangle.
//
// The live examiner video (a <video> in the slot), or a still examiner picture (the professor's photo when only
// his voice plays, the setup preview, an uploaded photo avatar), over a background: when its wall is one flat
// colour (Professor Duke's lavender studio wall), backdropKey.js keys the wall out in the browser and draws him
// onto a canvas beside it, so the room shows all around him (`keyed`). Without a flat wall or WebGL it keeps
// the oval. Cut-out avatars (pixel, sprite, puppet, the Guest examiner) are never keyed.
const KEYABLE = 'video, img.still, img.preview-still'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createKeyer, keySwitch } from './backdropKey.js'

const props = defineProps({
  background: { type: Object, default: null },
  soft: { type: Boolean, default: false }, // blur the background slightly, like a camera's shallow focus
  cutout: { type: Boolean, default: false }
})

const box = ref(null)
const keyed = ref(false)
let keyer = null
let keyedVideo = null
let gaveUpOn = null // the video the keyer gave up on: not retried until the background changes
let observer = null

function stopKey() {
  if (keyer) keyer.stop()
  keyer = null
  keyedVideo = null
  keyed.value = false
}

function syncKey() {
  const video = box.value && box.value.querySelector(KEYABLE)
  const allowed = keySwitch(typeof window === 'undefined' ? null : window.location, props.background)
  const wanted = Boolean(props.background) && !props.cutout && allowed && video
  if (!wanted || video !== keyedVideo) stopKey()
  if (!wanted || keyer || video === gaveUpOn || typeof window === 'undefined' || !window.WebGLRenderingContext) return
  keyedVideo = video
  keyer = createKeyer(video, {
    onReady: () => { if (keyedVideo === video) keyed.value = true },
    onGiveUp: () => { if (keyedVideo === video) { keyer = null; keyed.value = false; gaveUpOn = video } }
  })
}

onMounted(() => {
  syncKey()
  // the video appears once the examiner connects (and goes if the exam falls back to the voice only)
  if (box.value && typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver((records) => {
      if (records.some((r) => r.type === 'attributes')) gaveUpOn = null // a new picture: worth another look
      syncKey()
    })
    observer.observe(box.value, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'] })
  }
})
watch(() => [props.background && props.background.image_url, props.background && props.background.key, props.cutout],
  () => { gaveUpOn = null; syncKey() })
onBeforeUnmount(() => {
  if (observer) observer.disconnect()
  stopKey()
})
</script>

<style scoped>
.exam-stage {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: var(--sf-stage);
  isolation: isolate;
}
.layer { position: absolute; inset: 0; }
.layer.live, .layer.overlay { pointer-events: none; }
.layer.overlay > * { pointer-events: auto; }

/* 1. background: covers the stage, fades in once loaded, never stretches */
.bg-img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  user-select: none;
  transition: filter var(--sf-dur-slow, 400ms) var(--sf-ease-out, ease-out), transform var(--sf-dur-slow, 400ms) var(--sf-ease-out, ease-out);
}
/* soft focus: blurred a little and scaled so the blurred edge never shows */
.soft .bg-img { filter: blur(7px) saturate(0.95); transform: scale(1.06); }
/* a gentle floor shade grounds the examiner in the room */
.has-bg .layer.bg::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(to top, rgba(0, 0, 0, 0.22), rgba(0, 0, 0, 0) 38%);
  pointer-events: none;
}
.bg-fade-enter-active, .bg-fade-leave-active { transition: opacity 450ms var(--sf-ease-out, ease-out); }
.bg-fade-enter-from, .bg-fade-leave-to { opacity: 0; }
.bg-fade-leave-active { position: absolute; inset: 0; }

/* 2. avatar: full stage height, its own 3:4 width, centred at the bottom */
.layer.avatar { display: flex; justify-content: center; align-items: flex-end; }
.avatar-box { position: relative; height: 100%; aspect-ratio: 3 / 4; max-width: 100%; }
/* the avatar components paint the plain stage colour; over a picture they must be see-through */
.has-bg .avatar-box :deep(.pixel),
.has-bg .avatar-box :deep(.puppet),
.has-bg .avatar-box :deep(.sprite) { background: transparent; }
/* avatars with their own backdrop: fade the sides and top into the room, keep the bottom solid */
.blended .avatar-box {
  -webkit-mask-image: radial-gradient(ellipse 58% 92% at 50% 100%, #000 72%, transparent 100%);
  mask-image: radial-gradient(ellipse 58% 92% at 50% 100%, #000 72%, transparent 100%);
}
/* a keyed live examiner: the room shows all round him; only the far left and right fade, where his shoulders
   meet the side of his picture. A crisp room behind a camera-focused person looks pasted, so unless the
   professor chose soft focus the room gets a lighter blur than soft focus. */
.keyed .avatar-box {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 7%, #000 93%, transparent 100%);
  mask-image: linear-gradient(to right, transparent 0, #000 7%, #000 93%, transparent 100%);
}
.keyed:not(.soft) .bg-img { filter: blur(3px); transform: scale(1.03); }
/* cut-out avatars stand on a soft floor shadow so they sit in the room rather than float.
   A fixed gradient, not a CSS filter: nothing is re-filtered while the avatar animates (CPU laptops). */
.has-bg:not(.blended):not(.keyed) .avatar-box::before {
  content: "";
  position: absolute;
  left: 8%;
  right: 8%;
  bottom: -4%;
  height: 14%;
  background: radial-gradient(ellipse at 50% 50%, rgba(0, 0, 0, 0.32), rgba(0, 0, 0, 0) 70%);
  pointer-events: none;
}
@media (prefers-reduced-motion: reduce) {
  .bg-img, .bg-fade-enter-active, .bg-fade-leave-active { transition: none; }
}
</style>

<style>
/* backdropKey.js: the keyed canvas sits on the hidden video, in the same box (the video's parent is transformed,
   so it is the containing block). Not scoped: both elements are rendered by the slot's owner. */
video.sf-key-source, img.sf-key-source { opacity: 0; }
canvas.sf-key-canvas { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; pointer-events: none; }
</style>
