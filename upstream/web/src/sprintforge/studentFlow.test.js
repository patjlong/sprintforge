import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { hashFor, initialView, professorSignIn } from './roleChoice.js'
import * as studentGuards from './studentGuards.js'
import { createMicrophone } from './microphone.js'

async function fixture(options = {}) {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  let source = file.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  source = source.replace(/import\.meta\.env\.BASE_URL/g, "'/'").replace(/import\.meta\.env\.VITE_SF_BOX/g, "'0'")
  if (options.examEndUploadMs) source = source.replace(/const EXAM_END_UPLOAD_MS = \d+/, `const EXAM_END_UPLOAD_MS = ${options.examEndUploadMs}`)
  const hooks = []
  const watchers = new Map()
  const calls = []
  let revision = 'first'
  const link = { state: { value: 'connected' }, sessionId: { value: 1 }, connect: async () => 1,
    disconnect: () => calls.push('disconnect'), isSpeaking: async () => false, interrupt() {} }
  const mic = { cancel: () => calls.push('mic stop'), start: async () => true, finish: async () => null }
  // hands-free: a stand-in for voiceTurn.js; finishNow plays "the student paused", cancel "the examiner speaks"
  // spoke: false plays "the speech gate never heard the student", though the recording has their answer
  const voice = { listens: 0, cancels: 0, resolve: null, spoke: true,
    listen() { this.listens += 1; return new Promise((done) => { this.resolve = done }) },
    finishNow() { const done = this.resolve; this.resolve = null; done?.({ blob: new Blob(['answer audio']), spoke: this.spoke }) },
    cancel() { this.cancels += 1; const done = this.resolve; this.resolve = null; done?.(null) } }
  const api = {
    setup: async () => ({ revision, exam: { title: 'Invented exam' }, course: { code: 'TEST' }, mode: { label: 'Oral exam', ready: true },
      questions: 1, avatar: { id: 'shadow', name: 'Assessor', render: 'static' }, audio_transport: 'browser' }),
    consentDocument: async () => ({ version: 'test-notice', text: 'Test notice' }),
    checkStudent: async () => { calls.push('check'); return {} },
    start: async () => { calls.push('start'); throw new Error('Start should not be reached in this test') },
    demoStart: async () => { calls.push('demoStart'); throw new Error('Demo start reached') },
    end: async () => { calls.push('end'); return { session_id: 'test', done: true } }
  }
  const mocks = { ref: (value) => ({ value }), computed: (fn) => ({ get value() { return fn() } }),
    watch: (value, fn) => watchers.set(value, fn), onMounted() {}, onBeforeUnmount: (fn) => hooks.push(fn),
    nextTick: async () => {}, api, modeLabel() {}, sleep: async () => {}, useAvatarLink: () => link,
    examActive: { value: false }, isDemo: () => false, ...studentGuards,
    createDirectSpeech: () => ({ stop() {}, play: async () => true }), createMicrophone: () => mic,
    createVoiceTurn: (options) => { voice.options = options; return voice },
    window: { addEventListener() {}, removeEventListener() {}, ...(options.location ? { location: options.location } : {}) }
  }
  const result = new Function(...Object.keys(mocks), source + `\nreturn { loadSetup, begin, continueToConfirmation,
    endSession, chooseAlternative, recoverMedia, phase, error, setup, consent, confirming, sessionConsent, ageAttested,
    submitDraft, redoAnswer, draft, draftRetry, directAudio, pauseMedia, tickAnswerClock, tickClock, deadlineAt,
    typedSignature, firstName, lastName, jacNumber, canAnswer, sessionId, cancelMicrophone, heard, heardVisible, handsFree, micNotice, finishHandsFree, onKey,
    apply, flipCard, board, revealing, choosingCard, currentCard, answerClockRunning, statusText, progress, frameLabel,
    cardContrast, cardLarge, spriteState, voiceStarted, askEnd, confirmEnd, confirmingEnd, onEndKey, warnBeforeLeaving,
    endedReason, typed, sendTyped, lastInput, startRecording, typing, onTalkDown, onTalkKeyDown, liveHeading, waitSeconds,
    missing, loadingSetup, setupFailed, setupError, setupAlert, introError, alternative, sendHint, pausedNote, reconnectLabel,
    reviewRecording, stopRecording, answerTimeUp, canFinishHandsFree, loadExams, confirmExam, changeExam, choosingExam, pickedCourse, pickedExam, examChoice, examChoices, pickCourse };`)(...Object.values(mocks))
  await result.loadSetup()
  for (const [key, value] of Object.entries({ firstName: 'Test', lastName: 'Student', jacNumber: '000000001', consent: true,
    ageAttested: true, typedSignature: 'Test Student' })) result[key].value = value
  await result.continueToConfirmation()
  result.sessionConsent.value = true
  const turnWatcher = () => [...watchers].find(([key]) => Array.isArray(key))[1]
  return { result, calls, api, link, hooks, watchers, voice, turnWatcher, mocks, changeSetup: () => { revision = 'second' } }
}

test('Begin refreshes the preview and rejects changes before connecting or creating an exam', async () => {
  const f = await fixture()
  f.changeSetup()
  await f.result.begin()
  assert.match(f.result.error.value, /changed this exam setup/)
  assert.equal(f.result.phase.value, 'intro')
  assert.equal(f.result.sessionConsent.value, false)
  assert.ok(!f.calls.includes('start'))
})
test('alternative format exits without creating a session or requesting a microphone', async () => {
  const f = await fixture()
  f.result.chooseAlternative()
  assert.equal(f.result.phase.value, 'intro')
  assert.equal(f.result.consent.value, false)
  assert.ok(f.calls.includes('mic stop'))
  assert.ok(!f.calls.includes('start'))
})
test('with the transcript off, "We heard" stays hidden but the nothing-heard notice still shows', async () => {
  const f = await fixture()
  f.result.setup.value = { ...f.result.setup.value, showTranscript: false }
  f.result.phase.value = 'listening'
  f.result.heard.value = 'An answer the student gave'
  assert.equal(f.result.heardVisible.value, false)
  f.result.heard.value = 'Nothing was heard. Hold the button and try again, a little closer to the microphone.'
  assert.equal(f.result.heardVisible.value, true)
  f.result.phase.value = 'reviewing'
  assert.match(f.result.statusText.value, /^Listen back to your answer/)
})
test('with the transcript on, the student sees what was heard', async () => {
  const f = await fixture()
  f.result.setup.value = { ...f.result.setup.value, showTranscript: true }
  f.result.phase.value = 'listening'
  f.result.heard.value = 'An answer the student gave'
  assert.equal(f.result.heardVisible.value, true)
  f.result.phase.value = 'reviewing'
  assert.equal(f.result.heardVisible.value, false) // the review panel shows it instead
  assert.match(f.result.statusText.value, /check the text/)
})
test('a gateway from before the setting keeps showing the transcript', async () => {
  const f = await fixture()
  assert.equal(f.result.setup.value.showTranscript, true)
})
test('End stops capture before sending the end request', async () => {
  const f = await fixture()
  f.result.phase.value = 'recording'
  f.result.sessionId.value = 'test'
  f.result.endSession()
  await new Promise((resolve) => setImmediate(resolve))
  assert.ok(f.calls.indexOf('mic stop') < f.calls.indexOf('end'))
})
test('navigation and blur both stop microphone capture', async () => {
  const f = await fixture()
  f.result.phase.value = 'recording'
  f.result.cancelMicrophone()
  assert.equal(f.result.phase.value, 'listening')
  f.hooks.forEach((hook) => hook())
  assert.equal(f.calls.filter((call) => call === 'mic stop').length, 2)
})

test('CPU browser speech recovery repeats without opening a backend connection', async () => {
  const f = await fixture()
  let repeated = 0
  f.link.connect = async () => { throw new Error('CPU speech must not open WebRTC') }
  f.api.repeat = async () => { repeated += 1; return { session_id: 'test', done: false } }
  f.result.phase.value = 'paused'
  await f.result.recoverMedia()
  assert.equal(repeated, 1)
  assert.equal(f.result.error.value, '')
  assert.equal(f.result.phase.value, 'listening')
})

test('a failed Submit keeps the reviewed recording and controls until an acknowledged retry', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  const draft = { id: 'draft-1', transcript: 'Invented answer', url: URL.createObjectURL(new Blob(['audio'])) }
  f.result.draft.value = draft
  f.result.phase.value = 'reviewing'
  let calls = 0
  f.api.submitDraft = async (_sid, id) => { calls++; assert.equal(id, 'draft-1'); throw new Error('Network error') }
  await f.result.submitDraft()
  assert.equal(f.result.draft.value, draft)
  assert.equal(f.result.phase.value, 'reviewing')
  assert.match(f.result.error.value, /recording is kept/)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  f.result.tickAnswerClock()
  assert.equal(calls, 1, 'failed submissions do not trigger an automatic retry storm')
  assert.ok(!f.calls.includes('end'), 'exam expiry does not silently discard the draft')
  f.api.submitDraft = async () => ({ session_id: 'test', question_number: 2, done: false })
  await f.result.submitDraft()
  assert.equal(f.result.draft.value, null)
})

for (const direct of [true, false]) {
  test(`reconnect restores reviewed draft and Redo (browser audio ${direct})`, async () => {
    const f = await fixture()
    f.result.directAudio.value = direct
    f.result.sessionId.value = 'test'
    f.result.draft.value = { id: 'held', transcript: 'Invented answer' }
    f.result.phase.value = 'reviewing'
    f.result.pauseMedia()
    f.api.repeat = f.api.reconnect = async () => ({ session_id: 'test', question_number: 1, done: false })
    await f.result.recoverMedia()
    assert.equal(f.result.phase.value, 'reviewing')
    assert.equal(f.result.draft.value.id, 'held')
    f.api.redoDraft = async (_sid, id) => { assert.equal(id, 'held'); return { redos_left: 0 } }
    await f.result.redoAnswer()
    assert.equal(f.result.draft.value, null)
    assert.equal(f.result.phase.value, 'listening')
  })
}

test('failed Submit with media loss stays paused with the draft, then restores Submit', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.directAudio.value = false
  f.result.draft.value = { id: 'held', transcript: 'Invented answer' }
  f.link.state.value = 'failed'
  f.api.submitDraft = async () => { throw new Error('Connection lost') }
  await f.result.submitDraft()
  assert.equal(f.result.phase.value, 'paused')
  f.api.reconnect = async () => ({ session_id: 'test', done: false })
  f.link.state.value = 'connected'
  await f.result.recoverMedia()
  assert.equal(f.result.phase.value, 'reviewing')
  assert.equal(f.result.draft.value.id, 'held')
})

test('lost final Submit reply can reconnect and finish without waiting for old closing audio', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.directAudio.value = false
  f.result.draft.value = { id: 'final', transcript: 'Final answer' }
  f.result.phase.value = 'paused'
  f.api.reconnect = async () => ({ session_id: 'test', done: true })
  await f.result.recoverMedia()
  assert.equal(f.result.phase.value, 'reviewing')
  f.api.submitDraft = async () => ({ session_id: 'test', done: true, draft_replayed: true })
  await f.result.submitDraft()
  assert.equal(f.result.phase.value, 'done')
  assert.equal(f.result.draft.value, null)
})

