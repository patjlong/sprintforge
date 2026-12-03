// apiErrors.js: the words a failed request is shown with. No imports, so node can test it (apiErrors.test.js).
// api.js uses it for every answer that is not a success, so a student or professor reads a plain sentence and
// never "HTTP 502" or "Failed to fetch".

export const UNREACHABLE = 'SprintForge could not be reached. Wait a few seconds and try again. If it keeps happening, tell your professor.'

// status: the HTTP status, or 0 when the request never got an answer. body: the parsed JSON answer ({} if none).
// A gateway that is down or restarting shows up as 502, 503 or 504 from the page server in front of it.
export function errorText(status, body) {
  const message = body && typeof body.error === 'string' && body.error ? body.error : ''
  if (status === 0 || status === 502 || status === 503 || status === 504) return UNREACHABLE
  if (status === 500) return message || UNREACHABLE
  return message || `The request failed (${status}).`
}

// ---- a professor sign-in that ended while the page was open ----
// The box edge (controller/edge.py) marks its "no professor sign-in" answers with signin true. Only those count:
// a 403 for any other reason (a student route, another professor's record) must not throw the page to the form.
export const SIGNIN_LOST = 'Your professor sign-in ended. Sign in again.'
export function isSignInLost(status, body) {
  return (status === 401 || status === 403) && Boolean(body) && body.signin === true
}
