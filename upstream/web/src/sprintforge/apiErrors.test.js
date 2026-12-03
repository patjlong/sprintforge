import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SIGNIN_LOST, UNREACHABLE, errorText, isSignInLost } from './apiErrors.js'
import { hashFor, initialView, signInMessage } from './roleChoice.js'

test('errorText: a server that cannot be reached reads as one plain sentence', () => {
  assert.equal(errorText(0, {}), UNREACHABLE)
  assert.equal(errorText(502, {}), UNREACHABLE)
  assert.equal(errorText(503, { error: 'upstream text nobody should read' }), UNREACHABLE)
  assert.equal(errorText(504, {}), UNREACHABLE)
  assert.equal(errorText(500, {}), UNREACHABLE)
  assert.match(UNREACHABLE, /^SprintForge could not be reached\./)
  assert.doesNotMatch(UNREACHABLE, /HTTP|fetch/i)
})

test('errorText: the server\'s own sentence is kept word for word', () => {
  assert.equal(errorText(500, { error: 'The exam could not be saved.' }), 'The exam could not be saved.')
  assert.equal(errorText(400, { error: 'That name is not on the class list.' }), 'That name is not on the class list.')
  assert.equal(errorText(200, { error: 'Finish the active exam first.' }), 'Finish the active exam first.')
  assert.equal(errorText(404, {}), 'The request failed (404).')
  assert.equal(errorText(404, null), 'The request failed (404).')
  assert.equal(errorText(400, { error: 42 }), 'The request failed (400).') // not a sentence: never shown raw
})

test('api.js: readJson uses errorText, and only a failed fetch itself is mapped to UNREACHABLE', async () => {
  const file = await readFile(new URL('./api.js', import.meta.url), 'utf8')
  // the error carries the status (2026-11-24), so a page can tell a refusal (4xx) from a lost reply (5xx, or 0)
  assert.match(file, /throw Object\.assign\(new Error\(errorText\(response\.status, body\)\), \{ status: response\.status \}\)/)
  assert.match(file, /const unreachable = \(\) => \{ throw Object\.assign\(new Error\(UNREACHABLE\), \{ status: 0 \}\) \}/)
  // both recording uploads (answerAudio also passes the exam-expiry abort signal when it has one)
  assert.equal((file.match(/body: blob(, \.\.\.\(signal \? \{ signal \} : \{\}\))? \}\)\.then\(readJson, unreachable\)/g) || []).length, 2)
  assert.match(file, /const get = \(url\) => fetch\(url\)\.then\(readJson, unreachable\)/)
  assert.match(file, /\.then\(readJson, unreachable\)\nconst q = /) // post
  assert.doesNotMatch(file, /`HTTP \$\{response\.status\}`/)
})

// ---- a professor sign-in that ended while the page was open (2026-11-11) ----
test('isSignInLost: only the edge\'s marked answers count', () => {
  assert.equal(isSignInLost(401, { ok: false, error: 'Sign in as Professor first.', signin: true }), true)
  assert.equal(isSignInLost(403, { ok: false, error: 'professor sign-in is not valid for this launch', signin: true }), true)
  assert.equal(isSignInLost(401, { error: 'Sign in as Professor first.' }), false)
  assert.equal(isSignInLost(403, { error: 'That course belongs to another professor.' }), false)
  assert.equal(isSignInLost(200, { signin: true }), false)
  assert.equal(isSignInLost(401, null), false)
  assert.equal(isSignInLost(403, { signin: 'true' }), false) // the flag itself, not something that looks like it
  assert.equal(SIGNIN_LOST, 'Your professor sign-in ended. Sign in again.')
})

