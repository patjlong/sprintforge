// roleChoice.js: which view a window opens with, and whether this browser is signed in as professor
// (launcher card, 2026-11-09; docs/launcher.md). Pure functions, no Vue, so node --test can check them.
//
// - #/student and #/professor open that role. Anything else (the bare address, a bookmark of it) opens the
//   Student / Professor chooser, so the address Pat bookmarks never carries a role or a credential.
// - The box edge answers GET /__sf/prof/status with {signed_in, reason, account, operator}. reason "missing" means
//   no professor cookie, "stale" a cookie from an earlier launch, an old password or a disabled account,
//   "unavailable" an account cookie while the account database cannot be read. account is
//   {username, display_name, is_test} for a professor account, operator is true for the team's ticket or kiosk
//   sign-in. The laptop's Vite page has no such route (404): there is no professor gate there at all.
// - Professor accounts (2026-11-10, docs/professor-accounts.md): signIn() POSTs {username, password} as JSON to
//   /prof/login with the X-SprintForge header every POST carries, and signOut() POSTs /prof/logout. The password
//   is only ever in that request body: never in a URL, a log or storage.

export const ROLES = ['student', 'professor']
export const PROF_STATUS_PATH = '/__sf/prof/status'
export const LOGIN_PATH = '/prof/login'
export const LOGOUT_PATH = '/prof/logout'
// the same header api.js sends on every POST (SF_HEADER); the box edge refuses a POST without it
export const POST_HEADER = { 'X-SprintForge': '1' }
export const ROOM_PROFESSOR_SHORTCUT = 'SprintForge Professor (Room 2011)'

export function initialView(hash) {
  const value = typeof hash === 'string' ? hash : ''
  for (const role of ROLES) {
    if (value === `#/${role}` || value.startsWith(`#/${role}?`) || value.startsWith(`#/${role}/`)) return role
  }
  return 'chooser'
}

// The hash a window should show for its view. The chooser keeps the address bare (null: leave it alone).
export function hashFor(view) {
  return ROLES.includes(view) ? `#/${view}` : null
}

// {gate: false} on a page without the professor gate (laptop Vite), else {gate: true, signedIn, reason} plus, when
// signed in, who: account ({username, display_name, is_test} or null) and operator (true or false).
// A network error or an unreadable answer counts as "not signed in": the sign-in step is shown, never the data.
export async function professorSignIn(fetchImpl = globalThis.fetch) {
  let response
  try {
    response = await fetchImpl(PROF_STATUS_PATH, { credentials: 'same-origin', cache: 'no-store' })
  } catch {
    return { gate: true, signedIn: false, reason: 'unreachable' }
  }
  if (response.status === 404) return { gate: false, signedIn: true, reason: null }
  try {
    const body = await response.json()
    if (body && body.signed_in === true) return { gate: true, signedIn: true, reason: null, ...who(body) }
    const reason = body && ['stale', 'unavailable'].includes(body.reason) ? body.reason : 'missing'
    return { gate: true, signedIn: false, reason }
  } catch {
    return { gate: true, signedIn: false, reason: 'unreachable' }
  }
}

// only the three public fields of an account, whatever else an answer holds
function who(body) {
  const a = body && body.account && typeof body.account === 'object' ? body.account : null
  const account = a && typeof a.username === 'string'
    ? { username: a.username, display_name: typeof a.display_name === 'string' ? a.display_name : a.username, is_test: a.is_test === true }
    : null
  return { account, operator: body && body.operator === true && !account }
}

