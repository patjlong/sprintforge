<!--
  ProfessorSignIn.vue: the "Sign in as Professor" step a box build shows instead of ProfessorView.vue while this
  browser has no valid professor cookie (launcher card, 2026-11-09; professor accounts, 2026-11-10; see
  docs/launcher.md and docs/professor-accounts.md). reason comes from the edge's GET /__sf/prof/status: "missing"
  (never signed in), "stale" (SprintForge restarted, the password changed or the account was turned off),
  "unavailable" (the server cannot read its accounts) or "signed_out" (after Sign out). The shell passes "ended"
  when a request was refused while Professor View was open (the sign-in ran out or SprintForge restarted), and
  kept true when that Professor View is still mounted behind this form with the professor's unsaved work.
  The form POSTs {username, password} to /prof/login with fetch and the X-SprintForge header (roleChoice.js
  signIn); the password stays in this component's memory only until the answer, and is never stored. On success
  it emits signed-in with {account, operator}, and the shell opens Professor View. A refused sign-in with the
  test account's name (Duke) adds one line: the account is off until the team runs prof-enable Duke. The launcher, box shortcut and
  one-time ticket stay underneath as "Other ways to sign in"; retry checks the sign-in again after one of those.
-->
<template>
  <section class="signin" aria-labelledby="signin-title">
    <h1 id="signin-title">Sign in as Professor</h1>
    <p class="why">{{ message }}</p>
    <p v-if="kept" class="why kept">What you were working on is kept on this page. It comes back when the same professor signs in again.</p>

    <form class="form sf-card" novalidate @submit.prevent="submit">
      <label class="sf-field" for="prof-username">
        <span>Username</span>
        <input id="prof-username" v-model="username" class="sf-input" name="username" type="text" autocomplete="username"
          autocapitalize="off" spellcheck="false" maxlength="32" required :disabled="busy" />
      </label>
      <label class="sf-field" for="prof-password">
        <span>Password</span>
        <input id="prof-password" ref="passwordInput" v-model="password" class="sf-input" name="password" type="password"
          autocomplete="current-password" maxlength="256" required :disabled="busy" />
      </label>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="testHint" class="hint" role="status">{{ testHint }}</p>
      <div class="form-actions">
        <button type="submit" class="sf-btn primary" :disabled="busy || waiting > 0 || !username.trim() || !password">
          {{ busy ? 'Signing in...' : waiting > 0 ? `Wait ${waiting} s` : 'Sign in' }}
        </button>
        <span class="sf-muted small" aria-live="polite">{{ busy ? 'Checking your password.' : '' }}</span>
      </div>
      <p class="hint">Use the professor username and password the SprintForge team gave you. If your browser warns
        about the server's certificate, stop and ask the team to set up the room certificate on this laptop
        (sfopen room trust) before you type a password.</p>
    </form>

    <!-- 2026-11-11: Create account lives here, under the form, only while the server has web sign-up on -->
    <p v-if="signup" class="new-here">New here? <button type="button" class="link" @click="emit('create-account')">Create account</button></p>

    <p class="hint">Forgot your password? Ask the SprintForge team to reset it.</p>
    <details class="other">
      <summary>Other ways to sign in</summary>
      <ol>
        <li>On a laptop: open the <strong>{{ shortcut }}</strong> desktop shortcut. It signs this browser in once
          with a one-time ticket and opens Professor View.</li>
        <li>On the server's own desktop: open the <strong>SprintForge Professor</strong> shortcut.</li>
        <li>With an SSH login to the server: run <code>~/.local/bin/sprintforge prof-ticket</code>, then within
          60 seconds paste the line it prints into the <a href="/prof/ticket">one-time sign-in form</a>.</li>
      </ol>
      <p class="hint">These three are team (operator) sign-ins: they see every professor's records.</p>
    </details>
    <p class="hint">Bookmark the chooser page, not this page: a sign-in lasts until SprintForge restarts, for 12 hours at most.</p>
    <div class="actions">
      <button type="button" class="sf-btn" @click="emit('retry')">Check again</button>
      <a class="secondary" href="#/" @click.prevent="toChooser">Back to the chooser</a>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { ROOM_PROFESSOR_SHORTCUT, signIn, signInMessage, testAccountHint, tooManyMessage } from './roleChoice.js'