test('shell role is fixed at launch and hash changes never swap the mounted view', async () => {
  const file = await readFile(new URL('./SprintForgeShell.vue', import.meta.url), 'utf8')
  const template = file.split('<template>')[1].split('</template>')[0]
  assert.doesNotMatch(template, /href=["']#\/(student|professor)/)
  assert.doesNotMatch(template, /<nav class="roles"/)
  const source = file.split('<script setup>')[1].split('</script>')[0]
    .replace(/^import .*$/gm, '').replace(/import\.meta\.env\.VITE_SF_BOX/g, "'1'")
  for (const initial of ['student', 'professor']) {
    const window = { location: { hash: `#/${initial}` } }
    const history = { replaceState: (_a, _b, hash) => { window.location.hash = hash } }
    const document = { documentElement: { setAttribute() {} } }
    const mocks = { window, history, document, getMode: () => 'demo', ref: value => ({ value }),
      computed: fn => ({ get value() { return fn() } }), onMounted() {}, onBeforeUnmount() {},
      hashFor, initialView, professorSignIn }
    const result = new Function(...Object.keys(mocks), source + '\nreturn { view, readHash };')(...Object.values(mocks))
    window.location.hash = initial === 'student' ? '#/professor' : '#/student'
    result.readHash()
    assert.equal(result.view.value, initial)
    assert.equal(window.location.hash, `#/${initial}`)
    assert.equal(document.title, `SprintForge - ${initial === 'student' ? 'Student' : 'Professor'}`)
  }
})

test('the bare address shows the chooser; a chosen role is then fixed like a launched one', async () => {
  const file = await readFile(new URL('./SprintForgeShell.vue', import.meta.url), 'utf8')
  const source = file.split('<script setup>')[1].split('</script>')[0]
    .replace(/^import .*$/gm, '').replace(/import\.meta\.env\.VITE_SF_BOX/g, "'1'")
  const window = { location: { hash: '' } }
  const history = { replaceState: (_a, _b, hash) => { window.location.hash = hash } }
  const document = { documentElement: { setAttribute() {} } }
  const mocks = { window, history, document, getMode: () => 'demo', ref: value => ({ value }),
    computed: fn => ({ get value() { return fn() } }), onMounted() {}, onBeforeUnmount() {},
    hashFor, initialView, professorSignIn }
  const result = new Function(...Object.keys(mocks), source + '\nreturn { view, readHash, choose, signIn };')(...Object.values(mocks))
  assert.equal(result.view.value, 'chooser')
  result.readHash()
  assert.equal(window.location.hash, '')
  assert.equal(document.title, 'SprintForge')
  result.choose('professor')
  assert.equal(result.view.value, 'professor')
  assert.equal(window.location.hash, '#/professor')
  assert.equal(result.signIn.value.signedIn, true) // Demo mode: no edge check, so no sign-in step
  window.location.hash = '#/student'
  result.readHash()
  assert.equal(result.view.value, 'professor')
  assert.equal(window.location.hash, '#/professor')
})

async function banksFixture(api) {
  const file = await readFile(new URL('./BanksTab.vue', import.meta.url), 'utf8')
  const source = file.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  return new Function('ref', 'computed', 'onMounted', 'api', source + '\nreturn { load, courses, bank, loading, error };')(
    (value) => ({ value }), (fn) => ({ get value() { return fn() } }), () => {}, api)
}

test('course load failures are visible and a retry loads the selected bank', async () => {
  let fail = true
  const api = { courses: async () => {
    if (fail) throw new Error('HTTP 403')
    return { courses: [{ id: 'test', exams: [{ id: 'oral', bank_id: 'bank' }] }] }
  }, modes: async () => ({ modes: [] }), bank: async () => ({ questions: [] }) }
  const f = await banksFixture(api)
  await f.load()
  assert.equal(f.error.value, 'Courses and exams could not be loaded: HTTP 403')
  assert.doesNotMatch(f.error.value, /desktop shortcut/) // a lost sign-in now goes back to the sign-in form by itself
  assert.equal(f.loading.value, false)
  fail = false
  await f.load()
  assert.equal(f.error.value, '')
  assert.deepEqual(f.bank.value.questions, [])
})

test('a bank load failure is not presented as a successfully empty editor', async () => {
  const f = await banksFixture({ courses: async () => ({ courses: [{ id: 'test', exams: [{ id: 'oral', bank_id: 'bank' }] }] }),
    modes: async () => ({ modes: [] }), bank: async () => { throw new Error('HTTP 500') } })
  await f.load()
  assert.equal(f.error.value, 'This exam could not be loaded: HTTP 500')
  assert.equal(f.bank.value, null)
})

const settle = () => new Promise((done) => setTimeout(done))

test('hands-free: the turn opens the microphone, speech starts recording, and a pause sends the answer with no review', async () => {
  const f = await fixture()
  const sent = []
  f.api.answerAudio = async (id, blob, timedOut) => { sent.push({ id, timedOut }); return { session_id: id, utterance: 'Next question.', question_number: 2, question_total: 3, transcript: null } }
  f.api.answerDraft = async () => { throw new Error('hands-free answers are not held for review') }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free', redosAllowed: 1 }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  assert.equal(f.voice.listens, 1)
  assert.match(f.result.statusText.value, /Just answer out loud/)
  f.voice.options.onSpeechStart()
  assert.equal(f.result.phase.value, 'recording')
  assert.match(f.result.statusText.value, /Pause for 2 seconds/)
  f.voice.finishNow()
  await settle()
  assert.deepEqual(sent, [{ id: 'test', timedOut: false }])
  assert.equal(f.result.phase.value, 'listening') // the next line played; the next turn listens again
  assert.equal(f.voice.listens, 2)
})

test('a recording names the turn it is for and carries its own submission id, also for review and a stale turn', async () => {
  const f = await fixture()
  const sent = []
  f.api.answerAudio = async (id, blob, timedOut, guard) => { sent.push(guard); return { session_id: id, audio_turn: 8, utterance: 'Next question.', question_number: 2, question_total: 3, transcript: null } }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
  f.result.apply({ session_id: 'test', audio_turn: 6, question_number: 1, question_total: 3 })
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.voice.options.onSpeechStart()
  f.voice.finishNow()
  await settle()
  assert.equal(sent.length, 1)
  assert.equal(sent[0].expectedTurn, 6)
  assert.ok(sent[0].submissionId)
  // a recording held for review names its turn too; one refused as stale catches up instead of waiting
  const drafts = []
  const refreshed = []
  f.api.answerDraft = async (id, blob, guard) => { drafts.push(guard); throw Object.assign(new Error('That answer was for an earlier question.'), { code: 'stale_turn' }) }
  f.api.repeat = async () => { refreshed.push('repeat'); return { session_id: 'test', audio_turn: 9, question_number: 2, question_total: 3, utterance: 'Question two.' } }
  f.api.reconnect = async () => { refreshed.push('reconnect'); return { session_id: 'test', audio_turn: 9, question_number: 2, question_total: 3, utterance: 'Question two.' } }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hold', redosAllowed: 1 }
  await f.result.reviewRecording(new Blob(['audio']))
  assert.equal(drafts[0].expectedTurn, 8)
  assert.ok(drafts[0].submissionId && drafts[0].submissionId !== sent[0].submissionId)
  assert.equal(refreshed.length, 1)
  assert.equal(f.result.draft.value, null)
})

// api.js's audioGuard helper, run on its own: its source from "const audioGuard =" to the next blank line
function audioGuardFrom(src) {
  const start = src.indexOf('const audioGuard =')
  assert.ok(start >= 0, 'audioGuard helper')
  return new Function('q', `${src.slice(start).split('\n\n')[0]}\nreturn audioGuard`)(encodeURIComponent)
}

test('api.js sends the turn and submission id of a recording in its query string, and nothing when it has none', async () => {
  const src = await readFile(new URL('./api.js', import.meta.url), 'utf8')
  assert.match(src, /answerAudio: \(sessionId, blob, timedOut = false, guard = \{\}, \{ signal \} = \{\}\) =>/)
  assert.match(src, /answerDraft: \(sessionId, blob, guard = \{\}\) =>/)
  assert.equal((src.match(/\$\{audioGuard\(guard\)\}/g) || []).length, 2)
  const audioGuard = audioGuardFrom(src)
  assert.equal(audioGuard({}), '')
  assert.equal(audioGuard({ submissionId: 'a b', expectedTurn: 4 }), '&submission_id=a%20b&expected_turn=4')
  assert.equal(audioGuard({ expectedTurn: null }), '')
})

// Codex council findings 1 and 5 (2026-11-24): the turn is the one on screen when the recording STARTED, and a recording
// whose reply is lost is kept with its session, turn and submission id and sent again as the same submission.
const lost = (message = 'SprintForge could not be reached.') => Object.assign(new Error(message), { status: 0 })
const refused = (status, message) => Object.assign(new Error(message), { status })
const stale = () => Object.assign(new Error('That answer was for an earlier question.'), { code: 'stale_turn', status: 409 })
const nextLine = (turn) => ({ session_id: 'test', audio_turn: turn, utterance: 'Question two.', question_number: 2, question_total: 3 })

async function holdToTalk(f, { redos = 0 } = {}) {
  const mic = f.mocks.createMicrophone()
  mic.finish = async () => new Blob([new Uint8Array(4000)])
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hold', redosAllowed: redos }
  f.result.apply({ session_id: 'test', audio_turn: 4, question_number: 1, question_total: 3 })
  f.result.phase.value = 'listening'
  await f.result.startRecording()
  assert.equal(f.result.phase.value, 'recording')
}

test('hold to talk: a recording names the turn on screen when it STARTED, not when it was sent', async () => {
  const f = await fixture()
  const sent = []
  f.api.answerAudio = async (id, blob, timedOut, guard) => { sent.push(guard); return nextLine(6) }
  await holdToTalk(f)
  f.result.apply({ session_id: 'test', audio_turn: 5, question_number: 2, question_total: 3 }) // the exam moved on meanwhile
  await f.result.startRecording() // still recording: a second press changes nothing
  await f.result.stopRecording()
  assert.equal(sent.length, 1)
  assert.equal(sent[0].expectedTurn, 4, 'the gateway must be able to refuse it as stale')
})

test('hands-free: the turn is captured when the microphone opens for it', async () => {
  const f = await fixture()
  const sent = []
  f.api.answerAudio = async (id, blob, timedOut, guard) => { sent.push(guard); return nextLine(9) }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
  f.result.apply({ session_id: 'test', audio_turn: 6, question_number: 1, question_total: 3 })
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.result.apply({ session_id: 'test', audio_turn: 7, question_number: 1, question_total: 3 })
  f.voice.options.onSpeechStart()
  f.voice.finishNow()
  await settle()
  assert.equal(sent[0].expectedTurn, 6)
})

test('a lost reply keeps the recording and sends the same submission again; a refusal does not', async () => {
  const f = await fixture()
  const sent = []
  let reply = () => { throw lost() }
  f.api.answerAudio = async (id, blob, timedOut, guard) => { sent.push({ id, blob, timedOut, guard }); return reply() }
  await holdToTalk(f)
  await f.result.stopRecording()
  assert.equal(f.result.phase.value, 'paused', 'a lost reply must not go back to listening')
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again')
  assert.match(f.result.error.value, /recorded answer is kept/)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  assert.ok(!f.calls.includes('end'), 'the exam clock must not throw the kept recording away')
  reply = () => { throw refused(502, 'SprintForge could not be reached.') } // the edge: gateway not answering
  await f.result.recoverMedia()
  assert.equal(f.result.phase.value, 'paused')
  reply = () => ({ ...nextLine(6), answer_replayed: true }) // the first upload had been saved: the gateway replays it
  await f.result.recoverMedia()
  assert.equal(sent.length, 3)
  for (const again of sent.slice(1)) {
    assert.equal(again.blob, sent[0].blob)
    assert.equal(again.id, sent[0].id)
    assert.deepEqual(again.guard, sent[0].guard)
  }
  assert.equal(sent[0].guard.expectedTurn, 4)
  assert.equal(f.result.phase.value, 'listening')
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question')
  // the gateway answered and refused the next one (400): nothing is kept and the turn is handed back as before
  reply = () => { throw refused(400, 'Start a new session with recording consent before submitting spoken answers.') }
  f.result.apply({ session_id: 'test', audio_turn: 6, question_number: 2, question_total: 3 })
  f.result.deadlineAt.value = null
  await f.result.startRecording()
  await f.result.stopRecording()
  assert.equal(f.result.phase.value, 'listening')
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question')
  assert.notEqual(sent[3].guard.submissionId, sent[0].guard.submissionId)
})

test('hands-free: a lost reply does not open the microphone again until the kept answer is sent', async () => {
  const f = await fixture()
  const sent = []
  let reply = () => { throw lost() }
  f.api.answerAudio = async (id, blob, timedOut, guard) => { sent.push(guard); return reply() }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
  f.result.apply({ session_id: 'test', audio_turn: 6, question_number: 1, question_total: 3 })
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.voice.options.onSpeechStart()
  f.voice.finishNow()
  await settle()
  assert.equal(f.result.phase.value, 'paused')
  f.turnWatcher()()
  assert.equal(f.voice.listens, 1, 'no new turn while an answer waits to be sent again')
  reply = () => nextLine(8)
  await f.result.recoverMedia()
  await settle()
  assert.equal(sent.length, 2)
  assert.deepEqual(sent[1], sent[0])
  assert.equal(f.result.phase.value, 'listening')
  f.turnWatcher()() // in the page, the phase change runs this watcher
  assert.equal(f.voice.listens, 2)
})

test('a lost reply to a recording held for review is sent again and gets its draft back', async () => {
  const f = await fixture()
  const sent = []
  let reply = () => { throw lost() }
  f.api.answerDraft = async (id, blob, guard) => { sent.push({ blob, guard }); return reply() }
  await holdToTalk(f, { redos: 1 })
  await f.result.stopRecording()
  assert.equal(f.result.phase.value, 'paused')
  assert.equal(f.result.draft.value, null)
  reply = () => ({ session_id: 'test', draft_id: 'held-1', transcript: null, redos_left: 1, review_seconds: 30 })
  await f.result.recoverMedia()
  assert.equal(sent.length, 2)
  assert.equal(sent[1].blob, sent[0].blob)
  assert.deepEqual(sent[1].guard, sent[0].guard)
  assert.equal(f.result.phase.value, 'reviewing')
  assert.equal(f.result.draft.value.id, 'held-1')
})

// Codex council re-vote, BLOCKING (draft), 2026-11-24: the reply to a held recording is lost, and its retry comes back
// nothing_heard (an older gateway, or the first upload still being transcribed). The page used to release the blob, and
// the draft the gateway held then refused every new recording. A retry that hears nothing keeps the recording for one
// more send; only a second nothing_heard for the same submission (the gateway checked under its lock that it holds no
// draft for it) hands the turn back.
test('a retried recording held for review is kept when the gateway hears nothing in it', async () => {
  const unheard = () => ({ ...nextLine(4), utterance: '', transcript: '', nothing_heard: true })
  const f = await fixture()
  const sent = []
  let reply = () => { throw lost() }
  f.api.answerDraft = async (id, blob, guard) => { sent.push({ blob, guard }); return reply() }
  await holdToTalk(f, { redos: 1 })
  await f.result.stopRecording()
  assert.equal(f.result.phase.value, 'paused')
  reply = unheard
  await f.result.recoverMedia()
  assert.equal(f.result.phase.value, 'paused', 'a retry that heard nothing must not release the recording')
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again')
  assert.match(f.result.error.value, /recorded answer is kept/)
  reply = () => ({ session_id: 'test', draft_id: 'held-1', transcript: null, redos_left: 1, review_seconds: 30 })
  await f.result.recoverMedia()
  assert.equal(sent.length, 3)
  for (const again of sent.slice(1)) {
    assert.equal(again.blob, sent[0].blob)
    assert.deepEqual(again.guard, sent[0].guard)
  }
  assert.equal(f.result.phase.value, 'reviewing')
  assert.equal(f.result.draft.value.id, 'held-1')

  // a second nothing_heard for the same submission is the gateway's answer: the turn is handed back
  const g = await fixture()
  let replyG = () => { throw lost() }
  g.api.answerDraft = async () => replyG()
  await holdToTalk(g, { redos: 1 })
  await g.result.stopRecording()
  replyG = unheard
  await g.result.recoverMedia()
  assert.equal(g.result.phase.value, 'paused')
  await g.result.recoverMedia()
  assert.equal(g.result.phase.value, 'listening')
  assert.equal(g.result.reconnectLabel.value, 'Reconnect and repeat the question')
  assert.equal(g.result.draft.value, null)

  // a first upload that heard nothing hands the turn back at once, as before
  const h = await fixture()
  h.api.answerDraft = async () => unheard()
  await holdToTalk(h, { redos: 1 })
  await h.result.stopRecording()
  assert.equal(h.result.phase.value, 'listening')
  assert.equal(h.result.reconnectLabel.value, 'Reconnect and repeat the question')
})

for (const action of ['submit', 'redo']) {
  test(`a held recording whose turn is over is dropped on ${action}, and the page catches up`, async () => {
    const f = await fixture()
    const refreshed = []
    f.api.repeat = f.api.reconnect = async () => { refreshed.push('repeat'); return nextLine(9) }
    f.api.submitDraft = f.api.redoDraft = async () => { throw stale() }
    f.result.sessionId.value = 'test'
    f.result.draft.value = { id: 'held', transcript: 'Invented answer' }
    f.result.phase.value = 'reviewing'
    await (action === 'submit' ? f.result.submitDraft() : f.result.redoAnswer())
    await settle()
    assert.equal(f.result.draft.value, null)
    assert.deepEqual(refreshed, ['repeat'])
    assert.notEqual(f.result.phase.value, 'reviewing')
  })
}

test('hands-free: the answer time running out mid-answer sends it as timed out', async () => {
  const f = await fixture()
  const sent = []
  f.api.answerAudio = async (id, blob, timedOut) => { sent.push(timedOut); return { session_id: id, utterance: 'Next.', question_number: 2, question_total: 3 } }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.voice.options.onSpeechStart()
  await f.result.finishHandsFree(true)
  assert.deepEqual(sent, [true])
})

// council gate finding (2026-11-24): when the speech gate missed the student (spoke false), I'm done stayed disabled
// and the time limit sent an empty typed answer; the examiner's reply then closed the microphone and the recording
// was thrown away. In the page the phase change to transcribing runs the turn watcher, which cancels the recording.
async function handsFreeUnheard(f, { timeLimit = 60 } = {}) {
  const sent = { audio: [], text: [] }
  const reply = () => { f.turnWatcher()(); return { session_id: 'test', utterance: 'Next.', question_number: 2, question_total: 3 } }
  f.api.answerAudio = async (id, blob, timedOut) => { sent.audio.push({ blob, timedOut }); return { ...reply(), transcript: 'Invented answer', timed_out: timedOut } }
  f.api.answerText = async (id, text, timedOut) => { sent.text.push({ text, timedOut }); return reply() }
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free', timeLimit }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.voice.spoke = false
  return sent
}

test('hands-free: at the time limit a recording the speech gate never heard is sent as a timed-out spoken answer', async () => {
  const f = await fixture()
  const sent = await handsFreeUnheard(f)
  f.voice.options.onRecording?.(true) // the recorder runs; the student talks, but the gate never says "start"
  assert.equal(f.result.phase.value, 'listening')
  await f.result.answerTimeUp()
  await settle()
  assert.deepEqual(sent.text, [], 'no empty typed answer in place of the recording')
  assert.equal(sent.audio.length, 1)
  assert.equal(sent.audio[0].timedOut, true)
  assert.ok(sent.audio[0].blob.size > 0)
})

test("hands-free: I'm done is enabled while the recorder runs, even before the gate hears speech, and sends the recording", async () => {
  const f = await fixture()
  const sent = await handsFreeUnheard(f)
  assert.equal(f.result.canFinishHandsFree.value, false, 'nothing recorded yet (the microphone is still being opened)')
  f.voice.options.onRecording(true)
  assert.equal(f.result.canFinishHandsFree.value, true)
  await f.result.finishHandsFree()
  await settle()
  assert.deepEqual(sent.text, [])
  assert.deepEqual(sent.audio.map(({ timedOut }) => timedOut), [false])
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  assert.match(file, /:disabled="!canFinishHandsFree" @click="finishHandsFree\(\)">I'm done</)
})

test('hands-free: at the time limit a typed draft is still sent when the gate heard nothing, and with no recorder the turn moves on', async () => {
  let f = await fixture()
  let sent = await handsFreeUnheard(f)
  f.voice.options.onRecording(true)
  f.result.typed.value = 'An invented typed answer'
  await f.result.answerTimeUp()
  await settle()
  assert.deepEqual(sent.text, [{ text: 'An invented typed answer', timedOut: true }])
  assert.deepEqual(sent.audio, [])
  f = await fixture()
  sent = await handsFreeUnheard(f) // the microphone never started recording (permission still pending)
  await f.result.answerTimeUp()
  await settle()
  assert.deepEqual(sent.text, [{ text: '', timedOut: true }])
  assert.deepEqual(sent.audio, [])
})

// council runtime-answers MAJOR (2026-11-24): a recording the speech gate never heard (spoke false) is still sent,
// because the gate misses quiet real speech, but it is marked gate_unheard so the gateway transcribes speech only
// (silence then saves as no answer, not a made-up "You"). A turn the gate heard is not marked.
test('hands-free: a recording the speech gate never heard is marked gate_unheard, one it heard is not', async () => {
  for (const [spoke, timedOut, marked] of [[false, true, true], [false, false, true], [true, true, false], [true, false, false]]) {
    const f = await fixture()
    const guards = []
    f.api.answerAudio = async (id, blob, out, guard) => { guards.push({ out, guard }); return { session_id: id, utterance: 'Next.', question_number: 2, question_total: 3, transcript: null } }
    f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
    f.result.sessionId.value = 'test'
    f.result.phase.value = 'listening'
    f.turnWatcher()()
    f.voice.spoke = spoke
    f.voice.options.onRecording(true)
    if (spoke) f.voice.options.onSpeechStart()
    if (timedOut) await f.result.answerTimeUp()
    else await f.result.finishHandsFree()
    await settle()
    assert.equal(guards.length, 1, `spoke ${spoke}, timed out ${timedOut}`)
    assert.equal(guards[0].out, timedOut)
    assert.equal(guards[0].guard.gateUnheard === true, marked, `spoke ${spoke}, timed out ${timedOut}`)
    assert.ok(guards[0].guard.submissionId)
  }
})

test('api: gate_unheard reaches the gateway query only when the page marks the upload', async () => {
  const audioGuard = audioGuardFrom(await readFile(new URL('./api.js', import.meta.url), 'utf8'))
  assert.equal(audioGuard({ submissionId: 'a-1', expectedTurn: 2 }), '&submission_id=a-1&expected_turn=2')
  assert.equal(audioGuard({ submissionId: 'a-1', expectedTurn: 2, gateUnheard: false }), '&submission_id=a-1&expected_turn=2')
  assert.equal(audioGuard({ submissionId: 'a-1', expectedTurn: 2, gateUnheard: true }), '&submission_id=a-1&expected_turn=2&gate_unheard=1')
})

test('hands-free: the microphone closes when the turn ends, and the space bar does nothing', async () => {
  const f = await fixture()
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  f.result.phase.value = 'speaking'
  f.turnWatcher()()
  assert.ok(f.voice.cancels >= 1)
  let prevented = false
  f.result.onKey({ code: 'Space', type: 'keydown', target: {}, preventDefault: () => { prevented = true } })
  assert.equal(prevented, false)
  assert.match(f.result.micNotice.value, /turns on by itself during your turn/)
})

test('a gateway that predates the setting is hold to talk', async () => {
  const f = await fixture()
  assert.equal(f.result.setup.value.answerStyle, 'hold')
  assert.equal(f.result.handsFree.value, false)
  assert.match(f.result.micNotice.value, /only while you hold the answer button/)
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.turnWatcher()()
  assert.equal(f.voice.listens, 0)
})

// Index cards: a table of face-down cards; the student flips one, answers it and its follow-up, then picks again
const board = (current, done = []) => ({
  cards: Array.from({ length: 25 }, (_, i) => ({ number: i + 1, state: i + 1 === current ? 'current' : done.includes(i + 1) ? 'done' : 'down',
    ...(i + 1 === current || done.includes(i + 1) ? { text: `Question on card ${i + 1}?` } : {}) })),
  choosing: current === null, answered: done.length, target: 3, current
})
test('index cards: no answering and no answer clock while the student picks a card', async () => {
  const f = await fixture()
  f.result.setup.value.timeLimit = 60
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: false, utterance: 'Pick any card to begin.', board: board(null) })
  f.result.phase.value = 'listening'
  assert.equal(f.result.choosingCard.value, true)
  assert.equal(f.result.canAnswer.value, false)
  assert.equal(f.result.answerClockRunning.value, false)
  assert.match(f.result.statusText.value, /Pick any card/)
  assert.equal(f.result.progress.value.total, 3)
})
test('index cards: flipping a card asks its question and opens the turn', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: false, utterance: 'Pick any card to begin.', board: board(null) })
  f.result.phase.value = 'speaking' // the student may pick while the examiner is still inviting them to
  let asked = null
  f.api.flipCard = async (sid, number) => { asked = [sid, number]; return { session_id: 'test', question_number: 1, question_total: 3,
    done: false, utterance: 'Question on card 7?', board: board(7) } }
  await f.result.flipCard(7)
  assert.deepEqual(asked, ['test', 7])
  assert.equal(f.result.revealing.value, 7) // the card stays on the table for a moment, face up
  assert.equal(f.result.currentCard.value.text, 'Question on card 7?')
  assert.equal(f.result.choosingCard.value, false)
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(f.result.phase.value, 'listening')
  assert.equal(f.result.canAnswer.value, true)
  await f.result.flipCard(8) // a second click on another card while one is flipped does nothing
  assert.deepEqual(asked, ['test', 7])
})
test('index cards: a refused flip keeps the table and shows why', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', question_number: 2, question_total: 3, done: false, utterance: 'Pick your next card.', board: board(null, [3]) })
  f.result.phase.value = 'listening'
  f.api.flipCard = async () => { throw new Error('That card is already done. Pick a card that is still face down.') }
  await f.result.flipCard(3)
  assert.match(f.result.error.value, /already done/)
  assert.equal(f.result.revealing.value, null)
  assert.equal(f.result.choosingCard.value, true)
})
test('index cards: the stage says "Pick a card" while choosing, and display choices start off and stay local', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: false, utterance: 'Pick any card to begin.', board: board(null) })
  f.result.phase.value = 'listening'
  assert.equal(f.result.frameLabel.value, 'Pick a card')
  assert.equal(f.result.cardContrast.value, false)
  assert.equal(f.result.cardLarge.value, false)
  f.result.cardContrast.value = true
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: false, utterance: 'Question on card 2?', board: board(2) })
  assert.equal(f.result.cardContrast.value, true) // a new state from the server never resets the student's choice
  assert.equal(f.result.frameLabel.value, 'Your turn')
})
test('other modes: no table, normal labels', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 5, done: false, utterance: 'First question?' })
  f.result.phase.value = 'listening'
  assert.equal(f.result.board.value, null)
  assert.equal(f.result.choosingCard.value, false)
  assert.equal(f.result.frameLabel.value, 'Your turn')
  assert.equal(f.result.canAnswer.value, true)
})