test('api.js: a lost sign-in tells the shell before the generic error', async () => {
  const file = await readFile(new URL('./api.js', import.meta.url), 'utf8')
  const read = file.split('async function readJson(response) {')[1].split('\n}\n')[0]
  assert.ok(read.indexOf('isSignInLost(response.status, body)') < read.indexOf('errorText(response.status, body)'))
  assert.match(read, /window\.dispatchEvent\(new CustomEvent\('sf-signin-lost'\)\)/)
  // the refusal's status rides on the error, so StudentView's lostReply never offers 'Send my answer again' for it
  assert.match(read, /throw Object\.assign\(new Error\(SIGNIN_LOST\), \{ status: response\.status \}\)/)
  // a spoken answer for an exam that closed without it carries its code, so the page keeps the recording
  assert.match(read, /body\.code === 'exam_closed'\) throw Object\.assign\(new Error\(errorText\(response\.status, body\)\), \{ code: 'exam_closed', status: response\.status \}\)/)
  assert.ok(read.indexOf("'exam_closed'") < read.indexOf('if (!response.ok || body.error)'))
})

test('the shell puts the sign-in form back when a professor sign-in ends, and only then', async () => {
  const file = await readFile(new URL('./SprintForgeShell.vue', import.meta.url), 'utf8')
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /window\.addEventListener\('sf-signin-lost', onSignInLost\)/)
  assert.match(script, /window\.removeEventListener\('sf-signin-lost', onSignInLost\)/)
  const shell = (hash, mode, box) => {
    const source = script.replace(/^import .*$/gm, '').replace(/import\.meta\.env\.VITE_SF_BOX/g, box ? "'1'" : "'0'")
    const window = { location: { hash } }
    const history = { replaceState: (_a, _b, next) => { window.location.hash = next } }
    const document = { documentElement: { setAttribute() {} } }
    const mocks = { window, history, document, getMode: () => mode, ref: (value) => ({ value }),
      computed: (fn) => ({ get value() { return fn() } }), onMounted() {}, onBeforeUnmount() {}, hashFor, initialView }
    return new Function(...Object.keys(mocks), source + '\nreturn { view, signIn, onSignInLost };')(...Object.values(mocks))
  }
  const professor = shell('#/professor', 'live', true)
  professor.signIn.value = { gate: true, signedIn: true, reason: null, account: { username: 'invented' }, operator: false }
  professor.onSignInLost()
  assert.deepEqual(professor.signIn.value, { gate: true, signedIn: false, reason: 'ended' })
  assert.equal(signInMessage('ended'), 'Your sign-in ended. Sign in again.')
  for (const [hash, mode, box] of [['#/student', 'live', true], ['#/professor', 'demo', true], ['#/professor', 'live', false]]) {
    const other = shell(hash, mode, box)
    const before = other.signIn.value
    other.onSignInLost()
    assert.equal(other.signIn.value, before, `${hash} ${mode} box ${box}`)
  }
})

