// studentGuards.js: small pure rules for the student page (StudentView.vue). No imports, so node can test them
// (studentGuards.test.js) without Vue or a browser.

// ---- the one line on the end screen: it says what actually happened ----
// reason is the server's ended reason (interview.py: "Ended from the screen.", "The student asked to stop.",
// "Ended by the professor." or "The time allowed ran out."); anything else, and Demo mode, which sends none, gets
// the plain thank-you.
export function endedLine(reason) {
  if (reason === 'Ended from the screen.') return 'You ended the exam early. Your answers so far are saved for your professor.'
  if (reason === 'The student asked to stop.') return 'The exam stopped because you asked to stop. Your answers so far are saved for your professor.'
  if (reason === 'Ended by the professor.') return 'Your professor ended this exam. Your answers so far are saved.'
  if (reason === 'The time allowed ran out.') return 'The time for this exam ran out. Your answers are saved for your professor.'
  // auto-close (2026-11-11): controller/interview.py EXAM_CLOSED and idle_reason()
  if (reason === 'The exam closed') return 'This exam has closed. Your answers so far are saved for your professor.'
  if (/^Closed after \d+ minutes? without activity$/.test(reason || '')) return `${reason}. Your answers so far are saved for your professor.`
  return 'Thank you. Your professor will review your answers.'
}

