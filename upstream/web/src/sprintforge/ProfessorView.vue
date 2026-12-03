<!--
  ProfessorView.vue: the professor console (#/professor), mounted by SprintForgeShell.vue. A title block and five
  tabs: Setup (SetupTab.vue), Question banks (BanksTab.vue), Avatars (AvatarsTab.vue), Live (LiveTab.vue) and
  Exams (SessionsTab.vue; it was called Sessions until 2026-11-11, and #/professor/sessions still opens it). Only the open tab is mounted. Each tab loads its data through api.js.
  2026-11-11 (Trello: professor interaction during exam, the notify part): whichever tab is open, a banner above the
  workspace says when a student starts an exam ("NAME started EXAM." with Open Live and Dismiss), and the page title
  starts with "Student started". It asks api.sessions every 5 seconds, rests while the page is hidden, stops when
  the sign-in ends and starts again when the same professor signs back in (the shell keeps this view meanwhile). Exams already running when the page opened are not announced. No sound, and nothing here joins
  or speaks to the student.
  identity (box builds, 2026-11-10, docs/professor-accounts.md): who is signed in, from roleChoice.js signedInAs:
  {name, test, operator}. The head shows it, a "Test account" badge for the public test account, and a Sign out
  button that emits sign-out (the shell POSTs /prof/logout; signingOut and signOutError are its progress and a
  sign out the server did not confirm). null on the laptop page, which has no sign-in.
-->
<template>
  <div class="prof">
    <div class="head">
      <div>
        <p class="sf-eyebrow">Professor</p>
        <h1>Run and review assessments</h1>
      </div>
      <div v-if="identity" class="who" aria-label="Signed in">
        <span class="who-label">Signed in as</span>
        <strong class="who-name">{{ identity.name }}</strong>
        <span v-if="identity.test" class="sf-badge gold" title="A public test sign-in: turn it off before real student data">Test account</span>
        <span v-if="identity.operator" class="sf-badge purple" title="The team's own sign-in: it sees every professor's records">Operator</span>
        <button type="button" class="sf-btn small" :disabled="signingOut" @click="emit('sign-out')">
          {{ signingOut ? 'Signing out...' : 'Sign out' }}
        </button>
        <p v-if="signOutError" class="who-error" role="alert">{{ signOutError }}</p>
      </div>
    </div>
    <!-- the region is always there so a screen reader announces the banner when it appears -->
    <div role="status">
      <div v-if="started.length" class="started">
        <span class="started-text">{{ startedText }}</span>
        <button type="button" class="sf-btn small primary" @click="openLive">Open Live</button>
        <button type="button" class="sf-btn small" @click="dismissStarted">Dismiss</button>
      </div>
    </div>
    <div class="workspace">
      <aside class="workspace-nav"><p class="sf-eyebrow">Assessment workspace</p>      <nav class="tabs" aria-label="Professor sections">
        <button v-for="t in tabs" :key="t.id" :class="{ on: tab === t.id }" :aria-current="tab === t.id ? 'page' : undefined" @click="tab = t.id">{{ t.label }}</button>
      </nav><p class="nav-note">Prepare an exam, then review student recordings.</p></aside>
      <main class="workspace-content">
    <SetupTab v-if="tab === 'setup'" @go="openTab" />
    <BanksTab v-else-if="tab === 'banks'" />
    <AvatarsTab v-else-if="tab === 'avatars'" />
    <LiveTab v-else-if="tab === 'live'" />
    <SessionsTab v-else @go="openTab" />
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from './api.js'
import { newActiveSessions, professorTab, tabFromHash } from './profRules.js'
import SetupTab from './SetupTab.vue'
import BanksTab from './BanksTab.vue'
import AvatarsTab from './AvatarsTab.vue'
import LiveTab from './LiveTab.vue'
import SessionsTab from './SessionsTab.vue'

defineProps({
  identity: { type: Object, default: null },
  signingOut: { type: Boolean, default: false },
  signOutError: { type: String, default: '' }
})
const emit = defineEmits(['sign-out'])
// a tab asks for another tab (Setup with no course yet sends the professor to Question banks)
function openTab(id) {
  const wanted = professorTab(id) // 'sessions' is the Exams tab's old name
  if (wanted) tab.value = wanted
}

const tabs = [
  { id: 'setup', label: 'Setup' },
  { id: 'banks', label: 'Question banks' },
  { id: 'avatars', label: 'Avatars & backgrounds' },
  { id: 'live', label: 'Live' },
  { id: 'exams', label: 'Exams' }
]
// back from the exam report (SessionsTab.vue's RETURN_KEY remembers the place): open on Exams instead of Setup.
// #/professor/exams (or the old #/professor/sessions) opens that tab too; so does an Exit demo back to #/professor/setup.
let returning = false
try { returning = Boolean(window.sessionStorage.getItem('sprintforge-sessions-return')) } catch { /* private window */ }
const tab = ref(returning ? 'exams' : (tabFromHash(window.location.hash) || 'setup'))

// ---- a student started an exam: tell the professor, whichever tab is open ----
// seen holds every session id this page has been told about. The first answer only fills it, so exams that were
// already running when the page opened are not announced. After that, an active session with a new id is a start.
const seen = new Set()
const started = ref([])
let primed = false
let startedTimer = null
let baseTitle = null
const startedText = computed(() => {
  if (started.value.length !== 1) return `${started.value.length} students started an exam.`
  const row = started.value[0]
  return `${row.student_label || 'A student'} started ${row.exam_title || 'an exam'}.`
})
async function checkStarted() {
  try {
    const list = (await api.sessions()).sessions || []
    const fresh = primed ? newActiveSessions(seen, list) : []
    list.forEach((row) => seen.add(row.id))
    primed = true
    if (fresh.length) started.value = [...started.value, ...fresh]
  } catch { /* each tab shows its own errors; this check stays quiet and tries again */ }
}
function stopStartedCheck() {
  clearInterval(startedTimer)
  startedTimer = null
}
function dismissStarted() {
  started.value = []
}
function openLive() {
  tab.value = 'live'
  started.value = []
}
// the browser tab's title says it too, for a professor who is looking at another window
watch(started, (rows) => {
  if (rows.length && baseTitle === null) {
    baseTitle = document.title
    document.title = 'Student started | ' + baseTitle
  } else if (!rows.length && baseTitle !== null) {
    document.title = baseTitle
    baseTitle = null
  }
})
function startStartedCheck() {
  if (startedTimer !== null) return // already asking
  checkStarted()
  startedTimer = setInterval(() => { if (!document.hidden) checkStarted() }, 5000)
}
onMounted(() => {
  startStartedCheck()
  window.addEventListener('sf-signin-lost', stopStartedCheck)
  // the same professor signed in again and the shell kept this view: ask again
  window.addEventListener('sf-signin-back', startStartedCheck)
})
onBeforeUnmount(() => {
  stopStartedCheck()
  window.removeEventListener('sf-signin-lost', stopStartedCheck)
  window.removeEventListener('sf-signin-back', startStartedCheck)
  if (baseTitle !== null) document.title = baseTitle
})
</script>

<style scoped>
.prof { max-width: 1240px; margin: 0 auto; }
/* the title and the tabs share one hairline, like a course line under an inscription */
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: var(--sf-space-md) var(--sf-space-lg);
  margin-bottom: var(--sf-space-lg);
  border-bottom: var(--sf-rule) solid var(--sf-line-strong);
  flex-wrap: wrap;
}
.head > div { padding-bottom: var(--sf-space-md); min-width: 0; }
.head h1 { margin: 0; }
.who { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-xs) var(--sf-space-sm); padding-bottom: var(--sf-space-md); min-width: 0; }
.who-label { color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 600; }
.who-name { color: var(--sf-text); overflow-wrap: anywhere; }
.who-error { flex-basis: 100%; margin: 0; color: var(--sf-brick); font-weight: 600; font-size: var(--sf-fs-sm); }
/* "a student started an exam": one quiet line above the workspace, gold like the other notices */
.started { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-xs) var(--sf-space-sm); margin-bottom: var(--sf-space-lg); padding: var(--sf-space-sm) var(--sf-space-md); border-left: var(--sf-rule-heavy) solid var(--sf-gold); background: var(--sf-note-bg); color: var(--sf-text); }
.started-text { flex: 1 1 240px; min-width: 0; font-weight: 700; overflow-wrap: anywhere; }
.tabs { display: flex; flex-wrap: wrap; gap: 0 var(--sf-space-2xs); margin-bottom: -1px; }
.tabs button {
  border: 0;
  border-bottom: var(--sf-rule-heavy) solid transparent;
  background: transparent;
  color: var(--sf-text-2);
  font: inherit;
  font-weight: 600;
  font-size: var(--sf-fs-ui);
  padding: var(--sf-space-sm) var(--sf-space-md) calc(var(--sf-space-sm) - 2px);
  white-space: nowrap;
  cursor: pointer;
  transition: color var(--sf-dur-fast) var(--sf-ease-out), border-color var(--sf-dur-fast) var(--sf-ease-out), background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.tabs button:hover { color: var(--sf-text); background: var(--sf-surface-2); }
.tabs button.on { color: var(--sf-accent-text); border-bottom-color: var(--sf-accent); background: var(--sf-select); font-weight: 700; }
.tabs button:focus-visible { outline-offset: -2px; }
/* each tab's panel rises in once when it opens */
.prof > section { animation: sf-rise var(--sf-dur-slow) var(--sf-ease-out); }
@media (max-width: 760px) {
  .head { gap: 0; }
  .tabs { width: 100%; }
  .tabs button { padding-inline: var(--sf-space-sm); }
}

.prof { max-width: 1440px; }
.head { border-bottom: 0; margin-bottom: 28px; }
.head h1 { font-size: clamp(28px, 3vw, 40px); }
.workspace { display: grid; grid-template-columns: 210px minmax(0, 1fr); gap: 28px; align-items: start; }
.workspace-nav { position: sticky; top: 110px; background: var(--sf-surface); border: 1px solid var(--sf-line); border-top: 4px solid var(--sf-purple); padding: 20px 12px; }
.workspace-nav .sf-eyebrow { padding: 0 8px; letter-spacing: .06em; }
.tabs { display: grid; gap: 6px; margin: 16px 0; }
.tabs button { text-align: left; white-space: normal; min-height: 48px; padding: 12px 16px; border: 0; border-left: 3px solid transparent; }
.tabs button.on { background: var(--sf-accent); color: var(--sf-accent-ink); border-left-color: var(--sf-gold); }
.nav-note { font-size: 13px; color: var(--sf-text-3); padding: 12px 8px 0; border-top: 1px solid var(--sf-line); line-height: 1.6; }
.workspace-content { min-width: 0; }
@media (max-width: 1000px) { .workspace { grid-template-columns: 1fr; } .workspace-nav { position: static; padding: 8px; } .workspace-nav > p { display: none; } .tabs { display: flex; flex-wrap: wrap; margin: 0; } .tabs button { flex: 1 1 auto; text-align: center; } }
</style>
