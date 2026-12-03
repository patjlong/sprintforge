<!--
  ProfessorSignUp.vue: the short "Create account" form (2026-11-11, docs/professor-accounts.md). SprintForgeShell.vue
  shows it after "New here? Create account" under the form on the professor sign-in page (ProfessorSignIn.vue), which
  is there only while the server has web sign-up on (signUp.js signUpOffered).
  Three fields: username, password, password again. The form POSTs them to /prof/signup with fetch and the
  X-SprintForge header (signUp.js signUp). The server applies the rules sprintforge prof-add uses and answers in
  plain words (that name is taken, the two passwords are different, a password is 8 to 256 characters, too many
  accounts from this address, the server is full); the form shows that sentence as it is. The passwords stay in
  this component's memory only, and are never stored. On success the server has signed this browser in, and the
  form emits signed-in with {account, operator: false}; the shell opens Professor View, which starts empty: a new
  account owns nothing and sees no other account's records. cancel goes back to the sign-in form.
-->
<template>
  <section class="signup" aria-labelledby="signup-title">
    <h1 id="signup-title">Create a professor account</h1>
    <p class="why">Choose a username and a password. You are signed in as soon as the account is made.</p>

    <form class="form sf-card" novalidate @submit.prevent="submit">
      <label class="sf-field" for="new-username">
        <span>Username</span>
        <input id="new-username" ref="usernameInput" v-model="username" class="sf-input" name="username" type="text" autocomplete="username"
          autocapitalize="off" spellcheck="false" maxlength="32" required :disabled="busy" aria-describedby="new-username-hint" />
        <small id="new-username-hint">{{ USERNAME_HINT }}</small>
      </label>
      <label class="sf-field" for="new-password">
        <span>Password</span>
        <input id="new-password" ref="passwordInput" v-model="password" class="sf-input" name="new-password" type="password"
          autocomplete="new-password" maxlength="256" required :disabled="busy" aria-describedby="new-password-hint" />
        <small id="new-password-hint">{{ PASSWORD_HINT }}</small>
      </label>
      <label class="sf-field" for="new-password-again">
        <span>Password again</span>
        <input id="new-password-again" v-model="again" class="sf-input" name="new-password-again" type="password"
          autocomplete="new-password" maxlength="256" required :disabled="busy" />
      </label>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="form-actions">
        <button type="submit" class="sf-btn primary" :disabled="busy || !username.trim() || !password || !again">
          {{ busy ? 'Creating the account...' : 'Create account' }}
        </button>
        <a class="secondary" href="#/professor" @click.prevent="emit('cancel')">Already have an account? Sign in</a>
      </div>
    </form>

    <p class="hint">Your account starts empty. You see only the courses, exams, question banks, class lists and exam
      sessions you add yourself, and other professors do not see yours. The SprintForge team runs this server and
      can read everything on it.</p>
    <p class="hint">Pick a password you do not use anywhere else. If your browser warns about the server's
      certificate, stop and ask the team to set up the room certificate on this laptop (sfopen room trust) before
      you type a password. If you forget the password, the team can set a new one.</p>
  </section>
</template>

<script setup>
import { nextTick, ref } from 'vue'
import { PASSWORD_HINT, USERNAME_HINT, signUp } from './signUp.js'

const emit = defineEmits(['signed-in', 'cancel'])
const username = ref('')
const password = ref('')
const again = ref('')
const usernameInput = ref(null)
const passwordInput = ref(null)
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value || !username.value.trim() || !password.value || !again.value) return
  busy.value = true
  error.value = ''
  const result = await signUp(username.value.trim(), password.value, again.value)
  busy.value = false
  if (result.ok) {
    password.value = ''                    // never kept once the account exists
    again.value = ''
    emit('signed-in', { account: result.account, operator: false })
    return
  }
  error.value = result.error
  if (result.field === 'password') {       // a password problem: both are typed again, so a typo cannot stay
    password.value = ''
    again.value = ''
  }
  // :disabled="busy" is patched on the next render: focus only after it, or it lands on a disabled field
  await nextTick()
  const target = result.field === 'password' ? passwordInput.value : result.field === 'username' ? usernameInput.value : null
  if (target) target.focus()
}
</script>

<style scoped>
.signup { max-width: 680px; margin: var(--sf-space-2xl) auto; display: grid; gap: var(--sf-space-md); color: var(--sf-text); }
h1 { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h1); font-weight: 400; }
.why { margin: 0; font-weight: 600; }
.form { display: grid; gap: var(--sf-space-md); padding: var(--sf-space-lg); max-width: 460px; }
.form small { color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.4; }
.form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-md); }
.error { margin: 0; color: var(--sf-brick); font-weight: 600; }
.hint { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.5; }
.secondary { color: var(--sf-accent-text); font-weight: 600; }
.secondary:focus-visible { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
@media (max-width: 600px) { .form { padding: var(--sf-space-md); } }
</style>
