<!--
  LiveTab.vue: the professor's Live tab. Used by ProfessorView.vue. Every 5 s (not while the tab is hidden) it
  reads api.sessions, picks the exam that is running now, else the latest session, which may be one that was left
  open (pickLive in profRules.js; older left-open exams are only counted, in one line), then reads it with
  api.session (GET /gw/interview/sessions and /gw/interview/session in Live) and shows it with TranscriptView.vue. It says which of the three it is showing. An exam left open with
  no activity for 15 minutes can be ended here (api.endByProfessor: recordings and transcript are kept).
-->
<template>
  <section class="sf-card pad">
    <div class="live-note" role="note">
      <span class="sf-badge gold">Live</span>
      <span>Shows the exam running now. Updates every few seconds.</span>
    </div>
    <p v-if="live && state === 'finished'" class="live-state" role="status">No exam is running. Showing the latest finished session.</p>
    <p v-else-if="live && state === 'left_open'" class="live-state" role="status">
      This exam was left open. No activity for {{ idleText(idle) }}.
      <button class="sf-btn small" :disabled="ending" @click="endExam">End exam</button>
    </p>
    <p v-if="others" class="live-others" role="note">
      {{ others === 1 ? '1 older exam was' : `${others} older exams were` }} left open. You can end {{ others === 1 ? 'it' : 'them' }} on the Exams tab.
    </p>
    <div v-if="live" class="live-head">
      <div>
        <h2>{{ live.student_label }} · {{ (live.exam && live.exam.title) || live.bank.title }}</h2>
        <p class="sf-muted">
          {{ (live.course && live.course.title) || 'No course' }} · started {{ fmtDate(live.created) }} ·
          question {{ Math.min(live.cursor + 1, live.question_ids.length) }} of {{ live.question_ids.length }}
          <template v-if="lastActivity"> · Last activity {{ lastActivity }}</template>
        </p>
      </div>
      <span class="sf-badge" :class="state === 'finished' ? '' : 'gold'">{{ { running: 'In progress', left_open: 'Left open', finished: 'Finished' }[state] }}</span>
    </div>
    <p v-else class="sf-muted">No sessions yet. Open the student view and press Begin.</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <TranscriptView v-if="live" :session="live" />
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, fmtDate } from './api.js'
import { idleMinutes, idleText, liveState, olderLeftOpen, pickLive, serverNowMs } from './profRules.js'
import TranscriptView from './TranscriptView.vue'

const live = ref(null)
const state = ref('finished') // running | left_open | finished: what the session on screen is
const idle = ref(0)
const others = ref(0) // older sessions that were left open and are not the one on screen
const error = ref('')
const ending = ref(false)
let timer = null

const lastActivity = computed(() => {
  const at = live.value && live.value.updated ? new Date(live.value.updated) : null
  return at && !Number.isNaN(at.getTime()) ? at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''
})

async function refresh() {
  try {
    const answer = await api.sessions()
    const list = answer.sessions
    const now = serverNowMs(answer, Date.now())
    const target = pickLive(list, now)
    live.value = target ? await api.session(target.id) : null
    state.value = liveState(target, now)
    idle.value = target ? idleMinutes(target, now) : 0
    others.value = olderLeftOpen(list, now, target && target.id).length
    error.value = ''
  } catch (e) {
    error.value = e.message || 'Could not load live sessions. Try again.'
  }
}

// a tab nobody is looking at does not keep asking the server
function tick() {
  if (!document.hidden) refresh()
}

async function endExam() {
  if (ending.value || !live.value) return
  if (!window.confirm('End this exam now? The student cannot continue it. Recordings and transcript are kept.')) return
  ending.value = true
  try {
    await api.endByProfessor(live.value.id)
    await refresh()
  } catch (e) {
    error.value = e.message
  } finally {
    ending.value = false
  }
}

// the professor sign-in ended (api.js sends this once): stop asking, the shell shows the sign-in form
const stop = () => clearInterval(timer)
// the same professor signed in again and the shell kept this tab: read now and ask again every 5 s
const resume = () => {
  clearInterval(timer)
  refresh()
  timer = setInterval(tick, 5000)
}

onMounted(() => {
  refresh()
  timer = setInterval(tick, 5000)
  window.addEventListener('sf-signin-lost', stop)
  window.addEventListener('sf-signin-back', resume)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  window.removeEventListener('sf-signin-lost', stop)
  window.removeEventListener('sf-signin-back', resume)
})
</script>

<style scoped>
.pad { padding: var(--sf-space-lg); }
/* what this tab shows, in one quiet line */
.live-note { display: flex; gap: var(--sf-space-sm); align-items: center; flex-wrap: wrap; padding: var(--sf-space-sm) var(--sf-space-md); margin-bottom: var(--sf-space-lg); border-radius: var(--sf-radius-sm); border: var(--sf-rule) dashed var(--sf-note-line); background: var(--sf-note-bg); color: var(--sf-text); font-size: var(--sf-fs-ui); }
.live-note > span:last-child { flex: 1 1 260px; min-width: 0; }
.live-others { margin: 0 0 var(--sf-space-md); color: var(--sf-text-2); font-size: var(--sf-fs-ui); }
.live-state { display: flex; flex-wrap: wrap; gap: var(--sf-space-sm); align-items: center; margin: 0 0 var(--sf-space-md); font-weight: 600; }
.live-head { display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: var(--sf-space-md); margin-bottom: var(--sf-space-md); padding-bottom: var(--sf-space-md); border-bottom: var(--sf-rule) solid var(--sf-line); }
.live-head > div { min-width: 0; }
.live-head h2 { margin: 0; }
.live-head p { margin: var(--sf-space-2xs) 0 0; font-variant-numeric: tabular-nums; }
.error { color: var(--sf-brick); font-weight: 600; }
@media (max-width: 600px) { .pad { padding: var(--sf-space-md); } }
</style>
