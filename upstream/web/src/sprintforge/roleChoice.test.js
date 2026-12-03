import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { hashFor, initialView, professorSignIn, signedInAs, signIn, SIGN_OUT_FAILED, signInMessage, signOut, testAccountHint, tooManyMessage } from './roleChoice.js'

test('the bare address opens the chooser; role hashes open that role', () => {
  assert.equal(initialView(''), 'chooser')
  assert.equal(initialView('#/'), 'chooser')
  assert.equal(initialView('#/brainstormx'), 'chooser')
  assert.equal(initialView('#/student'), 'student')
  assert.equal(initialView('#/student?mode=live'), 'student')
  assert.equal(initialView('#/professor'), 'professor')
  assert.equal(initialView('#/professorx'), 'chooser')
  assert.equal(initialView(undefined), 'chooser')
  assert.equal(hashFor('student'), '#/student')
  assert.equal(hashFor('chooser'), null)
})

const answer = (status, body) => async () => ({ status, json: async () => body })

test('professor sign-in status: box edge, laptop page and failures', async () => {
  assert.deepEqual(await professorSignIn(answer(200, { signed_in: true, reason: null })), { gate: true, signedIn: true, reason: null, account: null, operator: false })
  assert.deepEqual(await professorSignIn(answer(200, { signed_in: false, reason: 'stale' })), { gate: true, signedIn: false, reason: 'stale' })
  assert.deepEqual(await professorSignIn(answer(200, { signed_in: false, reason: 'missing' })), { gate: true, signedIn: false, reason: 'missing' })
  assert.deepEqual(await professorSignIn(answer(404, null)), { gate: false, signedIn: true, reason: null })
  assert.equal((await professorSignIn(async () => { throw new Error('down') })).signedIn, false)
  assert.equal((await professorSignIn(async () => ({ status: 200, json: async () => { throw new Error('html') } }))).signedIn, false)
  assert.match(signInMessage('stale'), /restarted/)
})

