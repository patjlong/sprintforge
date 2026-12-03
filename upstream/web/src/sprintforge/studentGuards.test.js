import test from 'node:test'
import assert from 'node:assert/strict'
import { endedLine, examCourses, examRows, examsOf, examWords, missingSteps, needsExamChoice, sendHintText, spaceKeyAction, startingChoice, waitingText } from './studentGuards.js'

test('endedLine: the end screen says what actually happened', () => {
  assert.equal(endedLine('Ended from the screen.'), 'You ended the exam early. Your answers so far are saved for your professor.')
  assert.equal(endedLine('The student asked to stop.'), 'The exam stopped because you asked to stop. Your answers so far are saved for your professor.')
  assert.equal(endedLine('Ended by the professor.'), 'Your professor ended this exam. Your answers so far are saved.')
  assert.equal(endedLine('The time allowed ran out.'), 'The time for this exam ran out. Your answers are saved for your professor.')
  for (const other of [undefined, null, '', 'All questions asked.']) {
    assert.equal(endedLine(other), 'Thank you. Your professor will review your answers.') // Demo mode sends no reason
  }
})

test('spaceKeyAction: Space answers only during the student\'s turn and is never taken from a control', () => {
  const turn = { code: 'Space', repeat: false, type: 'keydown', tag: 'BODY', role: null, editable: false, handsFree: false, phase: 'listening', canAnswer: true, held: false }
  const cases = [
    ['the intro: Space scrolls the page', { phase: 'intro', canAnswer: false }, null],
    ['your turn, on the page body', {}, 'start'],
    // while the exam is on screen a Space on the page never scrolls it: no recording starts, the key is swallowed
    ['your turn, but the examiner link is not ready', { canAnswer: false }, 'swallow'],
    ['pressed a moment early, while the examiner speaks', { phase: 'speaking', canAnswer: false }, 'swallow'],
    ['while the next step is prepared', { phase: 'transcribing', canAnswer: false }, 'swallow'],
    ['the exam is over: Space scrolls again', { phase: 'done', canAnswer: false }, null],
    ['a held key repeating on the intro still scrolls', { phase: 'intro', canAnswer: false, repeat: true }, null],
    ['a held key repeating in the answer box types spaces', { tag: 'TEXTAREA', repeat: true }, null],
    ['releasing while recording', { type: 'keyup', phase: 'recording', canAnswer: false }, 'stop'],
    ['releasing when nothing is recording and no page-level press is held', { type: 'keyup' }, null],
    // a quick tap: the key is released before the microphone has opened, so the phase is still listening
    ['releasing a page-level press before the microphone opened', { type: 'keyup', held: true }, 'stop'],
    ['releasing a page-level press while the examiner link dropped', { type: 'keyup', held: true, canAnswer: false, phase: 'paused' }, 'stop'],
    ['releasing a page-level press after focus moved to a control', { type: 'keyup', held: true, tag: 'BUTTON' }, 'stop'],
    ['a held press does not start a second recording', { held: true, phase: 'recording', canAnswer: false }, 'swallow'],
    ['a second keydown while recording', { phase: 'recording', canAnswer: false }, 'swallow'],
    ['typing a space in the answer box', { tag: 'TEXTAREA' }, null],
    ['a text field', { tag: 'INPUT' }, null],
    ['a focused button presses itself', { tag: 'BUTTON' }, null],
    ['a details summary toggles', { tag: 'SUMMARY' }, null],
    ['the review audio plays or pauses', { tag: 'AUDIO', phase: 'reviewing', canAnswer: false }, null],
    ['a link', { tag: 'A' }, null],
    ['an element acting as a button', { tag: 'DIV', role: 'button' }, null],
    ['an element acting as a link', { tag: 'SPAN', role: 'link' }, null],
    ['editable text', { tag: 'DIV', editable: true }, null],
    ['a held key repeating starts nothing and does not scroll', { repeat: true }, 'swallow'],
    ['a held key repeating while recording', { repeat: true, phase: 'recording', canAnswer: false, held: true }, 'swallow'],
    ['a hands-free exam has no hold to answer', { handsFree: true }, null],
    ['another key', { code: 'KeyA' }, null],
    ['a lower-case tag name', { tag: 'textarea' }, null],
    ['no target tag at all', { tag: undefined }, 'start'],
    ['some other event type', { type: 'keypress' }, null]
  ]
  for (const [name, change, want] of cases) assert.equal(spaceKeyAction({ ...turn, ...change }), want, name)
})