// kept: Professor View is still mounted behind this form (SprintForgeShell.vue), with whatever was being typed
// signup: the server has web sign-up on (signUp.js signUpOffered), so "New here? Create account" shows under the form
const props = defineProps({ reason: { type: String, default: 'missing' }, kept: { type: Boolean, default: false }, signup: { type: Boolean, default: false } })
const emit = defineEmits(['retry', 'signed-in', 'create-account'])
const shortcut = ROOM_PROFESSOR_SHORTCUT
const message = computed(() => signInMessage(props.reason))

const username = ref('')
const password = ref('')
const passwordInput = ref(null)
const busy = ref(false)
const error = ref('')
const testHint = ref('') // why the test account may be refused (roleChoice.js testAccountHint); '' for any other name
const waiting = ref(0)
let timer = null

// counting: the too-many-tries text counts down with the button; the server's "busy" text stays as it is
function countDown(seconds, counting) {
  clearInterval(timer)
  waiting.value = seconds
  timer = setInterval(() => {
    waiting.value = Math.max(0, waiting.value - 1)
    if (counting) error.value = waiting.value > 0 ? tooManyMessage(waiting.value) : ''
    if (waiting.value === 0) clearInterval(timer)
  }, 1000)
}

async function submit() {
  if (busy.value || waiting.value > 0 || !username.value.trim() || !password.value) return
  busy.value = true
  error.value = ''
  testHint.value = ''
  const result = await signIn(username.value.trim(), password.value)
  busy.value = false
  password.value = ''                      // never kept after the answer, right or wrong
  if (result.ok) {
    emit('signed-in', { account: result.account, operator: result.operator })
    return
  }
  error.value = result.error
  testHint.value = testAccountHint(username.value, result)
  if (result.retryAfter > 0) countDown(result.retryAfter, !result.busy)
  // :disabled="busy" is patched on the next render: focus only after it, or it lands on a disabled field
  await nextTick()
  if (passwordInput.value) passwordInput.value.focus()
}

function toChooser() {
  // a fresh page load at the bare address: the chooser, and no role kept in this window
  window.location.assign(window.location.pathname + window.location.search)
}

onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.signin { max-width: 680px; margin: var(--sf-space-2xl) auto; display: grid; gap: var(--sf-space-md); color: var(--sf-text); }
h1 { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h1); font-weight: 400; }
.why { margin: 0; font-weight: 600; }
.form { display: grid; gap: var(--sf-space-md); padding: var(--sf-space-lg); max-width: 460px; }
.form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-md); }
.small { font-size: var(--sf-fs-sm); }
.error { margin: 0; color: var(--sf-brick); font-weight: 600; }
.other { border-top: var(--sf-rule) solid var(--sf-line); padding-top: var(--sf-space-sm); }
.other summary { cursor: pointer; font-weight: 600; color: var(--sf-accent-text); }
.other summary:focus-visible { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
ol { margin: var(--sf-space-sm) 0 0; padding-left: 1.25em; display: grid; gap: var(--sf-space-xs); line-height: 1.5; }
.hint { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.5; }
.other .hint { margin-top: var(--sf-space-xs); }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-md); }
.secondary { color: var(--sf-accent-text); font-weight: 600; }
.new-here { margin: 0; color: var(--sf-text-2); }
.link { padding: 0; border: 0; background: transparent; color: var(--sf-accent-text); font: inherit; font-weight: 600; text-decoration: underline; cursor: pointer; }
.link:focus-visible { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
@media (max-width: 600px) { .form { padding: var(--sf-space-md); } }
</style>