// ---- the live examiner's picture is never still (2026-11-10) ----
test('live video: the picture sways all the time and takes a posture for each part of the turn', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const template = file.split('<script setup>')[0]
  // the stream still lands in the element the avatar link is given, inside the two moving layers
  assert.match(template, /<div v-if="!isStatic" class="live-video" :class="`is-\$\{spriteState\}`">\s*<div class="live-pose">\s*<video ref="videoEl" autoplay playsinline @loadeddata="videoReady = true"><\/video>/)
  assert.match(template, /<\/div>\s*<\/div>\s*<template v-else>/)
  const css = file.split('<style scoped>')[1]
  const posture = (selector) => {
    const rule = css.match(new RegExp(`${selector.replace(/[.]/g, '\.')} \{ ([^}]*)\}`))
    assert.ok(rule, `no rule for ${selector}`)
    const found = rule[1].match(/transform: translateY\(([\d.]+)%\) scale\(([\d.]+)\) rotate\((-?[\d.]+)deg\);/)
    assert.ok(found, `${selector} must use translateY() scale() rotate(), the same list in every posture`)
    return { push: Number(found[1]) / 100, scale: Number(found[2]), tilt: Math.abs(Number(found[3])), rule: rule[1] }
  }
  const postures = { rest: posture('.live-pose'), listen: posture('.live-video.is-listen .live-pose'),
    think: posture('.live-video.is-think .live-pose'), talk: posture('.live-video.is-talk .live-pose') }
  const sway = Number(css.match(/@keyframes live-sway \{ from \{ rotate: -([\d.]+)deg; \} to \{ rotate: ([\d.]+)deg; \} \}/)[2])
  const breathe = Number(css.match(/@keyframes live-breathe \{ from \{ scale: 1; \} to \{ scale: ([\d.]+); \} \}/)[1])
  const drift = Number(css.match(/@keyframes live-drift \{ from \{ translate: -([\d.]+)% 0; \} to \{ translate: ([\d.]+)% [\d.]+%; \} \}/)[2]) / 100
  assert.ok(sway >= 0.3 && breathe > 1 && drift > 0, 'the picture has to move visibly while nothing else happens')
  assert.match(css, /\.live-pose video \{[^}]*animation: live-sway [^;]*infinite alternate, live-breathe [^;]*infinite alternate, live-drift [^;]*infinite alternate;/)
  const rad = (deg) => deg * Math.PI / 180
  for (const [name, p] of Object.entries(postures)) {
    const tilt = rad(sway + p.tilt)
    // sides: a 3:4 picture tilted about its bottom centre moves its top corners sideways by 4/3 of the tilt (in widths)
    assert.ok((p.scale - 1) / 2 >= (4 / 3) * tilt + drift, `${name}: the tilted picture must still cover the sides of its box`)
    // bottom: the tilt lifts a bottom corner by scale * 3/8 * tilt (in heights); the push down has to cover it
    assert.ok(p.push >= p.scale * breathe * 0.375 * tilt, `${name}: the tilted picture must still cover the bottom of its box`)
    // the disclosure line the backend draws on the frame is at most 92% of the frame wide: it must stay inside
    assert.ok(0.46 * p.scale * breathe + drift <= 0.5, `${name}: the on-frame disclosure text must not be cut off`)
  }
  assert.ok(postures.listen.scale > postures.rest.scale, 'he leans in while the student answers')
  assert.match(postures.listen.rule, /--nod-amp: 0\.5%/) // the nod itself runs in every state (see the nod easing test)
  assert.notEqual(postures.think.tilt, postures.rest.tilt)
  assert.match(css, /@media \(prefers-reduced-motion: reduce\) \{ \.live-pose, \.live-pose video \{ animation: none; transition: none; \} \}/)
})
test('live video: the posture follows the turn', async () => {
  const f = await fixture()
  const state = () => f.result.spriteState.value
  f.result.phase.value = 'connecting'
  assert.equal(state(), 'idle')
  f.result.phase.value = 'speaking'
  assert.equal(state(), 'think') // the next line is still being prepared
  f.result.voiceStarted.value = true
  assert.equal(state(), 'talk')
  for (const phase of ['listening', 'recording', 'reviewing']) {
    f.result.phase.value = phase
    assert.equal(state(), 'listen')
  }
  f.result.phase.value = 'transcribing' // the answer is in: he thinks, he does not freeze
  assert.equal(state(), 'think')
})

