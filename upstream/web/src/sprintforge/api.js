// SprintForge interviewer API: every call the SprintForge views make to the gateway (controller/gateway.py on
// 127.0.0.1:38100, reached through the Vite /gw proxy, which strips the /gw prefix). Everything stays on this
// laptop. The avatar backend calls (/offer, /is_speaking, /interrupt_talk) are not here: useAvatarLink.js makes them.
//
// Demo mode (mode.js, chosen once per page load) swaps in demoApi: the same methods, names and
// response shapes, answered in the browser from captured fixtures, with no request to /gw/*.
//
// Used by SprintForgeShell (the health poll), StudentView, SetupTab, BanksTab, MaterialsPanel, AvatarsTab,
// LiveTab, SessionsTab, PixelAvatar and SpriteAvatar. A non-2xx answer, or a body with an error field, throws
// an Error with that message; apiErrors.js chooses the words (the server's own sentence, or one plain sentence
// when the server could not be reached).
// Every POST carries X-SprintForge: 1 (2026-10-13): the box edge (controller/edge.py) refuses a POST without it.
// 2026-11-11: the five file uploads (class list, question list, course material, background, avatar photo and
// voice) go through uploads.js sendFile(): the size is checked before anything is sent, and a request that gets
// no answer shows the same plain sentence as every other call, not the browser's "Failed to fetch".
import { isDemo } from './mode.js'
import { demoApi } from './demo/demoApi.js'
import { SIGNIN_LOST, UNREACHABLE, errorText, isSignInLost } from './apiErrors.js'
import { sendFile } from './uploads.js'

// ---- fetch helpers ----
async function readJson(response) {
  const body = await response.json().catch(() => ({}))
  if (isSignInLost(response.status, body)) { // the shell (SprintForgeShell.vue) shows the sign-in form again
    if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('sf-signin-lost'))
    throw Object.assign(new Error(SIGNIN_LOST), { status: response.status }) // a refusal (401 or 403), never a lost reply
  }
  if (response.status === 409 && body.code === 'stale_turn') throw Object.assign(new Error(errorText(response.status, body)), { code: 'stale_turn', status: 409 })
  // a spoken answer for an exam that closed without it (nothing saved): the page keeps the recording
  if (body.code === 'exam_closed') throw Object.assign(new Error(errorText(response.status, body)), { code: 'exam_closed', status: response.status })
  // status rides on the error, so a page can tell a refusal (4xx) from a reply that was lost (5xx, or none at all)
  if (!response.ok || body.error) throw Object.assign(new Error(errorText(response.status, body)), { status: response.status })
  return body
}
// fetch itself failed (no network, server gone): only that is mapped here, never an error readJson threw. status 0:
// no answer arrived, so the request may or may not have been carried out
const unreachable = () => { throw Object.assign(new Error(UNREACHABLE), { status: 0 }) }

// the header every POST sends; the gateway ignores it, the box edge requires it
export const SF_HEADER = { 'X-SprintForge': '1' }
const get = (url) => fetch(url).then(readJson, unreachable)
const post = (url, data) =>
  fetch(url, { method: 'POST', headers: { ...SF_HEADER, 'Content-Type': 'application/json' }, body: JSON.stringify(data || {}) }).then(readJson, unreachable)
const q = (value) => encodeURIComponent(value)
// a recording's body is the audio, so its submission id and turn (the same two fields as answerText's) ride in the
// query string; either one is left out when the page has none, and the gateway then checks nothing, as before
// gateUnheard: a hands-free recording the speech gate never heard; the gateway then transcribes speech only, so
// silence is saved as no answer instead of a made-up word (council runtime-answers, 2026-11-24)
const audioGuard = ({ submissionId, expectedTurn, gateUnheard } = {}) =>
  (submissionId ? `&submission_id=${q(submissionId)}` : '') + (Number.isInteger(expectedTurn) ? `&expected_turn=${expectedTurn}` : '') +
  (gateUnheard === true ? '&gate_unheard=1' : '')