test('the chooser and sign-in step never hold a token link; only the sign-in form has a password field', async () => {
  for (const name of ['RoleChooser.vue', 'ProfessorSignIn.vue', 'roleChoice.js', 'SprintForgeShell.vue', 'ProfessorView.vue']) {
    const source = await readFile(new URL(`./${name}`, import.meta.url), 'utf8')
    assert.doesNotMatch(source, /token=/i, name)
    assert.doesNotMatch(source, /\/prof\?/, name)
    if (name !== 'ProfessorSignIn.vue') assert.doesNotMatch(source, /type=["']password["']/i, name)
    // the password is never written to browser storage
    if (['ProfessorSignIn.vue', 'roleChoice.js'].includes(name)) assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB/, name)
  }
  // professor accounts (2026-11-10): the one password field, labelled, with the browser's sign-in hints
  const form = await readFile(new URL('./ProfessorSignIn.vue', import.meta.url), 'utf8')
  assert.equal((form.match(/type="password"/g) || []).length, 1)
  assert.match(form, /autocomplete="current-password"/)
  assert.match(form, /autocomplete="username"/)
  assert.match(form, /<label[^>]*for="prof-password"/)
  assert.match(form, /Other ways to sign in/)
})

const reply = (status, body, headers = {}) => {
  const calls = []
  const impl = async (url, init) => {
    calls.push({ url, init })
    return { status, ok: status >= 200 && status < 300, json: async () => body, headers: { get: (name) => headers[name] ?? null } }
  }
  impl.calls = calls
  return impl
}

test('signIn posts JSON with the X-SprintForge header, and the password only in the body', async () => {
  const ok = reply(200, { ok: true, account: { username: 'Duke', display_name: 'Professor Duke (test account)', is_test: true, extra: 'x' }, operator: false })
  const result = await signIn('Duke', 'example-pass', ok)
  assert.deepEqual(result, { ok: true, account: { username: 'Duke', display_name: 'Professor Duke (test account)', is_test: true }, operator: false })
  const [{ url, init }] = ok.calls
  assert.equal(url, '/prof/login')
  assert.equal(init.method, 'POST')
  assert.equal(init.headers['X-SprintForge'], '1')
  assert.equal(init.headers['Content-Type'], 'application/json')
  assert.deepEqual(JSON.parse(init.body), { username: 'Duke', password: 'example-pass' })
  assert.doesNotMatch(url, /pass/)
})

test('signIn failures: wrong password, too many tries, server trouble, no answer', async () => {
  assert.deepEqual(await signIn('a', 'b', reply(401, { ok: false, error: 'Wrong username or password.' })),
    { ok: false, error: 'Wrong username or password.', retryAfter: 0, busy: false })
  const many = await signIn('a', 'b', reply(429, { ok: false, retry_after: 30 }, { 'Retry-After': '30' }))
  assert.equal(many.retryAfter, 30)
  assert.match(many.error, /Wait 30 seconds/)
  assert.equal((await signIn('a', 'b', reply(429, null, { 'Retry-After': '7' }))).retryAfter, 7)
  // the edge's "busy" 429 keeps its own text, not the too-many-tries one
  const busy = await signIn('a', 'b', reply(429, { ok: false, busy: true, retry_after: 2, error: 'The server is busy signing others in. Try again in a moment.' }, { 'Retry-After': '2' }))
  assert.deepEqual(busy, { ok: false, error: 'The server is busy signing others in. Try again in a moment.', retryAfter: 2, busy: true })
  assert.equal(many.busy, false)
  assert.match((await signIn('a', 'b', reply(503, { ok: false, error: 'Professor sign-in is unavailable' }))).error, /unavailable/)
  const down = await signIn('a', 'b', async () => { throw new Error('offline') })
  assert.equal(down.ok, false)
  assert.match(down.error, /did not answer/)
  assert.equal(tooManyMessage(1), 'Too many sign-in attempts. Wait 1 second, then try again.')
})

test('a refused sign-in as the test account says that Duke is off until prof-enable Duke', async () => {
  // Duke is on by default (owner's decision, 2026-11-11); a turned-off Duke answers like a wrong password
  const refused = await signIn('Duke', 'example-pass', reply(401, { ok: false, error: 'Wrong username or password.' }))
  const hint = testAccountHint('Duke', refused)
  assert.match(hint, /^Duke is the test account\. Check the password first/)
  assert.match(hint, /~\/\.local\/bin\/sprintforge prof-enable Duke/)
  assert.match(hint, /If the team turned the account off/) // Duke is on by default; off only when the team chose that
  assert.equal(testAccountHint(' duke ', refused), hint) // usernames ignore case, and the form trims
  assert.equal(testAccountHint('DUKE', refused), hint)
  // tried too often while it was off: the same line next to the wait
  const many = await signIn('Duke', 'example-pass', reply(429, { ok: false, retry_after: 30 }, { 'Retry-After': '30' }))
  assert.equal(testAccountHint('Duke', many), hint)
  // never for another name, a success, a busy server or server trouble
  assert.equal(testAccountHint('ada', refused), '')
  assert.equal(testAccountHint('duke2', refused), '')
  assert.equal(testAccountHint('', refused), '')
  assert.equal(testAccountHint('Duke', { ok: true, account: null, operator: false }), '')
  assert.equal(testAccountHint('Duke', { ok: false, error: 'The server is busy signing others in. Try again in a moment.', retryAfter: 2, busy: true }), '')
  assert.equal(testAccountHint('Duke', await signIn('Duke', 'x', reply(503, { ok: false, error: 'Professor sign-in is unavailable' }))), '')
  assert.equal(testAccountHint('Duke', await signIn('Duke', 'x', async () => { throw new Error('offline') })), '')
  assert.equal(testAccountHint('Duke', null), '')
  assert.doesNotMatch(hint, /Dog/) // the line never holds the test password
  // the form shows it under the error and clears it on the next try
  const form = await readFile(new URL('./ProfessorSignIn.vue', import.meta.url), 'utf8')
  assert.match(form, /<p v-if="testHint" class="hint" role="status">\{\{ testHint \}\}<\/p>/)
  assert.match(form, /error\.value = ''\s+testHint\.value = ''\s+const result = await signIn\(/)
  assert.match(form, /error\.value = result\.error\s+testHint\.value = testAccountHint\(username\.value, result\)/)
})

test('status carries who is signed in; signedInAs labels accounts, the test account and the operator', async () => {
  const account = await professorSignIn(answer(200, { signed_in: true, reason: null, account: { username: 'ada', display_name: 'Ada Sample', is_test: false }, operator: false }))
  assert.deepEqual(account, { gate: true, signedIn: true, reason: null, account: { username: 'ada', display_name: 'Ada Sample', is_test: false }, operator: false })
  assert.deepEqual(signedInAs(account), { name: 'Ada Sample', test: false, operator: false })
  const operator = await professorSignIn(answer(200, { signed_in: true, reason: null, account: null, operator: true }))
  assert.deepEqual(signedInAs(operator), { name: 'Operator (all professors)', test: false, operator: true })
  assert.deepEqual(signedInAs({ signedIn: true, account: { username: 'Duke', display_name: 'Professor Duke (test account)', is_test: true } }),
    { name: 'Professor Duke (test account)', test: true, operator: false })
  assert.equal(signedInAs({ signedIn: false }), null)
  assert.equal(signedInAs(null), null)
  assert.equal((await professorSignIn(answer(200, { signed_in: false, reason: 'unavailable' }))).reason, 'unavailable')
  assert.match(signInMessage('unavailable'), /unavailable/)
  assert.match(signInMessage('signed_out'), /signed out/)
})

test('signOut posts /prof/logout with the header', async () => {
  const impl = reply(200, { ok: true })
  assert.equal(await signOut(impl), true)
  assert.equal(impl.calls[0].url, '/prof/logout')
  assert.equal(impl.calls[0].init.method, 'POST')
  assert.equal(impl.calls[0].init.headers['X-SprintForge'], '1')
  assert.equal(await signOut(async () => { throw new Error('down') }), false)
  assert.equal(await signOut(reply(403, { ok: false })), false)
  assert.equal(await signOut(reply(502, null)), false)
  assert.match(SIGN_OUT_FAILED, /did not reach the server/)
})