// ---- the stage fits the window (2026-11-11): the picture takes what is left under the banner, so the question text
// and the controls are on screen without scrolling ----
test('stage: the frame height comes from --stage-h, not a fixed 70vh', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const css = file.split('<style scoped>')[1]
  assert.ok(css.includes('--stage-h: clamp('))
  assert.ok(!file.includes('height: min(70vh, 75cqw)'))
  assert.match(css, /\.frame \{[^}]*height: min\(var\(--stage-h\), 75cqw\);[^}]*max-width: calc\(var\(--stage-h\) \* 16 \/ 9\);/)
  assert.match(css, /\.live\.call \.stage \{ --stage-h: clamp\(/) // hands-free leaves room for the call bar too
  // the question text is as wide as the picture, but never narrower than 640 px: under a picture at its smallest
  // (462 px wide) a long question wrapped to five lines and pushed the controls below the window
  assert.match(css, /\.caption \{ max-width: max\(calc\(var\(--stage-h\) \* 16 \/ 9\), 640px\);/)
})
// Index cards: the card and the table of cards fill the frame, but their text is sized from the stage column's
// width (cqw in IndexCardFull.vue and IndexCardBoard.vue), not from the frame. A shorter frame left a card with
// room for about five lines at laptop size. So a stage that holds cards keeps the full 70vh it always had.
test('stage: an Index cards exam keeps the full-height frame', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const template = file.split('<script setup>')[0]
  assert.ok(template.includes('<div class="stage" :class="{ cards: board }">'))
  const css = file.split('<style scoped>')[1]
  const rule = '.live .stage.cards { --stage-h: 70vh; }'
  assert.ok(css.includes(rule))
  // after both fitted heights, with the same weight as the hands-free rule, so it wins in a hands-free cards exam too
  assert.ok(css.indexOf(rule) > css.indexOf('.live.call .stage { --stage-h: clamp('))
  const card = await readFile(new URL('./IndexCardFull.vue', import.meta.url), 'utf8')
  assert.match(card, /font-size: clamp\(17px, 4\.3cqw, 42px\)/) // the reason: this is the column's width, not the card's
  const f = await fixture()
  assert.equal(Boolean(f.result.board.value), false) // an ordinary exam has no board, so its stage is fitted
})