// POST /prof/login. Resolves {ok: true, account, operator} or {ok: false, error, retryAfter, busy} (retryAfter:
// seconds to wait on a 429, else 0; busy: true when the 429 is "the server is busy signing others in", not too many
// tries, so the page keeps the server's own text). Never throws, and never puts the password anywhere but the
// request body.
export async function signIn(username, password, fetchImpl = globalThis.fetch) {
  let response
  try {
    response = await fetchImpl(LOGIN_PATH, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { ...POST_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password })
    })
  } catch {
    return { ok: false, error: 'The SprintForge server did not answer. Check the network and try again.', retryAfter: 0, busy: false }
  }
  let body = null
  try { body = await response.json() } catch { body = null }
  if (response.ok && body && body.ok === true) return { ok: true, ...who(body) }
  if (response.status === 429) {
    const header = response.headers && typeof response.headers.get === 'function' ? Number(response.headers.get('Retry-After')) : NaN
    const wait = Math.max(1, Math.ceil(Number(body && body.retry_after) || header || 30))
    if (body && body.busy === true) {
      const text = typeof body.error === 'string' && body.error ? body.error : 'The server is busy signing others in. Try again in a moment.'
      return { ok: false, error: text, retryAfter: wait, busy: true }
    }
    return { ok: false, error: tooManyMessage(wait), retryAfter: wait, busy: false }
  }
  if (response.status === 401) return { ok: false, error: WRONG_LOGIN, retryAfter: 0, busy: false }
  const text = body && typeof body.error === 'string' && body.error ? body.error : `Sign-in failed (HTTP ${response.status}).`
  return { ok: false, error: text, retryAfter: 0, busy: false }
}

// The public test account (docs/professor-accounts.md). A release ships it turned off, and the server answers a
// sign-in for an account that is off exactly like a wrong password, on purpose, so the page cannot know which it
// was. When the name typed is the test account's and the sign-in was refused (wrong, or too many tries), the
// form adds this line. It is the same text whatever the server's state, so it tells a guesser nothing new.
// result: what signIn resolved with. Returns '' when there is nothing to add.
export const WRONG_LOGIN = 'Wrong username or password.'
export const TEST_ACCOUNT_NAME = 'Duke'
export const TEST_ACCOUNT_OFF = 'Duke is the test account. Check the password first. If the team turned the account off, ' +
  'on the server run ~/.local/bin/sprintforge prof-enable Duke, then sign in again.'
export function testAccountHint(username, result) {
  if (!result || result.ok || result.busy) return ''
  if (String(username || '').trim().toLowerCase() !== TEST_ACCOUNT_NAME.toLowerCase()) return ''
  return result.error === WRONG_LOGIN || result.retryAfter > 0 ? TEST_ACCOUNT_OFF : ''
}

export const SIGN_OUT_FAILED = 'Sign out did not reach the server, so this browser may still be signed in. ' +
  'Try Sign out again, or close every window of this browser before you leave the computer.'

export function tooManyMessage(seconds) {
  const s = Math.max(1, Math.ceil(seconds))
  return `Too many sign-in attempts. Wait ${s} second${s === 1 ? '' : 's'}, then try again.`
}

// POST /prof/logout: true when the server cleared the professor cookie
export async function signOut(fetchImpl = globalThis.fetch) {
  try {
    const response = await fetchImpl(LOGOUT_PATH, { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: POST_HEADER })
    return response.ok
  } catch {
    return false
  }
}

// What Professor View shows for who is signed in: {name, test, operator}, or null where there is no gate.
export function signedInAs(state) {
  if (!state || !state.signedIn) return null
  if (state.account) return { name: state.account.display_name || state.account.username, test: state.account.is_test === true, operator: false }
  if (state.operator) return { name: 'Operator (all professors)', test: false, operator: true }
  return null
}

export function signInMessage(reason) {
  if (reason === 'stale') {
    return 'The earlier professor sign-in has ended: SprintForge restarted, the password changed, or the account was turned off.'
  }
  if (reason === 'unreachable') return 'The SprintForge server did not answer the sign-in check.'
  if (reason === 'unavailable') return 'Professor sign-in is unavailable right now: the server could not read its account list.'
  if (reason === 'signed_out') return 'You are signed out.'
  if (reason === 'ended') return 'Your sign-in ended. Sign in again.' // a request was refused while Professor View was open
  return 'This browser is not signed in as Professor.'
}