test('sendHintText: why Send is greyed, in words that are true for the phase', () => {
  const waitForExaminer = 'You can send once the examiner has finished.'
  for (const phase of ['speaking', 'connecting', 'transcribing']) assert.equal(sendHintText({ phase, canAnswer: false }), waitForExaminer, phase)
  assert.equal(sendHintText({ phase: 'listening', canAnswer: true }), '') // Send works
  assert.equal(sendHintText({ phase: 'recording', canAnswer: false }), 'You can send when the recording has stopped.')
  assert.equal(sendHintText({ phase: 'reviewing', canAnswer: false }), 'Submit or redo your recording first.') // the examiner is not speaking
  assert.equal(sendHintText({ phase: 'paused', canAnswer: false }), 'You can send after you reconnect.') // agrees with the paused note
  assert.equal(sendHintText({ phase: 'listening', canAnswer: false, choosing: true }), 'Pick a card first.')
  assert.equal(sendHintText({ phase: 'listening', canAnswer: false }), '') // a moment between requests: nothing true to say
  for (const phase of ['done', 'intro', undefined]) assert.equal(sendHintText({ phase, canAnswer: false }), '', String(phase))
})

test('waitingText: an honest line that changes as the wait gets longer', () => {
  const short = 'Thanks. One moment.'
  const longer = 'Still working. The examiner is preparing the next step.'
  const longest = 'This is taking longer than usual. Please wait. You do not need to answer again.'
  for (const [seconds, want] of [[0, short], [7, short], [8, longer], [24, longer], [25, longest], [90, longest]]) {
    assert.equal(waitingText('transcribing', seconds), want, `transcribing ${seconds}`)
  }
  const starting = 'Starting the examiner. This can take up to a minute.'
  for (const [seconds, want] of [[0, starting], [19, starting], [20, 'Still starting the examiner. Please wait.'], [70, 'Still starting the examiner. Please wait.']]) {
    assert.equal(waitingText('connecting', seconds), want, `connecting ${seconds}`)
  }
  for (const phase of ['listening', 'speaking', 'recording', 'reviewing', 'done', 'intro', 'paused', undefined]) assert.equal(waitingText(phase, 30), '')
  // the wording never says an answer was understood or judged
  for (const seconds of [0, 8, 25]) assert.doesNotMatch(waitingText('transcribing', seconds), /got it|understood|correct|right|wrong|good/i)
})

test('missingSteps: what the intro still needs, in the order the card asks for it', () => {
  const done = { needsIdentity: true, firstNameOk: true, lastNameOk: true, jacOk: true, documentOpen: true, consentTicked: true, signatureOk: true, ageOk: true }
  assert.deepEqual(missingSteps(done), [])
  const nothing = { needsIdentity: true, firstNameOk: false, lastNameOk: false, jacOk: false, documentOpen: false, consentTicked: false, signatureOk: false, ageOk: false }
  assert.deepEqual(missingSteps(nothing), [
    'Enter your first name.', 'Enter your last name.', 'Enter all nine digits of your JAC card number.',
    'Open and read the recording information.', 'Tick the consent box.', 'Type your full name as your signature.',
    'Confirm you are 18 or older.'])
  assert.deepEqual(missingSteps({ ...nothing, needsIdentity: false }), [
    'Open and read the recording information.', 'Tick the consent box.', 'Type your full name as your signature.', 'Confirm you are 18 or older.'])
  assert.deepEqual(missingSteps({ ...done, signatureOk: false }), ['Type your full name as your signature.'])
  assert.deepEqual(missingSteps({ ...done, jacOk: false, ageOk: false }), ['Enter all nine digits of your JAC card number.', 'Confirm you are 18 or older.'])
  // nothing the student fills in can fix these two, so each is the only thing said
  assert.deepEqual(missingSteps({ ...nothing, examLoaded: false }), ['This exam has not loaded. Press Try again at the top of this page.'])
  assert.deepEqual(missingSteps({ ...done, examLoaded: true, hasQuestions: false }), ['This exam has no questions yet. Ask your professor.'])
  assert.deepEqual(missingSteps({ ...done, examLoaded: true, hasQuestions: true }), [])
})

