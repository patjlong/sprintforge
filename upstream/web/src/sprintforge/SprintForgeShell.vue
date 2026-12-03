<!--
  SprintForgeShell.vue: the SprintForge app root. src/main.js mounts it for every URL hash except #/brainstorm.
  It draws the purple header (the SprintForge mark, the fixed role label, the Live switch, the health
  chip and the Dark theme toggle), then StudentView.vue (#/student, the default) or ProfessorView.vue
  (#/professor), then the footer. It imports theme.css once for the whole app.
  Health: in Live mode it polls api.health() (GET /gw/health on the gateway, 127.0.0.1:38100) every 5 s and
  passes the result to LiveSwitch.vue. Demo mode never polls and shows Demo mode instead.
  Reads and writes localStorage sprintforge-theme (with none saved it follows the system setting, then light),
  and sets data-theme on the html element and the page title.
  There is no link to #/brainstorm on purpose (see the comment above the footer).
  2026-11-10: the tester Feedback and Save to USB buttons are gone. The box is reached over SSH now, with no
  USB stick installer, so there is nothing to carry feedback back on.
  2026-11-09 (launcher card, docs/launcher.md): the bare address (no #/student or #/professor) shows RoleChooser.vue
  instead of quietly opening Student. Once a role is chosen the window keeps it. On box builds in Live mode,
  Professor first asks the edge (GET /__sf/prof/status) and shows ProfessorSignIn.vue while the professor cookie
  is missing or from an earlier launch, so a bookmarked Professor page explains how to sign in again.
  2026-11-10 (professor accounts, docs/professor-accounts.md): ProfessorSignIn.vue has a username and password form;
  its signed-in event opens Professor View, which shows who is signed in (signedInAs in roleChoice.js) and a Sign
  out button (POST /prof/logout), after which the sign-in form shows again. A sign out the server did not confirm
  keeps Professor View and shows SIGN_OUT_FAILED instead.
  2026-11-11: a professor request the edge refuses because the sign-in ended (api.js sends the window event
  sf-signin-lost) puts the sign-in form back, with reason "ended", instead of leaving raw errors in every tab.
  Professor View stays mounted behind the form (hidden), so text a professor was typing is still there after the
  same professor signs in again; the window event sf-signin-back then restarts its timers. Anyone else who signs
  in gets a new Professor View, and Sign out keeps nothing.
  2026-11-11 (Create account): on box builds in Live mode the shell asks the edge whether web sign-up is on
  (signUp.js signUpOffered) and passes it to ProfessorSignIn.vue, whose "New here? Create account" link under the
  form opens ProfessorSignUp.vue in its place (the view stays professor, the address stays #/professor, "creating"
  is true). Its "Already have an account? Sign in" link goes back to the form. When the account is made the server
  has already signed this browser in, so the shell opens Professor View for that account. The start page
  (RoleChooser.vue) is about the student and has only a quiet Professor link.
-->
<template>
  <div class="shell">
    <header class="top">
      <div class="mark">
        <img class="forge-lockup" src="./assets/forge-lockup.png" alt="SprintForge" width="170" height="37">
        <span class="mark-tag">AI Oral Examination System Prototype</span>
      </div>
      <div class="center">
        <span class="role-label">{{ roleLabel }}</span>
        <!-- Live switch: off is Demo mode (sample data in this browser), on is Live mode (the local services) -->
        <LiveSwitch v-if="!boxBuild" :health="health" />
      </div>
      <div class="top-right">
        <div class="health" :title="healthTitle">
          <i :class="healthClass"></i>
          <span>{{ healthText }}</span>
        </div>
        <!-- theme toggle: light is the default; the choice is remembered on this browser -->
        <button
          type="button"
          class="theme-toggle"
          :aria-pressed="theme === 'dark' ? 'true' : 'false'"
          :title="theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme'"
          @click="toggleTheme"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.5a6.5 6.5 0 1 0 0 13Z" /><circle cx="8" cy="8" r="6.5" /></svg>
          <span>Dark theme</span>
          <span class="toggle-state" aria-hidden="true">{{ theme === 'dark' ? 'On' : 'Off' }}</span>
        </button>
      </div>
    </header>
    <main class="body">
      <RoleChooser v-if="view === 'chooser'" :box="BOX_BUILD" @choose="choose" />
      <StudentView v-else-if="view === 'student'" />
      <template v-else>
        <ProfessorSignUp v-if="creating && !signedInNow" @signed-in="created" @cancel="closeSignUp" />
        <p v-else-if="signIn === null" class="checking">Checking the professor sign-in...</p>
        <ProfessorSignIn v-else-if="!signIn.signedIn" :reason="signIn.reason" :kept="Boolean(keptFor)" :signup="signUpOn" @retry="checkSignIn" @signed-in="signedIn" @create-account="openSignUp" />
        <!-- not part of the v-if chain above: after a sign-in that ended it stays mounted, hidden by v-show, so
             every tab keeps what the professor typed. The key changes only when someone else signs in. -->
        <ProfessorView v-if="signedInNow || keptFor" v-show="signedInNow" :key="viewKey" :identity="identity" :signing-out="signingOut" :sign-out-error="signOutError" @sign-out="leave" />
      </template>
    </main>
    <!-- No link to the personal brainstorm console here: it answers from private notes and must not be one
         click away during a class demo. It stays reachable by typing #/brainstorm. -->
    <footer class="foot">{{ BOX_BUILD ? 'Runs on the class server with no internet.' : 'Runs on this computer.' }} Nothing is graded automatically; the professor grades.</footer>
    <!-- tester feedback (box contract 10f): box builds only, and only while the box edge has it on -->
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import './theme.css'
import StudentView from './StudentView.vue'
import ProfessorView from './ProfessorView.vue'
import LiveSwitch from './LiveSwitch.vue'
import RoleChooser from './RoleChooser.vue'
import ProfessorSignIn from './ProfessorSignIn.vue'
import ProfessorSignUp from './ProfessorSignUp.vue'
import { signUpOffered } from './signUp.js'
import { hashFor, initialView, professorSignIn, SIGN_OUT_FAILED, signedInAs, signOut } from './roleChoice.js'
import { api } from './api.js'
import { getMode } from './mode.js'

// Box builds (the class server) are always Live: the Live/Demo switch is not shown there (2026-11-10).
const boxBuild = import.meta.env.VITE_SF_BOX === '1'

// Box build (VITE_SF_BOX=1, replaced at build time): only there can the edge turn the Feedback button on
const FEEDBACK_BUILD = import.meta.env.VITE_SF_BOX === '1'
const BOX_BUILD = FEEDBACK_BUILD   // the box edge gates Professor; the laptop's Vite page has no gate
// Demo or Live is fixed for the page's lifetime (switching reloads). Demo never polls the gateway.
const demo = getMode() === 'demo'
const view = ref(initialView(window.location.hash))
// null while checking; {signedIn, reason}. Only box builds in Live mode check: elsewhere there is no gate.
const signIn = ref(BOX_BUILD && !demo ? null : { signedIn: true, reason: null })
const health = ref(null)
let timer = null

// Theme: a saved choice wins; with none saved, follow the system setting; light when neither is known.
// Storage can be missing or blocked (private windows, locked-down lab machines), so every access is guarded.
const THEME_KEY = 'sprintforge-theme'
function savedTheme() {
  try {
    const value = window.localStorage.getItem(THEME_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null
  }
}
const darkQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null
const theme = ref(savedTheme() || (darkQuery && darkQuery.matches ? 'dark' : 'light'))
const applyTheme = () => document.documentElement.setAttribute('data-theme', theme.value)
applyTheme()
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  applyTheme()
  try {
    window.localStorage.setItem(THEME_KEY, theme.value)
  } catch {
    /* not remembered, but the page still switches */
  }
}
function onSystemTheme(event) {
  if (savedTheme()) return
  theme.value = event.matches ? 'dark' : 'light'
  applyTheme()
}

function readHash() {
  // The chooser adopts a role typed into the address; after that a window keeps its role, including Back.
  if (view.value === 'chooser') {
    const typed = initialView(window.location.hash)
    if (typed !== 'chooser') return choose(typed)
    document.title = 'SprintForge'
    return
  }
  const wanted = hashFor(view.value)
  // the role's own sub-address is kept: #/professor/exams (a tab) and #/student?demo=1 (the professor's demo)
  const current = window.location.hash || ''
  if (current !== wanted && !current.startsWith(wanted + '/') && !current.startsWith(wanted + '?')) history.replaceState(null, '', wanted)
  document.title = view.value === 'professor' ? (creating.value ? 'SprintForge - Create account' : 'SprintForge - Professor') : 'SprintForge - Student'
}

function choose(role) {
  creating.value = false
  view.value = role
  history.replaceState(null, '', hashFor(role))
  readHash()
  if (role === 'professor') checkSignIn()
}

// ---- Create account (2026-11-11): the link is on the professor sign-in form, only while the server offers web sign-up ----
const signUpOn = ref(false)
const creating = ref(false) // the sign-up form is shown in place of the sign-in form (the view stays professor)
function openSignUp() {
  creating.value = true
  readHash()
}
function closeSignUp() {
  creating.value = false
  readHash()
}
// the account exists and the edge set its professor cookie: open Professor View as that account, no second form
function created(who) {
  creating.value = false
  readHash()
  signedIn(who)
}

// ---- Professor View is kept, hidden, behind the sign-in form after a sign-in that ended ----
// The tabs hold unsaved work in memory (Question banks keeps typed questions until Save questions). Unmounting the
// view for the form threw that away. keptFor says whose view is still mounted ('' when none is); viewKey is the
// view's key. The same professor signing in again gets the same view back; anyone else gets a new one, so one
// professor's edits and records are never shown to another.
const keptFor = ref('')
const viewKey = ref(0)
const signedInNow = computed(() => Boolean(signIn.value && signIn.value.signedIn))
function whoKey(state) {
  if (!state || !state.signedIn) return ''
  return state.account ? 'account:' + state.account.username : state.operator ? 'operator' : 'open'
}
// every new sign-in state from the server or the form goes through here
function adopt(next) {
  const back = Boolean(next && next.signedIn && keptFor.value)
  const same = back && whoKey(next) === keptFor.value
  if (back && !same) viewKey.value += 1
  if (back) keptFor.value = ''
  signIn.value = next
  // the kept view stopped its timers when the sign-in ended (LiveTab.vue, ProfessorView.vue): they start again
  if (same && typeof window.dispatchEvent === 'function') window.dispatchEvent(new CustomEvent('sf-signin-back'))
}

async function checkSignIn() {
  if (view.value !== 'professor' || !BOX_BUILD || demo) return
  signIn.value = null
  adopt(await professorSignIn())
}

// the sign-in form succeeded: the edge set the professor cookie, so Professor View opens at once
function signedIn(who) {
  signOutError.value = ''
  adopt({ gate: true, signedIn: true, reason: null, account: who.account || null, operator: who.operator === true })
}

// Sign out: the edge clears the cookie. Only a confirmed sign out says "You are signed out"; when the request
// fails the HttpOnly cookie may still be set, so Professor View stays and says so (a shared lab laptop must not
// look signed out while it is not)
const signingOut = ref(false)
const signOutError = ref('')
async function leave() {
  if (signingOut.value) return
  signingOut.value = true
  signOutError.value = ''
  const done = await signOut()
  signingOut.value = false
  if (!done) {
    signOutError.value = SIGN_OUT_FAILED
    return
  }
  keptFor.value = '' // signing out is leaving: nothing stays mounted behind the form
  signIn.value = { gate: true, signedIn: false, reason: 'signed_out' }
}

// The sign-in ended while Professor View was open (SprintForge restarted, 12 hours passed, the account changed):
// api.js saw the edge's answer and sent sf-signin-lost. Same shape as professorSignIn() for "not signed in".
function onSignInLost() {
  if (view.value !== 'professor' || !BOX_BUILD || demo) return
  if (!signedInNow.value) return // already at the form (or checking, or signed out): nothing new to keep
  keptFor.value = whoKey(signIn.value)
  signIn.value = { gate: true, signedIn: false, reason: 'ended' }
}

// who is signed in, for Professor View; null where there is no professor gate (laptop Vite, Demo)
const identity = computed(() => (BOX_BUILD && !demo ? signedInAs(signIn.value) : null))

const roleLabel = computed(() => (view.value === 'chooser' ? 'Choose a role' : view.value === 'professor' ? (creating.value && !signedInNow.value ? 'Create account' : 'Professor') : 'Student'))

async function refreshHealth() {
  try {
    health.value = await api.health()
  } catch {
    health.value = { ok: false }
  }
}

const healthClass = computed(() => {
  if (demo) return 'dot demo'
  if (!health.value) return 'dot'
  if (!health.value.ok) return 'dot bad'
  return health.value.tts_ready && health.value.asr_ready ? 'dot good' : 'dot warm'
})
const healthText = computed(() => {
  if (demo) return 'Demo mode'
  if (!health.value) return 'Checking'
  if (!health.value.ok) return 'Offline'
  return health.value.tts_ready && health.value.asr_ready ? 'Ready' : 'Warming up'
})
const healthTitle = computed(() => {
  if (demo) return 'Sample data in this browser. Nothing is running.'
  const h = health.value
  if (!h || !h.ok) return 'The local gateway is not answering.'
  return `Voice ${h.tts_ready ? 'ready' : 'loading'} (${h.voice || 'default'}), speech recognition ${h.asr_ready ? 'ready' : 'loading'}`
})

onMounted(() => {
  readHash()
  checkSignIn()
  if (BOX_BUILD && !demo) signUpOffered().then((on) => { signUpOn.value = on })
  window.addEventListener('hashchange', readHash)
  window.addEventListener('sf-signin-lost', onSignInLost)
  if (darkQuery && darkQuery.addEventListener) darkQuery.addEventListener('change', onSystemTheme)
  if (!demo) {
    refreshHealth()
    timer = setInterval(refreshHealth, 5000)
  }
})
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', readHash)
  window.removeEventListener('sf-signin-lost', onSignInLost)
  if (darkQuery && darkQuery.removeEventListener) darkQuery.removeEventListener('change', onSystemTheme)
  clearInterval(timer)
})
</script>

<style scoped>
/* The header band: flat JMU purple over a gold rule, like the limestone banding on Showker Hall */
.shell { min-height: 100vh; display: grid; grid-template-rows: auto 1fr auto; }
.top {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: var(--sf-space-md);
  padding: var(--sf-space-sm) var(--sf-space-xl);
  background: var(--sf-band);
  border-bottom: var(--sf-rule-heavy) solid var(--sf-gold);
  color: var(--sf-band-text);
  position: sticky;
  top: 0;
  z-index: var(--sf-z-sticky);
}
.top :focus-visible { outline-color: var(--sf-gold); }
.mark {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  min-width: 0;
  color: var(--sf-band-text);
  text-decoration: none;
  font-family: var(--sf-font-display);
  font-size: 21px;
  font-weight: 400;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}
.forge-lockup { display: block; width: 170px; max-width: 100%; height: auto; }
@media (prefers-reduced-motion: no-preference) {
  .forge-lockup { animation: forge-arrive .55s ease-out both; }
  @keyframes forge-arrive {
    from { opacity: 0; transform: translateY(3px); }
    to { opacity: 1; transform: translateY(0); }
  }
}
.mark-tag {
  margin-left: var(--sf-space-sm);
  padding-left: var(--sf-space-sm);
  border-left: var(--sf-rule) solid var(--sf-band-line);
  color: var(--sf-band-text-2);
  font-family: var(--sf-font);
  font-size: var(--sf-fs-label);
  font-weight: 600;
  letter-spacing: 0.02em;
  text-transform: none;
}
.center { justify-self: center; display: inline-flex; align-items: center; gap: var(--sf-space-sm); min-width: 0; }
.role-label { color: var(--sf-gold); font-weight: 700; }
.top-right { justify-self: end; display: inline-flex; align-items: center; gap: var(--sf-space-md); }
.health { display: inline-flex; align-items: center; gap: var(--sf-space-xs); color: var(--sf-band-text-2); font-size: var(--sf-fs-sm); font-weight: 600; white-space: nowrap; }
.dot { width: 8px; height: 8px; border-radius: 1px; background: var(--sf-band-idle); display: inline-block; }
.dot.good { background: var(--sf-band-ok); }
.dot.warm { background: var(--sf-gold); }
.dot.bad { background: var(--sf-band-bad); }
.dot.demo { background: transparent; box-shadow: inset 0 0 0 1.5px var(--sf-band-text-2); }
.theme-toggle {
  display: inline-flex;
  align-items: center;
  gap: var(--sf-space-xs);
  min-height: 32px;
  padding: 0 var(--sf-space-sm);
  border: var(--sf-rule) solid var(--sf-band-line);
  border-radius: var(--sf-radius);
  background: transparent;
  color: var(--sf-band-text);
  font: inherit;
  font-size: var(--sf-fs-sm);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.theme-toggle:hover { background: var(--sf-band-hover); }
.theme-toggle[aria-pressed="true"] { background: var(--sf-band-hover); border-color: var(--sf-gold); }
.toggle-state { margin-left: 6px; padding: 0 6px; border: 1px solid currentColor; border-radius: 2px; font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; }
.theme-toggle[aria-pressed="true"] .toggle-state { background: var(--sf-gold); color: var(--sf-ink-on-gold); border-color: var(--sf-gold); }
.theme-toggle svg { width: 14px; height: 14px; }
.theme-toggle svg path { fill: currentColor; }
.theme-toggle svg circle { fill: none; stroke: currentColor; stroke-width: 1.5; }
.body { padding: var(--sf-space-xl); }
.checking { max-width: 680px; margin: var(--sf-space-2xl) auto; color: var(--sf-text-2); }
.foot {
  width: min(1240px, calc(100% - 2 * var(--sf-space-xl)));
  margin: 0 auto;
  padding: var(--sf-space-md) 0 var(--sf-space-lg);
  border-top: var(--sf-rule) solid var(--sf-line);
  color: var(--sf-text-3);
  font-size: var(--sf-fs-sm);
}
@media (max-width: 1100px) {
  .mark { font-size: 18px; }
  .mark-tag { flex-basis: 100%; margin: 4px 0 0; padding: 0; border: 0; font-size: 11px; letter-spacing: 0; line-height: 1.4; }
}
@media (max-width: 1080px) {
  /* two rows: the mark and status on top, the role label and the Live switch below */
  .top { grid-template-columns: minmax(0, 1fr) auto; row-gap: var(--sf-space-sm); }
  .center { grid-row: 2; grid-column: 1 / -1; justify-self: start; }
  .top-right { grid-row: 1; grid-column: 2; }
}
@media (max-width: 760px) {
  .top { padding: var(--sf-space-sm) var(--sf-space-md); }
  .top-right { gap: var(--sf-space-sm); }
  .body { padding: var(--sf-space-md); }
  .foot { width: calc(100% - 2 * var(--sf-space-md)); }
}
@media (max-width: 480px) {
  /* the label stays as the button's accessible name; only the icon shows */
  .theme-toggle { padding: 0 var(--sf-space-xs); }
  .theme-toggle span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
}
</style>