// A professor types questions in Question banks (kept in memory until Save questions). The server restarts, or 12
// hours pass, and the next request is refused. Professor View used to be unmounted for the sign-in form, so the
// typed text was gone after signing in again. It now stays mounted, hidden, behind the form.
test('a sign-in that ends keeps Professor View mounted, so unsaved edits are still there after signing in again', async () => {
  const file = await readFile(new URL('./SprintForgeShell.vue', import.meta.url), 'utf8')
  const template = file.split('<template>')[1].split('</template>')[0]
  // v-show hides it and keeps the component (and every tab's state) alive; the key changes only for another person
  assert.match(template, /<ProfessorView v-if="signedInNow \|\| keptFor" v-show="signedInNow" :key="viewKey" /)
  assert.doesNotMatch(template, /<ProfessorView v-else/)
  assert.match(template, /<ProfessorSignIn v-else-if="!signIn\.signedIn" :reason="signIn\.reason" :kept="Boolean\(keptFor\)" /)
  const script = file.split('<script setup>')[1].split('</script>')[0]
  const source = script.replace(/^import .*$/gm, '').replace(/import\.meta\.env\.VITE_SF_BOX/g, "'1'")
  const events = []
  let status = { gate: true, signedIn: false, reason: 'missing' }
  let signOutWorks = true
  const window = { location: { hash: '#/professor' }, dispatchEvent: (event) => events.push(event.type) }
  const history = { replaceState: (_a, _b, next) => { window.location.hash = next } }
  const document = { documentElement: { setAttribute() {} } }
  const mocks = { window, history, document, getMode: () => 'live', ref: (value) => ({ value }),
    computed: (fn) => ({ get value() { return fn() } }), onMounted() {}, onBeforeUnmount() {}, hashFor, initialView,
    professorSignIn: async () => status, signOut: async () => signOutWorks, signedInAs: () => null, SIGN_OUT_FAILED: 'failed' }
  const s = new Function(...Object.keys(mocks), source +
    '\nreturn { signIn, onSignInLost, signedIn, leave, checkSignIn, keptFor, viewKey, signedInNow };')(...Object.values(mocks))
  const ada = { username: 'ada', display_name: 'Ada Sample', is_test: false }
  const ben = { username: 'ben', display_name: 'Ben Example', is_test: false }
  s.signedIn({ account: ada, operator: false })
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [true, '', 0])
  assert.deepEqual(events, []) // a first sign-in keeps nothing and restarts nothing

  s.onSignInLost() // the edge refused a request: the form shows, the view stays behind it
  assert.deepEqual(s.signIn.value, { gate: true, signedIn: false, reason: 'ended' })
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [false, 'account:ada', 0])
  s.onSignInLost() // every refused request sends the event: the second one changes nothing
  assert.equal(s.keptFor.value, 'account:ada')
  await s.checkSignIn() // "Check again" while still signed out: the view is still kept
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [false, 'account:ada', 0])
  s.signedIn({ account: ada, operator: false }) // the same professor signs in again
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [true, '', 0]) // the same view: the typed text is still there
  assert.deepEqual(events, ['sf-signin-back']) // the Live tab and the "student started" check start asking again

  s.onSignInLost()
  s.signedIn({ account: ben, operator: false }) // someone else signs in on this browser
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [true, '', 1]) // a new view: never Ada's edits or records
  assert.deepEqual(events, ['sf-signin-back'])

  s.onSignInLost()
  status = { gate: true, signedIn: true, reason: null, account: null, operator: true }
  await s.checkSignIn() // the team's ticket sign-in while Ben's view is kept: also someone else
  assert.deepEqual([s.signedInNow.value, s.keptFor.value, s.viewKey.value], [true, '', 2])

  await s.leave() // Sign out: nothing is kept behind the form
  assert.deepEqual([s.signIn.value.reason, s.signedInNow.value, s.keptFor.value], ['signed_out', false, ''])
  s.onSignInLost() // a late refusal after signing out keeps nothing either
  assert.equal(s.keptFor.value, '')

  const form = await readFile(new URL('./ProfessorSignIn.vue', import.meta.url), 'utf8')
  assert.ok(form.includes('<p v-if="kept" class="why kept">What you were working on is kept on this page. It comes back when the same professor signs in again.</p>'))
  assert.match(form, /kept: \{ type: Boolean, default: false \}/)
  const live = await readFile(new URL('./LiveTab.vue', import.meta.url), 'utf8')
  assert.match(live, /window\.addEventListener\('sf-signin-back', resume\)/)
  assert.match(live, /window\.removeEventListener\('sf-signin-back', resume\)/)
})

test('the professor pages no longer point at the desktop shortcut, and the sign-in form says who resets a password', async () => {
  const banks = await readFile(new URL('./BanksTab.vue', import.meta.url), 'utf8')
  assert.doesNotMatch(banks, /Reopen Professor View from the desktop shortcut/)
  const form = await readFile(new URL('./ProfessorSignIn.vue', import.meta.url), 'utf8')
  assert.ok(form.indexOf('Forgot your password? Ask the SprintForge team to reset it.') < form.indexOf('<details class="other">'))
  const live = await readFile(new URL('./LiveTab.vue', import.meta.url), 'utf8')
  assert.match(live, /window\.addEventListener\('sf-signin-lost', stop\)/)
  assert.match(live, /window\.removeEventListener\('sf-signin-lost', stop\)/)
})