// ---- the space bar: hold it to answer, and leave it alone everywhere else ----
// Returns 'start' (begin recording), 'stop' (end it), 'swallow' or null. Null means the page does nothing and the
// browser keeps its own behavior: Space scrolls the intro, presses the focused button, opens a details summary,
// plays or pauses the review audio and types a space in a text box. tag, role and editable describe the event's
// target. 'swallow': while the exam is on screen a Space on the page itself must not scroll it (pressed a moment
// early, or the key repeating while it is held to answer), so the page only cancels the browser's default.
// held: a page-level press asked for a recording and has not been released yet. Its release always answers 'stop',
// whatever the phase and wherever the focus is now: after a quick tap the microphone may not have opened yet (the
// phase is still listening), and only 'stop' cancels that pending start, so a recording never begins with no key held.
const SPACE_OWNERS = ['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'SUMMARY', 'AUDIO', 'VIDEO', 'A']
export function spaceKeyAction({ code, repeat, type, tag, role, editable, handsFree, phase, canAnswer, held }) {
  if (code !== 'Space' || handsFree) return null
  if (type === 'keyup' && held) return 'stop'
  if (SPACE_OWNERS.includes(String(tag || '').toUpperCase()) || role === 'button' || role === 'link' || editable) return null
  if (type === 'keydown') {
    if (!repeat && phase === 'listening' && canAnswer) return 'start'
    return phase === 'intro' || phase === 'done' ? null : 'swallow'
  }
  if (type === 'keyup') return phase === 'recording' ? 'stop' : null
  return null
}

// ---- why Send answer is greyed, beside the box for a typed answer ----
// Send works only during the student's turn (canAnswer). The line names the real reason for the phase; '' means
// there is nothing true to say (Send works, the exam is not on screen, or a request is in flight for a moment).
// choosing: Index cards, the student has to turn a card over first.
export function sendHintText({ phase, canAnswer, choosing }) {
  if (canAnswer) return ''
  if (phase === 'speaking' || phase === 'connecting' || phase === 'transcribing') return 'You can send once the examiner has finished.'
  if (phase === 'recording') return 'You can send when the recording has stopped.'
  if (phase === 'reviewing') return 'Submit or redo your recording first.'
  if (phase === 'paused') return 'You can send after you reconnect.'
  if (phase === 'listening' && choosing) return 'Pick a card first.'
  return ''
}

// ---- what the student reads while waiting ----
// seconds is how long the page has been in this phase. The words say only that work is going on: they never say
// an answer was understood, right or wrong. Any other phase has no waiting line ('').
export function waitingText(phase, seconds) {
  if (phase === 'transcribing') {
    if (seconds < 8) return 'Thanks. One moment.'
    if (seconds < 25) return 'Still working. The examiner is preparing the next step.'
    return 'This is taking longer than usual. Please wait. You do not need to answer again.'
  }
  if (phase === 'connecting') {
    return seconds < 20 ? 'Starting the examiner. This can take up to a minute.' : 'Still starting the examiner. Please wait.'
  }
  return ''
}

// ---- why Continue is greyed on the intro card ----
// Plain sentences for what is still missing, in the order the card asks for it. An empty list means Continue is
// enabled. needsIdentity: the name and JAC card fields are part of this exam's intro. documentOpen: the recording
// information has been opened (the consent box stays locked until then). Two cases outrank the list, because
// nothing the student fills in can fix them: the exam did not load (examLoaded false) and the exam has no
// questions a student can be asked (hasQuestions false). Both are optional and count as fine when left out.
export function missingSteps(s) {
  if (s.examLoaded === false) return ['This exam has not loaded. Press Try again at the top of this page.']
  if (s.hasQuestions === false) return ['This exam has no questions yet. Ask your professor.']
  const steps = []
  if (s.needsIdentity) {
    if (!s.firstNameOk) steps.push('Enter your first name.')
    if (!s.lastNameOk) steps.push('Enter your last name.')
    if (!s.jacOk) steps.push('Enter all nine digits of your JAC card number.')
  }
  if (!s.documentOpen) steps.push('Open and read the recording information.')
  if (!s.consentTicked) steps.push('Tick the consent box.')
  if (!s.signatureOk) steps.push('Type your full name as your signature.')
  if (!s.ageOk) steps.push('Confirm you are 18 or older.')
  return steps
}

// ---- the student picks the course and exam (GET /gw/interview/exams, StudentView.vue "Choose your exam") ----
// list: { exams: [{ course_id, course_title, course_code, exam_id, exam_title, mode, mode_label, answer_style,
// questions, current }], current: { course_id, exam_id } }. The exam the professor saved in Setup is "current".

// The exams of the answer, or an empty list for anything else (Demo mode, an older gateway, a failed request).
export function examRows(list) {
  return list && Array.isArray(list.exams) ? list.exams.filter((e) => e && e.course_id && e.exam_id) : []
}

// The courses that have an exam to take, each once, in the order the server listed them.
export function examCourses(exams) {
  const seen = new Set()
  const courses = []
  for (const exam of exams || []) {
    if (seen.has(exam.course_id)) continue
    seen.add(exam.course_id)
    courses.push({ id: exam.course_id, title: exam.course_title || exam.course_id, code: exam.course_code || '' })
  }
  return courses
}

export function examsOf(exams, courseId) {
  return (exams || []).filter((exam) => exam.course_id === courseId)
}

// What the page starts on: the exam the professor saved in Setup when it is in the list, else the first one.
// null when there is nothing to choose from.
export function startingChoice(list) {
  const exams = examRows(list)
  const pick = exams.find((e) => e.current) || exams[0]
  return pick ? { course_id: pick.course_id, exam_id: pick.exam_id } : null
}

// The step is shown only when there is a choice to make; with one exam (or none listed) the page goes straight on.
export function needsExamChoice(list) {
  return examRows(list).length > 1
}

// One line under an exam's title: the mode and how answers are given, in plain words, and how much is asked.
export function examWords(exam) {
  const count = Number(exam.questions) || 0
  if (exam.mode === 'index_cards') {
    return `Index cards: you turn over cards and answer them out loud. ${count} card${count === 1 ? '' : 's'} to answer.`
  }
  const kind = exam.mode === 'interview' ? 'Interview' : exam.mode_label || 'Oral exam'
  const how = exam.answer_style === 'hands_free'
    ? 'hands-free: just talk, and the examiner moves on when you pause'
    : 'hold a button while you answer'
  return `${kind}, ${how}. ${count} question${count === 1 ? '' : 's'}.`
}

// ---- the professor's "Open student view" as a demo (2026-11-11): nothing is saved ----
// The page opens with ?demo=1 in the address (a full page load, so the shell starts on the student view), runs the
// student flow against POST /interview/demo_start (a professor route: the gateway keeps that session in memory only
// and refuses the flag from anyone not signed in as professor), shows DEMO_BANNER with Exit demo, and Exit demo
// loads the professor's Setup tab again. The address keeps every other query value (?mode=live on the box).
export const DEMO_BANNER = 'Demo: nothing is saved'
export const DEMO_NOTE = 'You are trying the student view as the professor. No session, transcript or recording is kept, and it does not count as an attempt.'
export function isProfessorDemo(location) {
  try {
    return new URLSearchParams((location && location.search) || '').get('demo') === '1'
  } catch {
    return false
  }
}
export function professorDemoUrl(location) {
  const params = new URLSearchParams((location && location.search) || '')
  params.set('demo', '1')
  return `${(location && location.pathname) || '/'}?${params}#/student`
}
export function exitDemoUrl(location) {
  const params = new URLSearchParams((location && location.search) || '')
  params.delete('demo')
  const query = params.toString()
  return `${(location && location.pathname) || '/'}${query ? `?${query}` : ''}#/professor/setup`
}
