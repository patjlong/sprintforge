// signUp.test.js: Create account on the chooser page (signUp.js, RoleChooser.vue, ProfessorSignUp.vue).
//   node --test upstream/web/src/sprintforge/signUp.test.js
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { DIFFERENT, SIGNUP_PATH, signUp, signUpOffered } from './signUp.js'

const reply = (status, body) => {
  const calls = []
  const impl = async (url, init) => {
    calls.push({ url, init })
    return { status, ok: status >= 200 && status < 300, json: async () => body, headers: { get: () => null } }
  }
  impl.calls = calls
  return impl
}
const source = (name) => readFile(new URL(`./${name}`, import.meta.url), 'utf8')

test('the button is offered only when the server says web sign-up is on', async () => {
  assert.equal(await signUpOffered(reply(200, { signed_in: false, reason: 'missing', signup: true })), true)
  assert.equal(await signUpOffered(reply(200, { signed_in: false, reason: 'missing' })), false) // SF_WEB_SIGNUP=0
  assert.equal(await signUpOffered(reply(200, { signed_in: false, signup: 'yes' })), false)
  assert.equal(await signUpOffered(reply(404, null)), false) // the laptop's Vite page: no accounts at all
  assert.equal(await signUpOffered(async () => { throw new Error('down') }), false)
  assert.equal(await signUpOffered(async () => ({ status: 200, json: async () => { throw new Error('html') } })), false)
  const asked = reply(200, { signup: true })
  await signUpOffered(asked)
  assert.equal(asked.calls[0].url, '/__sf/prof/status')
})

test('signUp posts JSON with the X-SprintForge header, and the passwords only in the body', async () => {
  const made = reply(201, { ok: true, created: true, operator: false, account: { username: 'ada.sample', display_name: 'ada.sample', is_test: false, extra: 'x' } })
  const result = await signUp('ada.sample', 'invented example pass', 'invented example pass', made)
  assert.deepEqual(result, { ok: true, account: { username: 'ada.sample', display_name: 'ada.sample', is_test: false }, operator: false })
  const { url, init } = made.calls[0]
  assert.equal(url, SIGNUP_PATH)
  assert.equal(url, '/prof/signup')
  assert.equal(init.method, 'POST')
  assert.equal(init.headers['X-SprintForge'], '1')
  assert.equal(init.headers['Content-Type'], 'application/json')
  assert.deepEqual(JSON.parse(init.body), { username: 'ada.sample', password: 'invented example pass', password_again: 'invented example pass' })
  assert.doesNotMatch(url, /invented/)
})

test('two different passwords are caught before anything is sent', async () => {
  const never = reply(201, { ok: true })
  assert.deepEqual(await signUp('ada', 'invented example pass', 'invented example pasz', never), { ok: false, error: DIFFERENT, field: 'password', retryAfter: 0 })
  assert.equal(never.calls.length, 0)
})

test('the server\'s own sentence is shown for each refusal, with the field to fix', async () => {
  const taken = await signUp('duke', 'invented example pass', 'invented example pass', reply(409, { ok: false, error: 'That name is taken. Choose another username.', taken: true }))
  assert.deepEqual(taken, { ok: false, error: 'That name is taken. Choose another username.', field: 'username', retryAfter: 0 })
  const short = await signUp('ada', 'short', 'short', reply(400, { ok: false, error: 'A password is 8 to 256 characters.' }))
  assert.deepEqual(short, { ok: false, error: 'A password is 8 to 256 characters.', field: 'password', retryAfter: 0 })
  const name = await signUp('two words', 'invented example pass', 'invented example pass', reply(400, { ok: false, error: 'A username is 1 to 32 letters, digits, dots, dashes or underscores, starting with a letter or digit.' }))
  assert.equal(name.field, 'username')
  const full = await signUp('ada', 'invented example pass', 'invented example pass', reply(403, { ok: false, full: true, error: 'This server already has 50 professor accounts, the most it allows, so no new one can be created here. Ask the SprintForge team for an account.' }))
  assert.match(full.error, /already has 50 professor accounts/)
  assert.equal(full.field, '')
  const many = await signUp('ada', 'invented example pass', 'invented example pass', reply(429, { ok: false, retry_after: 3540, error: "This computer's network address already created 5 accounts in the last hour. Try again in 59 minutes, or ask the SprintForge team for an account." }))
  assert.match(many.error, /Try again in 59 minutes/)
  assert.equal(many.retryAfter, 3540)
  const off = await signUp('ada', 'invented example pass', 'invented example pass', reply(403, { ok: false, error: 'Creating an account on this page is turned off on this server. Ask the SprintForge team for an account.' }))
  assert.match(off.error, /turned off/)
  // no answer, or an answer that is not JSON: a plain sentence, never "Failed to fetch"
  const down = await signUp('ada', 'invented example pass', 'invented example pass', async () => { throw new TypeError('Failed to fetch') })
  assert.equal(down.ok, false)
  assert.match(down.error, /did not answer/)
  assert.doesNotMatch(down.error, /fetch/i)
  const html = await signUp('ada', 'invented example pass', 'invented example pass', async () => ({ status: 502, ok: false, json: async () => { throw new Error('html') } }))
  assert.equal(html.error, 'The account could not be created (HTTP 502).')
  // a 201 without an account is not a success
  assert.equal((await signUp('ada', 'invented example pass', 'invented example pass', reply(201, { ok: true }))).ok, false)
})