// ---- liveApi: one method per gateway route (Live mode) ----
const liveApi = {
  health: () => get('/gw/health'),
  voices: () => get('/gw/tts/voices'),
  async examinerAudio(sessionId, audioToken, audioTurn) {
    const response = await fetch('/gw/interview/examiner_audio', {
      method: 'POST', headers: { ...SF_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, audio_token: audioToken, audio_turn: audioTurn })
    })
    if (!response.ok) await readJson(response)
    return URL.createObjectURL(await response.blob())
  },
  async voicePreview(text, voice) {
    const response = await fetch('/gw/tts', {
      method: 'POST',
      headers: { ...SF_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, voice })
    })
    if (!response.ok) throw new Error(`Voice preview failed (HTTP ${response.status})`)
    return URL.createObjectURL(await response.blob())
  },
  banks: () => get('/gw/interview/banks'),
  bank: (id) => get(`/gw/interview/bank?id=${q(id)}`),
  saveBank: (bank) => post('/gw/interview/bank', bank),
  config: () => get('/gw/interview/config'),
  saveConfig: (config) => post('/gw/interview/config', config),
  // choice: the exam a student picked ({ course_id, exam_id }); without one, the professor's saved Setup
  setup: (choice) => get(choice ? `/gw/interview/setup?course=${q(choice.course_id)}&exam=${q(choice.exam_id)}` : '/gw/interview/setup'),
  studentExams: () => get('/gw/interview/exams'), // the exams a student may choose from
  consentDocument: () => get('/gw/interview/consent'),
  modes: () => get('/gw/catalog/modes'),
  courses: () => get('/gw/catalog/courses'),
  saveCourse: (course) => post('/gw/catalog/course', course),
  saveExam: (exam) => post('/gw/catalog/exam', exam),
  // the Exams tab's "Open to students" switch: writes open_to_students on one exam (owner only)
  setExamOpen: (courseId, examId, open) => post('/gw/catalog/exam/open', { course_id: courseId, exam_id: examId, open_to_students: open === true }),
  materials: (course, exam) => get(`/gw/catalog/materials?course=${q(course)}&exam=${q(exam)}`),
  uploadMaterial: (course, exam, file) =>
    sendFile(`/gw/catalog/materials/upload?course=${q(course)}&exam=${q(exam)}&name=${q(file.name)}`, file, file.type, 'material').then(readJson),
  // course materials as Markdown, drafting settings and drafts to review (controller/materials_routes.py)
  materialMarkdown: (course, exam, name) =>
    get(`/gw/catalog/materials/markdown?course=${q(course)}&exam=${q(exam)}&name=${q(name)}`),
  reconvertMaterial: (course, exam, name) => post('/gw/catalog/materials/reconvert', { course, exam, name }),
  draftSettings: (course, exam) => get(`/gw/catalog/materials/draft-settings?course=${q(course)}&exam=${q(exam)}`),
  saveDraftSettings: (course, exam, settings) => post('/gw/catalog/materials/draft-settings', { course, exam, settings }),
  drafts: (course, exam) => get(`/gw/catalog/materials/drafts?course=${q(course)}&exam=${q(exam)}`),
  draftQuestions: (course, exam, settings) => post('/gw/catalog/materials/draft', { course, exam, settings }),
  // action is 'accept' (adds it to the bank, with optional edits) or 'reject'
  decideDraft: (course, exam, id, action, edits) => post('/gw/catalog/materials/draft/decide', { course, exam, id, action, edits }),
  avatars: () => get('/gw/catalog/avatars'),
  // exam backgrounds: presets plus the professor's uploads (any photo format, saved as a JPEG on this laptop)
  backgrounds: () => get('/gw/catalog/backgrounds'),
  uploadBackground: (name, file) =>
    sendFile(`/gw/catalog/background/upload?name=${q(name)}`, file, file.type, 'background').then(readJson),
  deleteBackground: (id) => post('/gw/catalog/background/delete', { id }),
  deleteAvatar: (id) => post('/gw/catalog/avatar/delete', { id }),
  createAvatar: (data) => post('/gw/catalog/avatar', data),
  uploadAvatarPart: (id, part, blob) =>
    sendFile(`/gw/catalog/avatar/upload?id=${q(id)}&part=${q(part)}`, blob, blob.type, part === 'voice' ? 'avatarVoice' : 'avatarPhoto').then(readJson),
  // options (pixel avatars): style gb | tiny, hair, glasses on | off, colors { skin, hair, shirt }
  buildAvatar: (id, options) => post('/gw/catalog/avatar/build', { id, ...(options || {}) }),
  avatarFeedback: (id, text) => post('/gw/catalog/avatar/feedback', { id, text }),
  // a pixel avatar's files: file is 'json' (frames and moves), 'sheet' or 'preview'
  pixelUrl: (id, file, version) => `/gw/catalog/avatar/pixel?id=${q(id)}&file=${q(file)}${version ? `&v=${q(version)}` : ''}`,
  // a sprite avatar's files: file is 'json' (frames and animations), 'sheet' or 'preview'
  spriteUrl: (id, file, version) => `/gw/catalog/avatar/sprite?id=${q(id)}&file=${q(file)}${version ? `&v=${q(version)}` : ''}`,
  // student check-in: the course class list, the early check on Continue, attempts and retakes
  roster: (course) => get(`/gw/catalog/roster?course=${q(course)}`),
  uploadRoster: (course, file) =>
    sendFile(`/gw/catalog/roster/upload?course=${q(course)}&name=${q(file.name)}`, file, 'text/csv', 'roster').then(readJson),
  deleteRoster: (course) => post('/gw/catalog/roster/delete', { course }),
  rosterSampleUrl: '/gw/catalog/roster/sample',
  checkStudent: (student, exam) => post('/gw/interview/check_student', exam ? { student, exam } : { student }),
  attempts: (sessionId) => get(`/gw/interview/attempts?session_id=${q(sessionId)}`),
  allowRetake: (sessionId, note) => post('/gw/interview/allow_retake', { session_id: sessionId, note }),
  start: (payload) => post('/gw/interview/start', payload),
  // the professor's student view as a demo: a professor route; the gateway keeps the session in memory only
  demoStart: (payload) => post('/gw/interview/demo_start', payload),
  reconnect: (sessionId, backend) => post('/gw/interview/reconnect', { session_id: sessionId, backend_session: backend }),
  // timedOut: the answer time limit ran out, so the gateway records what was given and moves on
  // submissionId and expectedTurn (the audio_turn the page last saw) let the gateway replay a retried answer or
  // refuse one for a turn that is over; a gateway or page without them behaves as before
  answerText: (sessionId, text, timedOut = false, { submissionId, expectedTurn } = {}) =>
    post('/gw/interview/answer', { session_id: sessionId, text, ...(timedOut ? { timed_out: true } : {}),
      ...(submissionId ? { submission_id: submissionId } : {}), ...(Number.isInteger(expectedTurn) ? { expected_turn: expectedTurn } : {}) }),
  // a recording carries the same two fields (2026-11-24): a late upload is refused as stale_turn, a resent one is saved once
  // signal: the page stops waiting for an upload it sent when the whole exam's time ran out (StudentView.vue examTimeUp)
  answerAudio: (sessionId, blob, timedOut = false, guard = {}, { signal } = {}) =>
    fetch(`/gw/interview/answer_audio?session_id=${q(sessionId)}${timedOut ? '&timed_out=1' : ''}${audioGuard(guard)}`,
      { method: 'POST', headers: SF_HEADER, body: blob, ...(signal ? { signal } : {}) }).then(readJson, unreachable),
  // record, review, then Submit or Redo: the recording is held by the gateway (in memory) until one of these
  answerDraft: (sessionId, blob, guard = {}) =>
    fetch(`/gw/interview/answer_audio?session_id=${q(sessionId)}&draft=1${audioGuard(guard)}`, { method: 'POST', headers: SF_HEADER, body: blob }).then(readJson, unreachable),
  submitDraft: (sessionId, draftId, timedOut = false) =>
    post('/gw/interview/submit_draft', { session_id: sessionId, draft_id: draftId, ...(timedOut ? { timed_out: true } : {}) }),
  redoDraft: (sessionId, draftId) => post('/gw/interview/redo', { session_id: sessionId, draft_id: draftId }),
  repeat: (sessionId) => post('/gw/interview/repeat', { session_id: sessionId }),
  // Index cards: the student flipped card number `card` (1 to 25); the examiner reads its question
  flipCard: (sessionId, card) => post('/gw/interview/flip', { session_id: sessionId, card }),
  // a study guide or question list (Word, PowerPoint, PDF, CSV, Markdown or text): its questions join the exam's bank
  uploadQuestionList: (course, exam, file) =>
    sendFile(`/gw/catalog/question-list/upload?course=${q(course)}&exam=${q(exam)}&name=${q(file.name)}`, file, file.type, 'questionList').then(readJson),
  // Index cards: draft questions for the empty cards from course materials (reviewed before they reach the bank)
  fillBoard: (course, exam) => post('/gw/catalog/materials/fill-board', { course, exam }),
  acceptAllDrafts: (course, exam) => post('/gw/catalog/materials/draft/accept-all', { course, exam }),
  end: (sessionId) => post('/gw/interview/end', { session_id: sessionId }),
  // End exam on the professor's Sessions and Live tabs: a professor route, so the record says who ended the exam
  endByProfessor: (sessionId) => post('/gw/interview/professor_end', { session_id: sessionId }),
  sessions: () => get('/gw/interview/sessions'),
  deleteSession: (id) => post('/gw/interview/delete', { session_id: id }),
  session: (id) => get(`/gw/interview/session?id=${q(id)}`),
  attainment: (id, turnIndex) => post('/gw/interview/attainment', { session_id: id, turn_index: turnIndex }),
  exportUrl: (id) => `/gw/interview/export?id=${q(id)}`,
  // the exam report (controller/session_report.py): a page whose links stay under /gw/interview/; never a grade
  reportUrl: (id) => `/gw/interview/report_page?id=${q(id)}`
}

// ---- mode dispatch: picked once, at module load ----
export const api = isDemo() ? demoApi : liveApi

// ---- display helpers shared by the views ----
const MODE_LABELS = { oral_exam: 'Oral exam', interview: 'Interview', quiz: 'Quiz', interactive_material: 'Interactive material', user_analysis: 'User analysis' }
export const modeLabel = (mode) => MODE_LABELS[mode] || 'Oral exam'
export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
export function voiceName(v) {
  if (!v) return ''
  const [prefix, name] = v.split('_')
  const who = { am: 'American man', af: 'American woman', bm: 'British man', bf: 'British woman' }[prefix] || prefix
  return `${name.charAt(0).toUpperCase() + name.slice(1)} (${who})`
}
export const fmtDate = (iso) =>
  iso ? new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : ''
export const clock = () => new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
