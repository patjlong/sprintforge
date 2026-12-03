// signUp.js: Create account on the chooser page (2026-11-11, docs/professor-accounts.md). Pure functions, no Vue,
// so node --test can check them (signUp.test.js).
//
// - The box edge answers GET /__sf/prof/status with "signup": true only while the team has web sign-up on
//   (SF_WEB_SIGNUP is not 0 in the server's environment file). signUpOffered() reads that, and RoleChooser.vue
//   shows its Create account button only then. The laptop's Vite page has no such route and no accounts: false.
// - signUp() POSTs {username, password, password_again} as JSON to /prof/signup with the X-SprintForge header
//   every POST carries. The server applies the rules (the ones sprintforge prof-add uses) and answers in plain
//   words; this file adds no rule of its own beyond "the two passwords must match", which it checks before
//   sending so a typo never leaves the browser. The passwords are only ever in that request body: never in a
//   URL, a log or storage. On success the edge has set the professor cookie, so the browser is signed in.
import { POST_HEADER, PROF_STATUS_PATH } from './roleChoice.js'

export const SIGNUP_PATH = '/prof/signup'
// shown under the fields. The server decides; these only say what it will accept (controller/prof_accounts.py).
export const USERNAME_HINT = 'Letters, digits, dots, dashes or underscores, 1 to 32 of them, starting with a letter or a digit. Capital letters make no difference.'
export const PASSWORD_HINT = 'At least 8 characters.'
export const DIFFERENT = 'The two passwords are different. Type the same password twice.'
const NO_ANSWER = 'The SprintForge server did not answer. Check the network and try again.'

// true only when the edge says Create account is on. A page without the route, a network error or an unreadable
// answer all count as "not offered": the button stays hidden and nothing else changes.
export async function signUpOffered(fetchImpl = globalThis.fetch) {
  try {
    const response = await fetchImpl(PROF_STATUS_PATH, { credentials: 'same-origin', cache: 'no-store' })
    if (response.status !== 200) return false
    const body = await response.json()
    return Boolean(body) && body.signup === true
  } catch {
    return false
  }
}

// POST /prof/signup. Resolves {ok: true, account: {username, display_name, is_test}, operator: false} or
// {ok: false, error, field, retryAfter}: error is the sentence to show, field is 'username', 'password' or ''
// (which field to put the cursor in), retryAfter the seconds the server asked to wait (0 when none). Never throws.
export async function signUp(username, password, again, fetchImpl = globalThis.fetch) {
  if (password !== again) return { ok: false, error: DIFFERENT, field: 'password', retryAfter: 0 }
  let response
  try {
    response = await fetchImpl(SIGNUP_PATH, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { ...POST_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, password_again: again })
    })
  } catch {
    return { ok: false, error: NO_ANSWER, field: '', retryAfter: 0 }
  }
  let body = null
  try { body = await response.json() } catch { body = null }
  const account = body && body.account && typeof body.account === 'object' && typeof body.account.username === 'string' ? body.account : null
  if (response.ok && body && body.ok === true && account) {
    return {
      ok: true,
      account: { username: account.username, display_name: typeof account.display_name === 'string' ? account.display_name : account.username, is_test: account.is_test === true },
      operator: false
    }
  }
  const text = body && typeof body.error === 'string' && body.error ? body.error : `The account could not be created (HTTP ${response.status}).`
  const wait = response.status === 429 ? Math.max(1, Math.ceil(Number(body && body.retry_after) || 2)) : 0
  let field = ''
  if (response.status === 409 || /username/i.test(text)) field = 'username'
  else if (response.status === 400 && /password/i.test(text)) field = 'password'
  return { ok: false, error: text, field, retryAfter: wait }
}