// ---- End exam asks first, and a refresh warns (2026-11-11) ----
test('End exam asks first: only "Yes, end the exam" sends the end request', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  await f.result.askEnd()
  assert.equal(f.result.confirmingEnd.value, true)
  await settle()
  assert.ok(!f.calls.includes('end'), 'asking is not ending')
  f.result.onEndKey({ key: 'Escape' }) // Escape is the same as Keep going
  assert.equal(f.result.confirmingEnd.value, false)
  assert.ok(!f.calls.includes('end'))
  await f.result.askEnd()
  f.result.confirmEnd()
  await settle()
  assert.equal(f.result.confirmingEnd.value, false)
  assert.ok(f.calls.includes('end'))
})
test('End exam: the template never ends the exam straight from an End button', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const template = file.split('<script setup>')[0]
  assert.doesNotMatch(template, /@click="endSession/)
  assert.equal((template.match(/@click="askEnd">End exam</g) || []).length, 2) // the call bar and the answer desk
  assert.equal((template.match(/Yes, end the exam/g) || []).length, 2)
  assert.equal((template.match(/role="group" aria-live="polite"/g) || []).length, 2)
  assert.ok(template.includes('End the exam now? You cannot come back to it.'))
  assert.ok(template.includes('Keep going'))
  assert.doesNotMatch(template, /Session complete|Start a new session/)
  assert.ok(template.includes('Start over for the next student'))
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /window\.addEventListener\('beforeunload', warnBeforeLeaving\)/)
  assert.match(script, /window\.removeEventListener\('beforeunload', warnBeforeLeaving\)/)
})
test('a refresh warns only while an exam is running', async () => {
  const f = await fixture()
  const leave = () => { const event = { prevented: false, preventDefault() { this.prevented = true } }; f.result.warnBeforeLeaving(event); return event }
  f.mocks.examActive.value = false
  assert.deepEqual([leave().prevented, leave().returnValue], [false, undefined])
  f.mocks.examActive.value = true
  assert.deepEqual([leave().prevented, leave().returnValue], [true, ''])
})
test('the end screen keeps the reason the server gave', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: true, ended_reason: 'Ended from the screen.' })
  assert.equal(f.result.endedReason.value, 'Ended from the screen.')
  assert.match(studentGuards.endedLine(f.result.endedReason.value), /^You ended the exam early/)
  f.result.apply({ session_id: 'test', question_number: 1, question_total: 3, done: true }) // Demo mode sends no reason
  assert.equal(f.result.endedReason.value, null)
})

// ---- a failed send keeps what the student typed; typed answers are echoed (2026-11-11) ----
test('a typed answer that could not be sent goes back into the box with a plain message', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.api.answerText = async () => { throw new Error('SprintForge could not be reached. Wait a few seconds and try again. If it keeps happening, tell your professor.') }
  f.result.typed.value = '  An invented answer about sprints.  '
  f.result.sendTyped()
  assert.equal(f.result.typed.value, '') // cleared while it is on its way
  await settle()
  assert.equal(f.result.typed.value, 'An invented answer about sprints.')
  assert.match(f.result.error.value, /^SprintForge could not be reached\./)
  assert.equal(f.result.heard.value, '') // nothing is shown as sent
  assert.equal(f.result.phase.value, 'listening')
})
test('a typed answer retried after a lost reply keeps its submission id and turn; a stale turn refreshes instead of resending', async () => {
  const f = await fixture()
  f.result.apply({ session_id: 'test', audio_turn: 4, question_number: 1, question_total: 3 })
  f.result.phase.value = 'listening'
  const sent = []
  f.api.answerText = async (...args) => { sent.push(args); throw new Error('lost reply') }
  f.result.typed.value = 'Answer to question one.'
  await f.result.sendTyped()
  assert.equal(f.result.typed.value, 'Answer to question one.') // restored for a retry
  f.result.phase.value = 'listening'
  await f.result.sendTyped() // the student presses Send again with the same text
  assert.equal(sent.length, 2)
  assert.equal(sent[0][3].expectedTurn, 4)
  assert.ok(sent[0][3].submissionId)
  assert.deepEqual(sent[1][3], sent[0][3]) // same id, same turn: the gateway can replay the saved answer
  // the gateway moved on and refuses the retry: the page catches up and does not put the text back
  const refreshed = []
  f.api.repeat = async () => { refreshed.push('repeat'); return { session_id: 'test', audio_turn: 7, question_number: 2, question_total: 3, utterance: 'Question two.' } }
  f.api.answerText = async () => { throw Object.assign(new Error('That answer was for an earlier question.'), { code: 'stale_turn' }) }
  f.result.phase.value = 'listening'
  await f.result.sendTyped()
  await settle()
  assert.deepEqual(refreshed, ['repeat'])
  assert.equal(f.result.typed.value, '')
})
test('a failed send never overwrites newer text in the box', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.api.answerText = async () => { f.result.typed.value = 'Newer text'; throw new Error('Network error') }
  f.result.typed.value = 'Older text'
  f.result.sendTyped()
  await settle()
  assert.equal(f.result.typed.value, 'Newer text')
})
test('a typed answer is echoed as "You typed" even with the transcript off, until the next answer starts', async () => {
  const f = await fixture()
  f.result.setup.value = { ...f.result.setup.value, showTranscript: false }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  f.api.answerText = async () => ({ session_id: 'test', utterance: 'Next question.', question_number: 2, question_total: 3 })
  f.result.typed.value = 'An invented typed answer.'
  f.result.sendTyped()
  await settle()
  assert.equal(f.result.lastInput.value, 'typed')
  assert.equal(f.result.heard.value, 'An invented typed answer.') // the reply carries no transcript: the echo stays
  assert.equal(f.result.heardVisible.value, true)
  await f.result.startRecording() // the next spoken answer starts
  assert.equal(f.result.phase.value, 'recording')
  assert.equal(f.result.heard.value, '')
  assert.equal(f.result.lastInput.value, 'spoken')
  f.result.heard.value = 'A spoken answer' // with the transcript off, what was heard stays hidden
  assert.equal(f.result.heardVisible.value, false)
})
test('losing the window while recording says why the recording stopped', async () => {
  const f = await fixture()
  f.result.phase.value = 'recording'
  f.result.cancelMicrophone()
  assert.match(f.result.error.value, /^The recording stopped because this window lost focus\./)
  f.result.error.value = ''
  f.result.cancelMicrophone() // not recording: nothing to explain
  assert.equal(f.result.error.value, '')
})
test('typed answers: the template says who typed, labels the box and explains a greyed Send', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const template = file.split('<script setup>')[0]
  assert.ok(template.includes("{{ lastInput === 'typed' ? 'You typed' : 'We heard' }}"))
  assert.equal((template.match(/aria-label="Type your answer"/g) || []).length, 2)
  // why Send is greyed: one rule (sendHintText in studentGuards.js) for both layouts, never a fixed sentence
  assert.ok(template.includes('<p v-if="typing && sendHint" class="hint send-hint">{{ sendHint }}</p>')) // hands-free
  assert.ok(template.includes('<p v-if="sendHint" class="hint send-hint">{{ sendHint }}</p>')) // inside "Type your answer instead"
  assert.ok(!template.includes('You can send once the examiner has finished.'))
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'speaking'
  assert.equal(f.result.sendHint.value, 'You can send once the examiner has finished.')
  f.result.phase.value = 'listening'
  assert.equal(f.result.sendHint.value, '') // Send works: nothing to explain
  f.result.phase.value = 'reviewing'
  assert.equal(f.result.sendHint.value, 'Submit or redo your recording first.')
  f.result.phase.value = 'paused'
  assert.equal(f.result.sendHint.value, 'You can send after you reconnect.')
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /send\(typedRequest\(text\), \{ restoreTyped: text \}\)/)
  assert.match(script, /if \(restoreTyped && !typed\.value\) \{[^}]*typed\.value = restoreTyped/)
  assert.match(script, /const heardVisible = computed\([^;]*lastInput\.value === 'typed'/)
})