// ---- the student picks the course and exam ----
const EXAM_LIST = { current: { course_id: 'inv-101', exam_id: 'midterm' }, exams: [
  { course_id: 'demo', course_title: 'Demo exams', course_code: 'DEMO', exam_id: 'interview', exam_title: 'Interview', mode: 'interview', mode_label: 'Interview', answer_style: 'hands_free', questions: 4, current: false },
  { course_id: 'demo', course_title: 'Demo exams', course_code: 'DEMO', exam_id: 'cards', exam_title: 'Cards', mode: 'index_cards', mode_label: 'Index cards', answer_style: 'hold', questions: 3, current: false },
  { course_id: 'inv-101', course_title: 'Invented 101', course_code: '', exam_id: 'midterm', exam_title: 'Midterm', mode: 'oral_exam', mode_label: 'Oral exam', answer_style: 'hold', questions: 1, current: true },
] }

test('exam choice: courses are listed once, in order, with their exams', () => {
  const exams = examRows(EXAM_LIST)
  assert.deepEqual(examCourses(exams), [{ id: 'demo', title: 'Demo exams', code: 'DEMO' }, { id: 'inv-101', title: 'Invented 101', code: '' }])
  assert.deepEqual(examsOf(exams, 'demo').map((e) => e.exam_id), ['interview', 'cards'])
  assert.deepEqual(examsOf(exams, 'nowhere'), [])
})

test('exam choice: the exam saved in Setup is preselected, else the first one listed', () => {
  assert.deepEqual(startingChoice(EXAM_LIST), { course_id: 'inv-101', exam_id: 'midterm' })
  const none = { exams: EXAM_LIST.exams.map((e) => ({ ...e, current: false })) }
  assert.deepEqual(startingChoice(none), { course_id: 'demo', exam_id: 'interview' })
  for (const empty of [null, undefined, {}, { exams: [] }, { exams: 'no' }]) assert.equal(startingChoice(empty), null)
})

test('exam choice: the step is shown only when there is more than one exam', () => {
  assert.equal(needsExamChoice(EXAM_LIST), true)
  assert.equal(needsExamChoice({ exams: EXAM_LIST.exams.slice(0, 1) }), false)
  for (const empty of [null, {}, { exams: [] }]) assert.equal(needsExamChoice(empty), false)
  assert.deepEqual(examRows({ exams: [null, { course_id: 'a' }, { course_id: 'a', exam_id: 'b' }] }), [{ course_id: 'a', exam_id: 'b' }])
})

test('exam choice: the mode and how to answer are said in plain words', () => {
  const [interview, cards, midterm] = EXAM_LIST.exams
  assert.equal(examWords(interview), 'Interview, hands-free: just talk, and the examiner moves on when you pause. 4 questions.')
  assert.equal(examWords(cards), 'Index cards: you turn over cards and answer them out loud. 3 cards to answer.')
  assert.equal(examWords(midterm), 'Oral exam, hold a button while you answer. 1 question.')
})

test('the professor\'s demo: its address, how it is recognised, and Exit demo back to Setup', async () => {
  const { exitDemoUrl, isProfessorDemo, professorDemoUrl } = await import('./studentGuards.js')
  const box = { pathname: '/', search: '?mode=live', hash: '#/professor' }
  assert.equal(professorDemoUrl(box), '/?mode=live&demo=1#/student')
  assert.equal(isProfessorDemo({ search: '?mode=live&demo=1' }), true)
  assert.equal(isProfessorDemo({ search: '?mode=live' }), false)
  assert.equal(isProfessorDemo(null), false)
  assert.equal(exitDemoUrl({ pathname: '/', search: '?mode=live&demo=1', hash: '#/student' }), '/?mode=live#/professor/setup')
  assert.equal(exitDemoUrl({ pathname: '/', search: '?demo=1', hash: '#/student' }), '/#/professor/setup')
  assert.equal(professorDemoUrl({ pathname: '/', search: '' }), '/?demo=1#/student')
})

test('endedLine: an attempt the auto-close ended says why, and that the answers are kept', async () => {
  const { endedLine } = await import('./studentGuards.js')
  assert.equal(endedLine('The exam closed'), 'This exam has closed. Your answers so far are saved for your professor.')
  assert.equal(endedLine('Closed after 60 minutes without activity'), 'Closed after 60 minutes without activity. Your answers so far are saved for your professor.')
  assert.equal(endedLine('Closed after 1 minute without activity'), 'Closed after 1 minute without activity. Your answers so far are saved for your professor.')
})