test('the start page is the Student button with a quiet Professor link; Create account is under the sign-in form', async () => {
  const chooser = await source('RoleChooser.vue')
  const template = chooser.split('<script setup>')[0]
  const student = template.indexOf("emit('choose', 'student')")
  const professor = template.indexOf("emit('choose', 'professor')")
  assert.ok(student > 0 && professor > student, 'Student first, then Professor (also the keyboard order)')
  assert.match(template, /<svg class="student-icon"[^>]*aria-hidden="true"/) // inline icon, hidden from screen readers
  assert.doesNotMatch(template, /<img|url\(|\.png|\.svg/) // no new assets
  assert.ok(template.includes('<span class="student-note">Take your oral exam</span>'))
  assert.match(template, /<button type="button" class="professor" @click="emit\('choose', 'professor'\)">\{\{ box \? 'Professor sign in' : 'Professor' \}\}<\/button>/)
  assert.equal((template.match(/<button/g) || []).length, 2) // Student and Professor only
  assert.doesNotMatch(chooser.split("<script setup>")[0].replace(/<!--[\s\S]*?-->/, ""), /create-account|Create account|signup/i) // the start page has no Create account
  assert.match(chooser, /\.professor \{[^}]*font-size: var\(--sf-fs-sm\);[^}]*\}/s) // small
  assert.match(chooser, /\.student \{[^}]*width: min\(440px, 100%\);/s) // large, and never wider than the page
  assert.doesNotMatch(chooser, /type=["']password["']/i)
  assert.doesNotMatch(chooser, /[\u2013\u2014]/)
  // sign-in page: the link sits right under the form and only shows when the server offers sign-up
  const signIn = await source('ProfessorSignIn.vue')
  const formEnd = signIn.indexOf('</form>')
  const link = signIn.indexOf('<p v-if="signup" class="new-here">New here? <button type="button" class="link" @click="emit(\'create-account\')">Create account</button></p>')
  assert.ok(formEnd > 0 && link > formEnd, 'New here? Create account is under the sign-in form')
  assert.ok(link < signIn.indexOf('Forgot your password?'))
  assert.match(signIn, /signup: \{ type: Boolean, default: false \}/) // hidden unless the shell says the server offers it
  assert.match(signIn, /defineEmits\(\['retry', 'signed-in', 'create-account'\]\)/)
  // sign-up form: a link back to sign-in
  const form = await source('ProfessorSignUp.vue')
  assert.match(form, /@click\.prevent="emit\('cancel'\)">Already have an account\? Sign in<\/a>/)
  const shell = await source('SprintForgeShell.vue')
  assert.match(shell, /<RoleChooser v-if="view === 'chooser'" :box="BOX_BUILD" @choose="choose" \/>/)
  assert.match(shell, /<ProfessorSignUp v-if="creating && !signedInNow" @signed-in="created" @cancel="closeSignUp" \/>/)
  assert.match(shell, /:signup="signUpOn" @retry="checkSignIn" @signed-in="signedIn" @create-account="openSignUp" \/>/)
  assert.match(shell, /if \(BOX_BUILD && !demo\) signUpOffered\(\)/) // never asked on the laptop page or in Demo
})

test('the form has a username and the password twice, and keeps nothing', async () => {
  const form = await source('ProfessorSignUp.vue')
  assert.equal((form.match(/type="password"/g) || []).length, 2)
  assert.equal((form.match(/autocomplete="new-password"/g) || []).length, 2)
  assert.match(form, /autocomplete="username"/)
  for (const id of ['new-username', 'new-password', 'new-password-again']) assert.match(form, new RegExp(`<label[^>]*for="${id}"`))
  assert.match(form, /role="alert"/)
  assert.match(form, />\s*\{\{ busy \? 'Creating the account\.\.\.' : 'Create account' \}\}/)
  for (const name of ['ProfessorSignUp.vue', 'signUp.js']) {
    const text = name === 'signUp.js' ? await source(name) : form
    assert.doesNotMatch(text, /localStorage|sessionStorage|indexedDB|document\.cookie/, name)
    assert.doesNotMatch(text, /token=/i, name)
    assert.doesNotMatch(text, /[\u2013\u2014]/, name)
  }
})