// ---- hold to answer and the space bar (2026-11-11) ----
test('the space bar answers only during the student\'s turn and is not taken from the rest of the page', async () => {
  const f = await fixture()
  const press = (type, target = { tagName: 'BODY', getAttribute: () => null }) => {
    const event = { code: 'Space', type, target, prevented: false, preventDefault() { this.prevented = true } }
    f.result.onKey(event)
    return event.prevented
  }
  assert.equal(press('keydown'), false) // the intro: Space scrolls the page, as in any page
  assert.equal(f.result.phase.value, 'intro')
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  assert.equal(press('keydown', { tagName: 'SUMMARY', getAttribute: () => null }), false) // toggles "Type your answer instead"
  assert.equal(press('keydown', { tagName: 'AUDIO', getAttribute: () => null }), false)
  assert.equal(press('keydown', { tagName: 'DIV', getAttribute: () => 'button' }), false)
  assert.equal(f.result.phase.value, 'listening')
  assert.equal(press('keydown'), true)
  await settle()
  assert.equal(f.result.phase.value, 'recording')
  assert.equal(press('keydown'), true) // already recording: a second press starts nothing, and does not scroll the page
  assert.equal(f.result.phase.value, 'recording')
  assert.equal(press('keyup'), true)
  await settle()
  assert.notEqual(f.result.phase.value, 'recording')
  // pressed a moment before the examiner finishes: nothing starts, and the page does not jump down
  f.result.phase.value = 'speaking'
  assert.equal(press('keydown'), true)
  await settle()
  assert.equal(f.result.phase.value, 'speaking')
  assert.equal(press('keyup'), false)
  f.result.phase.value = 'done'
  assert.equal(press('keydown'), false) // the exam is over: Space scrolls again
})
test('a quick tap of the space bar never leaves a recording running with nothing held', async () => {
  const f = await fixture()
  // the real microphone (microphone.js) over a device whose answer arrives late, as with the browser's permission prompt
  let allow
  let recorded = 0
  let cancels = 0
  const stream = { getTracks: () => [{ stop() {} }] }
  const devices = { getUserMedia: () => new Promise((done) => { allow = () => done(stream) }) }
  class Recorder {
    constructor(value) { this.stream = value; this.state = 'inactive' }
    start() { this.state = 'recording'; recorded += 1 }
    stop() { this.state = 'inactive'; queueMicrotask(() => this.onstop?.()) }
  }
  const real = createMicrophone(devices, Recorder)
  Object.assign(f.mocks.createMicrophone(), { start: real.start, finish: real.finish, cancel: () => { cancels += 1; real.cancel() } })
  const press = (type, target = { tagName: 'BODY', getAttribute: () => null }) => {
    const event = { code: 'Space', type, target, prevented: false, preventDefault() { this.prevented = true } }
    f.result.onKey(event)
    return event.prevented
  }
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  assert.equal(press('keydown'), true)
  assert.equal(f.result.phase.value, 'listening') // the microphone has not opened yet
  const before = cancels
  assert.equal(press('keyup'), true) // let go before it did: the release still belongs to the page
  assert.equal(cancels, before + 1)
  allow()
  await settle()
  assert.equal(f.result.phase.value, 'listening') // nothing is recording, and nothing says "Listening"
  assert.equal(recorded, 0)
  assert.equal(press('keyup'), false) // a stray release afterwards is the browser's again
  // letting go over a control still ends the hold (focus moved while the key was down)
  assert.equal(press('keydown'), true)
  assert.equal(press('keyup', { tagName: 'BUTTON', getAttribute: () => null }), true)
  allow()
  await settle()
  assert.equal(recorded, 0)
  // holding the key works as before
  assert.equal(press('keydown'), true)
  allow()
  await settle()
  assert.equal(f.result.phase.value, 'recording')
  assert.equal(recorded, 1)
  assert.equal(press('keyup'), true)
  await settle()
  assert.notEqual(f.result.phase.value, 'recording')
  // losing the window ends the hold too: the key's release may never reach the page
  f.result.phase.value = 'listening'
  assert.equal(press('keydown'), true)
  f.result.cancelMicrophone()
  allow()
  await settle()
  assert.equal(f.result.phase.value, 'listening')
  assert.equal(press('keyup'), false)
})
test('the answer button: pointer capture, a pressed state and the keyboard', async () => {
  const f = await fixture()
  f.result.sessionId.value = 'test'
  f.result.phase.value = 'listening'
  const captured = []
  f.result.onTalkDown({ pointerId: 7, currentTarget: { setPointerCapture: (id) => captured.push(id) } })
  await settle()
  assert.deepEqual(captured, [7])
  assert.equal(f.result.phase.value, 'recording')
  f.result.phase.value = 'listening'
  f.result.onTalkDown({ pointerId: 8, currentTarget: { setPointerCapture() { throw new Error('not supported') } } }) // an older browser still records
  await settle()
  assert.equal(f.result.phase.value, 'recording')
  f.result.phase.value = 'listening'
  f.result.onTalkKeyDown({ repeat: true }) // a held key repeats: only the first press starts
  await settle()
  assert.equal(f.result.phase.value, 'listening')
  f.result.onTalkKeyDown({ repeat: false })
  await settle()
  assert.equal(f.result.phase.value, 'recording')
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const button = file.split('class="talk"')[1].split('>')[0]
  for (const attribute of [':aria-pressed="phase === \'recording\'"', '@pointerdown.prevent="onTalkDown"', '@pointerup.prevent="stopRecording"',
    '@pointercancel="stopRecording"', '@keydown.space.prevent="onTalkKeyDown"', '@keydown.enter.prevent="onTalkKeyDown"',
    '@keyup.space.prevent="stopRecording"', '@keyup.enter.prevent="stopRecording"',
    ':aria-label="phase === \'recording\' ? \'Release to send your answer\' : \'Hold to answer\'"']) assert.ok(button.includes(attribute), attribute)
  assert.match(file, /setPointerCapture\(event\.pointerId\)/)
  assert.doesNotMatch(file, /var\(--sf-danger/)
  assert.doesNotMatch(await readFile(new URL('./SessionsTab.vue', import.meta.url), 'utf8'), /var\(--sf-danger/)
})
test('when the exam starts, focus moves to a hidden heading that names the examiner', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  assert.ok(file.includes('<h2 ref="liveHeading" class="sf-sr" tabindex="-1">Exam in progress with {{ persona }}</h2>'))
  const f = await fixture()
  let focused = 0
  f.result.liveHeading.value = { focus: () => { focused += 1 } }
  f.api.start = async () => ({ session_id: 'test', utterance: 'First question.', question_number: 1, question_total: 1 })
  await f.result.begin()
  await settle()
  assert.equal(focused, 1)
  assert.notEqual(f.result.phase.value, 'intro')
})

// ---- waiting is visible (2026-11-11) ----
test('the waiting line changes as the wait gets longer and starts over with each wait', async () => {
  const f = await fixture()
  const phaseWatcher = f.watchers.get(f.result.phase)
  const enter = (phase) => { f.result.phase.value = phase; phaseWatcher(phase) }
  const wait = (seconds) => { for (let i = 0; i < seconds; i += 1) f.result.tickClock() }
  enter('transcribing')
  assert.equal(f.result.statusText.value, 'Thanks. One moment.')
  wait(7)
  assert.equal(f.result.statusText.value, 'Thanks. One moment.')
  wait(1)
  assert.equal(f.result.statusText.value, 'Still working. The examiner is preparing the next step.')
  wait(17)
  assert.equal(f.result.statusText.value, 'This is taking longer than usual. Please wait. You do not need to answer again.')
  enter('listening') // the examiner answered: the count starts over, and time spent in a turn is not counted
  assert.equal(f.result.waitSeconds.value, 0)
  wait(30)
  assert.equal(f.result.waitSeconds.value, 0)
  enter('transcribing')
  assert.equal(f.result.statusText.value, 'Thanks. One moment.')
  enter('connecting')
  assert.equal(f.result.statusText.value, 'Starting the examiner. This can take up to a minute.')
  wait(20)
  assert.equal(f.result.statusText.value, 'Still starting the examiner. Please wait.')
  f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' } // the same lines in a hands-free exam
  enter('transcribing')
  wait(8)
  assert.equal(f.result.statusText.value, 'Still working. The examiner is preparing the next step.')
})
test('waiting: moving dots in both layouts, still under reduced motion, and no "Got it"', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  assert.ok(!file.includes('Got it. One moment.'))
  assert.ok(!file.includes('Getting the assessor ready.'))
  const template = file.split('<script setup>')[0]
  assert.equal((template.match(/<span v-if="waiting" class="wait-dots" aria-hidden="true"><i><\/i><i><\/i><i><\/i><\/span>/g) || []).length, 2)
  assert.match(template.split('class="call-mic"')[1].split('</div>')[0], /wait-dots/) // beside the hands-free label
  const css = file.split('<style scoped>')[1]
  assert.match(css, /@media \(prefers-reduced-motion: reduce\) \{ \.wait-dots i \{ animation: none; opacity: 0\.7; \} \}/)
  assert.match(css, /\.wait-dots i \{ width: 6px; height: 6px;/)
  assert.match(css, /\.wait-dots i:nth-child\(2\) \{ animation-delay: 0\.2s; \}/)
})

// ---- one name for the examiner and the exam, and the class server is not "this computer" (2026-11-11) ----
const page = (name) => readFile(new URL(`./${name}`, import.meta.url), 'utf8')
test('the student page says examiner and exam, never assessor, station or box', async () => {
  for (const name of ['StudentView.vue', 'useAvatarLink.js', 'directSpeech.js']) {
    const file = await page(name)
    assert.doesNotMatch(file, /assessor/i, name)
    assert.doesNotMatch(file, /\bstation\b/i, name)
    assert.doesNotMatch(file, /On the box/, name)
  }
  const file = await page('StudentView.vue')
  const template = file.split('<script setup>')[0]
  assert.doesNotMatch(template, /Practice session|Session complete/)
  assert.ok(template.includes("{{ setup.avatar ? setup.avatar.name : 'The examiner' }} will ask you"))
  assert.equal((template.match(/Card display \(optional\)/g) || []).length, 1) // the live panel's summary already says Card display
  assert.ok((await page('useAvatarLink.js')).includes('Close this window and open SprintForge again.'))
  const f = await fixture()
  f.result.phase.value = 'done'
  assert.equal(f.result.statusText.value, 'The exam is over.')
  f.result.phase.value = 'speaking'
  assert.match(f.result.statusText.value, /^The examiner is about to speak\./)
})
test('a lost connection shows one message, not two', async () => {
  const file = await page('StudentView.vue')
  const template = file.split('<script setup>')[0]
  assert.equal((template.match(/<p v-if="phase === 'paused' && !error" [^>]*role="alert">\{\{ pausedNote \}\}<\/p>/g) || []).length, 2)
  // the note names the button that is on screen, and both Reconnect buttons take their words from the same place
  assert.equal((template.match(/@click="recoverMedia">\{\{ reconnectLabel \}\}<\/button>/g) || []).length, 2)
  assert.ok(!file.includes('Press Reconnect to continue.'))
  const f = await fixture()
  f.result.sessionId.value = 'test'
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question')
  assert.equal(f.result.pausedNote.value, 'The connection to the examiner was lost. Your answers so far are saved and the exam clock keeps running. Press "Reconnect and repeat the question" to continue.')
  f.result.draft.value = { id: 'draft-1', transcript: 'Invented answer', url: '' }
  assert.equal(f.result.reconnectLabel.value, 'Reconnect to review answer')
  assert.match(f.result.pausedNote.value, /Press "Reconnect to review answer" to continue\.$/)
  f.result.draft.value = null
  f.result.phase.value = 'listening'
  f.result.pauseMedia() // a plain lost connection: the paused paragraph speaks, the error line stays empty
  assert.equal(f.result.phase.value, 'paused')
  assert.equal(f.result.error.value, '')
  f.result.phase.value = 'listening'
  f.result.pauseMedia('The question audio did not start. Reconnect and repeat it before answering.')
  assert.equal(f.result.error.value, 'The question audio did not start. Reconnect and repeat it before answering.') // its own reason, alone
})
test('on the class server nothing says "this computer"', async () => {
  const student = await page('StudentView.vue')
  assert.ok(student.includes("{{ BOX ? 'Your speech is transcribed on the class SprintForge server, which is not connected to the internet.' : 'Your speech is transcribed on this computer.' }}"))
  assert.match(student, /const BOX = import\.meta\.env\.VITE_SF_BOX === '1'/)
  const shell = await page('SprintForgeShell.vue')
  assert.ok(shell.includes("{{ BOX_BUILD ? 'Runs on the class server with no internet.' : 'Runs on this computer.' }} Nothing is graded automatically; the professor grades."))
  assert.doesNotMatch(shell, /<div class="mark" aria-label/) // a label on a plain div is ignored; the image inside has alt text
  assert.ok((await page('SetupTab.vue')).includes("{{ BOX ? 'Saved on the class server. The SprintForge team can read it.' : 'Saved only on this laptop.' }}"))
  const materials = await page('MaterialsPanel.vue')
  assert.ok(materials.includes("{{ BOX ? 'Stored on the class server' : 'Stays on this computer' }}"))
  assert.match(materials, /const BOX = import\.meta\.env\.VITE_SF_BOX === '1'/)
  const avatars = (await page('AvatarsTab.vue')).split('<script setup>')[0]
  // every "this computer" a professor reads in the Avatars tab has class server wording beside it
  const lines = avatars.split('\n').filter((line) => line.includes('this computer') && !line.trim().startsWith('<!--'))
  assert.equal(lines.length, 5)
  for (const line of lines) assert.match(line, /boxBuild \? '[^']*the class server/, line.trim())
  assert.equal((avatars.match(/where other professors can pick/g) || []).length, 3)
})
test('the chooser is written for students too: no shortcut, no docs file, no room number', async () => {
  const file = await page('RoleChooser.vue')
  assert.doesNotMatch(file, /docs\/launcher\.md|Room 2011|shortcut \}\}|ROOM_PROFESSOR_SHORTCUT/)
  const template = file.split('<script setup>')[0]
  assert.ok(template.includes('<span class="student-note">Take your oral exam</span>'))
  assert.ok(template.includes('<p class="note warn" v-if="!box">'))
  assert.ok(template.includes('class server address instead.'))
  assert.equal((template.match(/<p class="note/g) || []).length, 1) // only the development-copy warning is left
})

// ---- the intro explains itself (2026-11-11) ----
test('the intro says why Continue is greyed, and the same list disables the button', async () => {
  const f = await fixture()
  assert.deepEqual(f.result.missing.value, []) // the fixture filled everything in
  f.result.typedSignature.value = ' '
  f.result.ageAttested.value = false
  assert.deepEqual(f.result.missing.value, ['Type your full name as your signature.', 'Confirm you are 18 or older.'])
  f.result.jacNumber.value = '12345'
  assert.equal(f.result.missing.value[0], 'Enter all nine digits of your JAC card number.')
  f.result.setup.value = { ...f.result.setup.value, questions: 0 }
  assert.deepEqual(f.result.missing.value, ['This exam has no questions yet. Ask your professor.'])
  const template = (await page('StudentView.vue')).split('<script setup>')[0]
  assert.ok(template.includes(':disabled="missing.length > 0 || busy" @click="continueToConfirmation"'))
  assert.match(template, /<div v-if="!confirming && missing\.length" class="missing" role="status">\s*<p>Before you can continue:<\/p>\s*<ul><li v-for="step in missing\.slice\(0, 3\)"/)
  assert.ok(template.indexOf('Before you can continue:') > template.indexOf('@click="continueToConfirmation"')) // under the button
  assert.ok(template.includes('<p v-if="setup.questions === 0" class="lede">This exam has no questions yet. Ask your professor.</p>'))
  const hint = template.indexOf('Open the information above to unlock this box.')
  assert.ok(hint > 0 && hint < template.indexOf('<input v-model="consent" type="checkbox"')) // directly above the consent box
})
test('an exam that cannot be loaded says so at the top, with Try again', async () => {
  const f = await fixture()
  assert.equal(f.result.loadingSetup.value, false)
  assert.equal(f.result.setupFailed.value, false)
  const setup = f.api.setup
  let shown = 0
  f.result.setupAlert.value = { scrollIntoView: () => { shown += 1 } }
  f.api.setup = async () => { throw new Error('SprintForge could not be reached.') }
  const loading = f.result.loadSetup()
  assert.equal(f.result.loadingSetup.value, true) // "Loading your exam." while it is on its way
  assert.equal(await loading, undefined)
  await settle()
  assert.equal(f.result.loadingSetup.value, false)
  assert.equal(f.result.setupFailed.value, true)
  assert.equal(f.result.setupError.value, 'SprintForge could not be reached.')
  assert.equal(f.result.error.value, '') // one message, the alert at the top
  assert.equal(shown, 1)
  assert.deepEqual(f.result.missing.value, ['This exam has not loaded. Press Try again at the top of this page.'])
  f.result.sessionConsent.value = true
  await f.result.begin() // Start while the exam cannot be loaded: back to the card, no exam created
  await settle()
  assert.equal(f.result.phase.value, 'intro')
  assert.ok(!f.calls.includes('start'))
  assert.equal(shown, 3)
  f.api.setup = setup // the gateway is back: Try again loads the exam
  await f.result.loadSetup()
  assert.equal(f.result.setupFailed.value, false)
  assert.equal(f.result.setupError.value, '')
  assert.deepEqual(f.result.missing.value, [])
  const template = (await page('StudentView.vue')).split('<script setup>')[0]
  assert.match(template, /<section v-if="phase === 'intro' && loadingSetup" class="intro sf-card" role="status">\s*<p class="lede">Loading your exam\.<\/p>/)
  assert.match(template, /<div v-if="setupFailed" ref="setupAlert" class="setup-failed" role="alert">\s*<p>This exam could not be loaded\. Check that you are on the class network, then press Try again\.<\/p>/)
  assert.ok(template.includes('<button class="sf-btn small" @click="loadSetup">Try again</button>'))
  assert.ok(template.includes('<fieldset class="intro-form" :disabled="setupFailed">'))
  assert.ok(template.indexOf('class="setup-failed"') < template.indexOf('1. About your exam'))
})
test('an intro error is scrolled into view, and "no visible questions" is said in student words', async () => {
  const f = await fixture()
  const onError = f.watchers.get(f.result.error)
  let shown = []
  f.result.introError.value = { scrollIntoView: (options) => shown.push(options) }
  await onError('That name and JAC card number are not on the class list.')
  assert.deepEqual(shown, [{ block: 'center' }])
  await onError('') // cleared: nothing to show
  f.result.phase.value = 'listening'
  await onError('An error during the exam is already beside the controls')
  assert.equal(shown.length, 1)
  f.result.phase.value = 'intro'
  f.result.sessionConsent.value = true
  f.api.start = async () => { throw new Error('This exam has no visible questions yet. Add or unhide a question in Questions.') }
  await f.result.begin()
  assert.equal(f.result.error.value, 'This exam is not ready yet. Ask your professor.')
  assert.equal(f.result.phase.value, 'intro')
})
test('the alternative format can be undone and is offered as a small link, not beside Start', async () => {
  const f = await fixture()
  f.result.chooseAlternative()
  assert.equal(f.result.alternative.value, true)
  f.watchers.get(f.result.consent)(true) // the consent box is ticked again
  assert.equal(f.result.alternative.value, false)
  f.result.chooseAlternative()
  f.watchers.get(f.result.consent)(false) // unticking does not bring the exam back
  assert.equal(f.result.alternative.value, true)
  f.result.consent.value = true
  await f.result.continueToConfirmation()
  assert.equal(f.result.alternative.value, false)
  const template = (await page('StudentView.vue')).split('<script setup>')[0]
  const actions = template.split('<div class="intro-actions">')[1].split('</div>')[0]
  assert.doesNotMatch(actions, /chooseAlternative/)
  assert.equal((template.match(/<p class="alt-line"><button class="link-btn" @click="chooseAlternative">/g) || []).length, 2) // consent step and confirm step
  assert.match(template, /You chose the alternative format\. \{\{ privacy\?\.ui\?\.alternative_note/)
  assert.ok(template.includes('<button class="link-btn" @click="alternative = false">Go back to the exam</button>'))
})

// ---- the student picks the course and exam first ----
const TWO_EXAMS = { exams: [
  { course_id: 'inv-101', course_title: 'Invented 101', exam_id: 'midterm', exam_title: 'Midterm', mode: 'oral_exam', questions: 1, current: true },
  { course_id: 'demo', course_title: 'Demo exams', exam_id: 'interview', exam_title: 'Interview', mode: 'interview', answer_style: 'hands_free', questions: 4, current: false },
  { course_id: 'demo', course_title: 'Demo exams', exam_id: 'cards', exam_title: 'Cards', mode: 'index_cards', questions: 3, current: false }] }

test('the student chooses the exam first, and the choice goes with the preview, the check and the start', async () => {
  const f = await fixture()
  const seen = []
  const setup = f.api.setup
  f.api.studentExams = async () => TWO_EXAMS
  f.api.setup = async (choice) => { seen.push(['setup', choice]); return setup() }
  f.api.checkStudent = async (student, exam) => { seen.push(['check', exam]); return {} }
  f.api.start = async (payload) => { seen.push(['start', payload.exam]); throw new Error('stop here') }
  f.result.changeExam()
  await f.result.loadExams()
  assert.equal(f.result.choosingExam.value, true)
  assert.equal(f.result.loadingSetup.value, false)
  assert.deepEqual([f.result.pickedCourse.value, f.result.pickedExam.value], ['inv-101', 'midterm']) // the saved Setup's exam
  assert.deepEqual(seen, []) // nothing is loaded or checked before the student chooses
  f.result.pickedCourse.value = 'demo'
  f.result.pickCourse()
  assert.equal(f.result.pickedExam.value, 'interview') // another course: its first exam
  await f.result.confirmExam()
  assert.equal(f.result.choosingExam.value, false)
  await f.result.continueToConfirmation()
  assert.equal(f.result.confirming.value, true)
  f.result.sessionConsent.value = true
  await f.result.begin()
  const choice = { course_id: 'demo', exam_id: 'interview' }
  assert.deepEqual(seen, [['setup', choice], ['check', choice], ['setup', choice], ['start', choice]])
  f.result.changeExam() // back to the list: the confirmation is dropped, the names typed so far are kept
  assert.deepEqual([f.result.choosingExam.value, f.result.confirming.value, f.result.firstName.value], [true, false, 'Test'])
})

test('with one exam, no list or an older gateway the page loads the saved Setup as before', async () => {
  for (const studentExams of [async () => ({ exams: TWO_EXAMS.exams.slice(0, 1) }), async () => ({ exams: [] }),
    async () => { throw new Error('HTTP 404') }, undefined]) {
    const f = await fixture()
    const seen = []
    const setup = f.api.setup
    f.api.studentExams = studentExams
    f.api.setup = async (choice) => { seen.push(choice); return setup() }
    f.api.start = async (payload) => { seen.push('exam' in payload); throw new Error('stop here') }
    await f.result.loadExams()
    assert.equal(f.result.choosingExam.value, false)
    assert.equal(f.result.examChoice.value, null)
    await f.result.begin()
    assert.deepEqual(seen, [null, null, false]) // no choice is sent: the server uses the professor's Setup
  }
})

// ---- the submit-or-redo step shows what was heard, in text, when the exam's setting is on ----
test('the review step shows the text that was heard, labelled, whenever the server sent it', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const review = file.slice(file.indexOf('class="review" aria-labelledby="review-title"'), file.indexOf('class="review-actions"'))
  // the server withholds the text when "show the transcript to the student" is off for this session
  // (interview.py student_transcript), so the page shows it exactly when it has it
  assert.match(review, /<div v-if="draft\.transcript" class="review-heard">\s*<p class="heard-label">What we heard you say<\/p>\s*<p class="heard-text">\{\{ draft\.transcript \}\}<\/p>\s*<\/div>/)
  assert.doesNotMatch(review, /setup\.showTranscript/)
  assert.ok(review.indexOf('review-heard') < review.indexOf('<audio')) // read it, then listen, then Submit or Redo
})

test('a recorded answer held for review keeps the text the server heard, or none when it is withheld', async () => {
  for (const [transcript, shown] of [['Blue, on a clear day.', 'Blue, on a clear day.'], [null, null]]) {
    const f = await fixture()
    f.result.setup.value = { ...f.result.setup.value, redosAllowed: 1, showTranscript: false } // a stale preview does not matter
    f.result.sessionId.value = 'session-1'
    f.result.phase.value = 'thinking'
    f.api.answerDraft = async () => ({ draft_id: 'd1', transcript, redos_left: 1, review_seconds: 30 })
    await f.result.reviewRecording(new Blob(['audio']))
    assert.equal(f.result.phase.value, 'reviewing')
    assert.equal(f.result.draft.value.transcript, shown)
  }
})

test('hands-free opens the microphone soon after the examiner stops (owner, 2026-11-11)', async () => {
  const src = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const quiet = Number(/const TURN_QUIET_MS = (\d+)/.exec(src)?.[1])
  const poll = Number(/const TURN_POLL_MS = (\d+)/.exec(src)?.[1])
  assert.ok(quiet > 0 && quiet <= 600, 'quiet guard ' + quiet)
  assert.ok(poll > 0 && poll <= 200, 'poll ' + poll)
  assert.ok(!/quietSince > 1100/.test(src))
})

test('the professor\'s student view is a demo: no class-list check, and it starts on the demo route', async () => {
  const f = await fixture({ location: { pathname: '/', search: '?mode=live&demo=1', hash: '#/student', assign() {} } })
  assert.ok(!f.calls.includes('check')) // Continue asked the server nothing: a demo checks no class list
  await f.result.begin()
  assert.ok(f.calls.includes('demoStart'))
  assert.ok(!f.calls.includes('start'))
  const plain = await fixture()
  assert.ok(plain.calls.includes('check'))
  await plain.result.begin()
  assert.ok(plain.calls.includes('start') && !plain.calls.includes('demoStart'))
})

test('the demo banner says nothing is saved and offers Exit demo', async () => {
  const file = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  const template = file.split('<script setup>')[0]
  assert.ok(template.includes('<div v-if="professorDemo" class="demo-banner" role="status">'))
  assert.ok(template.includes('{{ DEMO_BANNER }}'))
  assert.ok(template.includes('@click="exitDemo">Exit demo</button>'))
  assert.equal(studentGuards.DEMO_BANNER, 'Demo: nothing is saved')
  const setupTab = await readFile(new URL('./SetupTab.vue', import.meta.url), 'utf8')
  assert.match(setupTab, /function openStudent\(\) \{\s*window\.location\.assign\(professorDemoUrl\(window\.location\)\)/)
})

test('the listening nod eases out instead of snapping when the examiner stops listening (owner, 2026-11-11)', async () => {
  const src = await readFile(new URL('./StudentView.vue', import.meta.url), 'utf8')
  assert.match(src, /@property --nod-amp/)
  const listen = /\.live-video\.is-listen \.live-pose \{([^}]*)\}/.exec(src)?.[1] || ''
  assert.ok(!/animation:/.test(listen), 'the nod animation must not be added and removed with the listening state')
  assert.match(listen, /--nod-amp: 0\.5%/)
  assert.match(src, /\.live-pose \{[^}]*animation: live-nod/)
  assert.match(src, /transition: transform 1100ms[^;]*--nod-amp/)
})


// Codex council re-vote 2 BLOCKING (exam expiry, 2026-11-24): when the whole exam's time ran out while a recording was
// running, the page sent End at once; in the page the phase change runs the turn watcher, which cancels the recording,
// so the answer was never uploaded. The End stand-in below runs the watcher the same way. Now the recording is sent
// first as a timed-out spoken answer for its own turn, and End only after it.
async function examExpiry(f, { done = true } = {}) {
  const order = []
  const audio = []
  f.api.answerAudio = async (id, blob, timedOut, guard) => {
    order.push('audio')
    audio.push({ blob, timedOut, guard })
    return { session_id: 'test', audio_turn: 5, utterance: done ? 'Time is up.' : 'Question two.', question_number: 2, question_total: 3, ...(done ? { done: true } : { seconds_left: 0 }) }
  }
  f.api.end = async () => { order.push('end'); f.turnWatcher()(); return { session_id: 'test', done: true } }
  f.api.answerText = async (id, text, timedOut) => { order.push(`text:${text}:${timedOut}`); return { session_id: 'test', done: true } }
  return { order, audio }
}
const expire = async (f) => { f.result.deadlineAt.value = Date.now() - 1; f.result.tickClock(); await settle(); await settle() }

for (const spoke of [false, true]) {
  test(`exam expiry: a hands-free recording (gate heard speech: ${spoke}) is uploaded as timed out before End`, async () => {
    const f = await fixture()
    const { order, audio } = await examExpiry(f)
    f.result.setup.value = { ...f.result.setup.value, answerStyle: 'hands_free' }
    f.result.apply({ session_id: 'test', audio_turn: 4, question_number: 1, question_total: 3, seconds_left: 30 })
    f.result.phase.value = 'listening'
    f.turnWatcher()()
    f.voice.spoke = spoke
    f.voice.options.onRecording(true)
    if (spoke) f.voice.options.onSpeechStart()
    await expire(f)
    assert.equal(audio.length, 1, 'the recording is uploaded, not cancelled')
    assert.equal(order[0], 'audio', 'the upload goes before any End')
    assert.equal(audio[0].timedOut, true)
    assert.equal(audio[0].guard.expectedTurn, 4)
    assert.ok(audio[0].guard.submissionId)
    assert.equal(audio[0].guard.gateUnheard === true, !spoke)
    assert.ok(!order.includes('end'), 'the reply closed the exam, so no End is needed')
    assert.equal(f.result.phase.value, 'done')
  })
}

test('exam expiry: a held answer button is uploaded as a timed-out answer for its turn, then End when the reply left the exam open', async () => {
  const f = await fixture()
  const { order, audio } = await examExpiry(f, { done: false })
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() + 30000
  assert.equal(f.result.phase.value, 'recording')
  await expire(f)
  assert.equal(audio.length, 1)
  assert.equal(audio[0].timedOut, true)
  assert.equal(audio[0].guard.expectedTurn, 4)
  assert.ok(audio[0].guard.submissionId)
  assert.equal(audio[0].guard.gateUnheard, false)
  f.result.tickClock() // the gateway's clock had a moment left and asked the next question: the page ends the exam now
  await settle()
  assert.deepEqual(order, ['audio', 'end'])
})

test('exam expiry with no recording sends End as before', async () => {
  for (const style of ['hands_free', 'hold']) {
    const f = await fixture()
    const { order } = await examExpiry(f)
    f.result.setup.value = { ...f.result.setup.value, answerStyle: style }
    f.result.apply({ session_id: 'test', audio_turn: 4, question_number: 1, question_total: 3, seconds_left: 30 })
    f.result.phase.value = 'listening'
    if (style === 'hands_free') f.turnWatcher()() // the microphone is still being opened: nothing recorded yet
    await expire(f)
    assert.deepEqual(order, ['end'], style)
  }
})

// Codex council re-vote 3 BLOCKING (end-discards, 2026-11-24): the 20 s bound used to abort the upload and drop the
// recording before End. Now End is sent after the bound but the recording stays kept (audioPending) until the gateway
// acknowledges the upload; the gateway's End waits for an upload it already received, so the upload's reply decides.
// Wait until the page has sent End (one EXAM_END_UPLOAD_MS bound), not for a fixed time: the fetch is aborted one
// bound later, and a fixed 50 ms wait against two 30 ms bounds left 10 ms of margin, so a slow run let the abort win
// and the test then finished an upload that was already settled (an unhandled rejection).
async function untilEnd(order) {
  const started = Date.now()
  while (!order.includes('end') && Date.now() - started < 2000) await new Promise((done) => setTimeout(done, 5))
}

function hangingUpload(f, order) {
  const upload = { signal: null, guards: [], finish: null }
  f.api.answerAudio = (id, blob, timedOut, guard, options = {}) => {
    order.push('audio')
    upload.guards.push(guard)
    upload.signal = options.signal
    return new Promise((resolve, reject) => {
      upload.finish = resolve
      options.signal?.addEventListener('abort', () => reject(lost()))
    })
  }
  return upload
}

test('exam expiry: after the bound End is sent but the upload is not aborted, and its reply still decides', async () => {
  const f = await fixture({ examEndUploadMs: 150 })
  const { order } = await examExpiry(f)
  const upload = hangingUpload(f, order)
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  await untilEnd(order)
  await settle()
  assert.deepEqual(order, ['audio', 'end'], 'End goes after the bound')
  assert.equal(upload.signal.aborted, false, 'the upload the gateway may be saving is not abandoned')
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again', 'the recording is still kept')
  upload.finish({ session_id: 'test', audio_turn: 6, utterance: 'Time is up.', done: true, question_number: 1, question_total: 3 })
  await settle(); await settle()
  assert.equal(f.result.phase.value, 'done')
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question', 'acknowledged: the recording is released')
})

test('exam expiry: an upload with no reply even after End is kept for "Send my answer again", and the resend is answered from the saved turn', async () => {
  const f = await fixture({ examEndUploadMs: 30 })
  const { order } = await examExpiry(f)
  const upload = hangingUpload(f, order)
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  await new Promise((done) => setTimeout(done, 120))
  await settle(); await settle()
  assert.ok(upload.signal.aborted, 'the page stops waiting only after End and a second bound')
  assert.equal(f.result.phase.value, 'paused')
  assert.match(f.result.error.value, /recorded answer is kept/)
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again')
  f.api.answerAudio = async (id, blob, timedOut, guard) => {
    order.push('resend')
    upload.guards.push(guard)
    return { session_id: 'test', audio_turn: 6, utterance: '', done: true, answer_replayed: true, question_number: 1, question_total: 3 }
  }
  await f.result.recoverMedia()
  await settle(); await settle()
  assert.equal(upload.guards[1].submissionId, upload.guards[0].submissionId, 'the same submission is sent again')
  assert.equal(f.result.phase.value, 'done')
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question')
  assert.deepEqual(order, ['audio', 'end', 'resend'])
})

// Round-3 verifier MAJOR (2026-11-24): the edge buffers the whole recording, so End can reach the gateway first and
// close the session; the upload that then arrives and cannot be added is refused with code exam_closed. Nothing was
// saved, so the page keeps the recording ("Send my answer again") and never ends itself over it.
const examClosed = () => Object.assign(new Error('This exam has already ended and that recording could not be added to it, so it was not saved. It is kept in this window.'), { code: 'exam_closed', status: 400 })

test('exam expiry: a resend refused because the exam closed without it keeps the recording', async () => {
  const f = await fixture({ examEndUploadMs: 30 })
  const { order } = await examExpiry(f)
  hangingUpload(f, order)
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  await new Promise((done) => setTimeout(done, 120))
  await settle(); await settle()
  f.api.answerAudio = async () => { order.push('resend'); throw examClosed() }
  await f.result.recoverMedia()
  await settle(); await settle()
  assert.deepEqual(order, ['audio', 'end', 'resend'], 'the page does not end itself over a recording it still holds')
  assert.equal(f.result.phase.value, 'paused')
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again', 'not saved, so the recording is kept')
  assert.match(f.result.error.value, /kept/)
})

test('exam expiry: End reached the gateway first and the upload is refused as exam_closed: the recording is kept', async () => {
  const f = await fixture({ examEndUploadMs: 150 })
  const { order } = await examExpiry(f)
  const upload = hangingUpload(f, order)
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  await untilEnd(order)
  await settle()
  assert.deepEqual(order, ['audio', 'end'])
  const pending = upload.finish
  f.api.answerAudio = async () => { order.push('resend'); throw examClosed() }
  // the slow upload finally reaches the gateway after End closed the session, and is refused
  pending.call(null, Promise.reject(examClosed()))
  await settle(); await settle()
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again', 'the refused recording is still kept')
  assert.equal(f.result.phase.value, 'paused')
  assert.deepEqual(order, ['audio', 'end'], 'no further End: the page waits for the student')
})

// Codex council re-vote 4 ("late-draft", 2026-11-24): a recording sent for review (draft=1) after the exam closed is
// refused as exam_closed and never saved, since a draft is only saved by Submit. The refusal says the recording is
// kept in this window, so the review path keeps it too instead of releasing it.
test('a recording sent for review after the exam closed is refused as exam_closed and kept in this window', async () => {
  const f = await fixture()
  f.result.setup.value = { ...f.result.setup.value, redosAllowed: 1 }
  f.result.sessionId.value = 'session-1'
  f.result.phase.value = 'thinking'
  let sent = 0
  f.api.answerDraft = async () => { sent += 1; throw examClosed() }
  await f.result.reviewRecording(new Blob(['audio']))
  await settle()
  assert.equal(sent, 1)
  assert.equal(f.result.draft.value, null, 'nothing is held for review')
  assert.equal(f.result.phase.value, 'paused')
  assert.equal(f.result.reconnectLabel.value, 'Send my answer again', 'not saved, so the recording is kept')
  assert.match(f.result.error.value, /kept/)
})

test('exam expiry: a late upload the gateway saved after End is acknowledged and released', async () => {
  const f = await fixture({ examEndUploadMs: 150 })
  const { order } = await examExpiry(f)
  const upload = hangingUpload(f, order)
  await holdToTalk(f)
  f.result.deadlineAt.value = Date.now() - 1
  f.result.tickClock()
  await untilEnd(order)
  await settle()
  upload.finish({ session_id: 'test', audio_turn: 7, utterance: '', done: true, answer_saved_after_close: true, question_number: 1, question_total: 3 })
  await settle(); await settle()
  assert.equal(f.result.phase.value, 'done')
  assert.equal(f.result.reconnectLabel.value, 'Reconnect and repeat the question')
})
