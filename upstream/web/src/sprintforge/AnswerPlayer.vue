<template>
  <div class="answer-player">
    <audio ref="audio" @loadedmetadata="duration = audio.duration" @timeupdate="position = audio.currentTime" @play="playing = true" @pause="playing = false" @ended="playing = false" @error="error = 'Recording unavailable.'"></audio>
    <div class="player-top">
      <button class="play" :disabled="!ready" :aria-label="playing ? 'Pause answer recording' : 'Play answer recording'" @click="toggle">{{ playing ? 'Ⅱ' : '▶' }}</button>
      <svg class="waveform" viewBox="0 0 240 40" preserveAspectRatio="none" aria-hidden="true">
        <line v-for="(peak, i) in recording.waveform" :key="i" :x1="i * 5 + 2" :x2="i * 5 + 2" :y1="20 - Math.max(2, peak * 18)" :y2="20 + Math.max(2, peak * 18)" :class="i / 48 <= progress ? 'played' : ''" />
      </svg>
    </div>
    <input type="range" min="0" :max="duration || 0" step="0.1" :value="position" :disabled="!ready" aria-label="Seek within answer recording" @input="seek" />
    <div class="times"><span>{{ time(position) }}</span><span>{{ time(duration) }}</span></div>
    <p v-if="error" role="alert">{{ error }}</p><span v-else-if="!ready" class="loading">Loading recording…</span>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
const props = defineProps({ sessionId: { type: String, required: true }, recording: { type: Object, required: true } })
const audio = ref(null)
const playing = ref(false)
const ready = ref(false)
const error = ref('')
const duration = ref(props.recording.duration || 0)
const position = ref(0)
const progress = computed(() => duration.value ? position.value / duration.value : 0)
const abort = new AbortController()
let url = null
function time(value) { const seconds = Math.floor(Number.isFinite(value) ? value : 0); return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` }
function seek(event) { audio.value.currentTime = Number(event.target.value); position.value = audio.value.currentTime }
function pauseOther(event) { if (event.detail !== audio.value) audio.value?.pause() }
async function toggle() {
  if (playing.value) audio.value.pause()
  else {
    window.dispatchEvent(new CustomEvent('sprintforge-answer-play', { detail: audio.value }))
    try { await audio.value.play() } catch { error.value = 'Playback could not start. Try again.' }
  }
}
onMounted(async () => {
  window.addEventListener('sprintforge-answer-play', pauseOther)
  try {
    const response = await fetch(`/gw/interview/recording?session_id=${encodeURIComponent(props.sessionId)}&recording_id=${encodeURIComponent(props.recording.id)}`, { signal: abort.signal })
    if (!response.ok) throw new Error()
    const blob = await response.blob()
    if (abort.signal.aborted) return
    url = URL.createObjectURL(blob)
    audio.value.src = url
    ready.value = true
  } catch (e) { if (e.name !== 'AbortError') error.value = 'Recording unavailable.' }
})
onBeforeUnmount(() => { abort.abort(); audio.value?.pause(); window.removeEventListener('sprintforge-answer-play', pauseOther); if (url) URL.revokeObjectURL(url) })
</script>

<style scoped>
.answer-player { margin-top: 14px; padding: 12px; background: var(--sf-surface); border: 1px solid var(--sf-line); border-radius: 8px; max-width: 420px; }
.player-top { display: flex; align-items: center; gap: 12px; }
.play { background: var(--sf-accent); color: var(--sf-accent-ink); border: 0; border-radius: 50%; width: 34px; height: 34px; flex-shrink: 0; cursor: pointer; }
.play:hover:not(:disabled) { background: var(--sf-accent-hover); }
.play:disabled { opacity: .5; cursor: wait; }
.waveform { width: 100%; height: 36px; }
.waveform line { stroke: var(--sf-gold); stroke-width: 2.5; stroke-linecap: round; opacity: .6; }
.waveform line.played { stroke: var(--sf-accent); opacity: 1; }
input { width: 100%; margin: 10px 0 2px; accent-color: var(--sf-accent); }
.times { display: flex; justify-content: space-between; font-size: 12px; color: var(--sf-text-3); font-variant-numeric: tabular-nums; }
.loading, p { font-size: 12px; }
</style>
