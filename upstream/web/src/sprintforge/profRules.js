// profRules.js: small pure rules for the professor pages (SetupTab.vue and the other tabs). No imports, so node
// can test them (profRules.test.js) without Vue or a browser.

// ---- Setup: choosing an exam ----
// The mode an exam was written for (exam.mode from the course list), or the current mode when the exam has none.
export function modeForExam(exam, current) {
  return exam && exam.mode ? exam.mode : current
}

// The text of one option in the Exam list: the title and how many questions a student can be asked.
// visible_questions already leaves out hidden questions and a new exam's placeholder (controller/question_rules.py).
export function examOptionLabel(exam) {
  const count = Number(exam && exam.visible_questions) || 0
  const title = (exam && exam.title) || ''
  if (count === 0) return `${title} (no questions yet)`
  return `${title} (${count} question${count === 1 ? '' : 's'})`
}

// ---- Question banks: one count for one exam ----
// The same rule as controller/question_rules.py usable(): a question a student can be asked is not hidden, not
// blank and not a new exam's placeholder. The exam list, the editor heading and Setup all count with it.
export const PLACEHOLDER_QUESTION = 'Replace this with your first question.'
export function questionUsable(q) {
  const text = String((q && q.text) || '').trim()
  return Boolean(q) && !q.hidden && text !== '' && text !== PLACEHOLDER_QUESTION
}

// under an exam's name in the Question banks list: "3 of 5 shown", or the words Setup uses when none can be asked
export function examCountLabel(exam) {
  const shown = Number(exam && exam.visible_questions) || 0
  if (shown === 0) return 'no questions yet'
  return `${shown} of ${Number(exam.questions) || shown} shown`
}

// the heading above the editor's question list. questions are the editor's rows (text, hidden)
export function bankHeading(questions) {
  const list = questions || []
  const shown = list.filter(questionUsable).length
  const hidden = list.filter((q) => q && q.hidden).length
  const unwritten = list.length - shown - hidden // blank, or still the placeholder
  const parts = [shown ? `${shown} shown` : 'none a student can be asked yet']
  if (hidden || shown) parts.push(`${hidden} hidden`)
  if (unwritten) parts.push(`${unwritten} not written yet`)
  return `Questions (${parts.join(', ')})`
}

// ---- Sessions and Live: is an "active" session really running? ----
// A session stays "active" on the server until it ends, also when the student closed the page and walked away.
// row is one row of api.sessions (status, updated). 'running': active and touched within 15 minutes; 'left_open':
// active and older; 'finished': anything else. A missing or unreadable updated time counts as running, so a live
// exam is never called abandoned by mistake.
export const LEFT_OPEN_MINUTES = 15
export function liveState(row, nowMs) {
  if (!row || row.status !== 'active') return 'finished'
  const updated = Date.parse(row.updated)
  if (Number.isNaN(updated)) return 'running'
  return nowMs - updated <= LEFT_OPEN_MINUTES * 60000 ? 'running' : 'left_open'
}

// The time to measure against: the server's own clock when the sessions answer carries it (now, from
// /interview/sessions), because it wrote every updated time and the class server has no time sync, so the
// professor laptop's clock can be far off. fallbackMs (the browser clock) only when that field is missing.
export function serverNowMs(answer, fallbackMs) {
  const told = Date.parse(answer && answer.now)
  return Number.isNaN(told) ? fallbackMs : told
}

// whole minutes since the session was last touched (0 when that time is missing or unreadable)
export function idleMinutes(row, nowMs) {
  const updated = Date.parse(row && row.updated)
  return Number.isNaN(updated) ? 0 : Math.max(0, Math.floor((nowMs - updated) / 60000))
}

// how long that is, in words: minutes up to an hour, whole hours up to two days, then whole days
export function idleText(minutes) {
  const say = (n, unit) => `${n} ${unit}${n === 1 ? '' : 's'}`
  if (minutes < 60) return say(minutes, 'minute')
  if (minutes < 48 * 60) return say(Math.floor(minutes / 60), 'hour')
  return say(Math.floor(minutes / (24 * 60)), 'day')
}

// The session the Live tab shows. sessions is newest first (api.sessions). The newest one running now; with none
// running, the newest session whatever its state. So an exam that just finished is shown, and an older exam that
// somebody walked away from (a rehearsal) never takes its place; a left-open exam shows only when it is the newest.
export function pickLive(sessions, nowMs) {
  const list = sessions || []
  return list.find((s) => liveState(s, nowMs) === 'running') || list[0] || null
}

// the other sessions that were left open (not the one with shownId): the Live tab says how many there are
export function olderLeftOpen(sessions, nowMs, shownId) {
  return (sessions || []).filter((s) => s.id !== shownId && liveState(s, nowMs) === 'left_open')
}

// ---- a student started an exam ----
// seenIds: a Set of the session ids the page already knows. sessions: the api.sessions list. Returns the rows that
// are active and new to the page. It changes neither argument; the caller adds the ids to its set.
export function newActiveSessions(seenIds, sessions) {
  return (sessions || []).filter((row) => row && row.status === 'active' && !seenIds.has(row.id))
}

// ---- Sessions: class progress for one exam (counts, never grades) ----
// rosterStudents: the class list rows the roster API returns (first_name, last_name, jac_number), or an empty
// list when the course has none. sessionRows: the api.sessions rows of ONE exam (student.jac_number, status,
// ended_reason). Students are matched on the nine digit JAC card number only, never on a name.
//   listed      students on the class list
//   started     listed students with at least one session
//   finished    listed students with at least one session that is no longer active
//   timeRanOut  listed students with a session that ended because the time allowed ran out
//   notStarted  the names of listed students with no session, in class list order
//   unlisted    students with a session here who are not on the class list
// With no class list the first counts are taken from the rows alone (every student who has a session), and
// notStarted and unlisted stay empty: there is nothing to compare against.
export const TIME_RAN_OUT = 'The time allowed ran out.'
const NINE_DIGITS = /^[0-9]{9}$/
function rowJac(row) {
  const jac = (row && (row.student_jac || (row.student && row.student.jac_number))) || ''
  return NINE_DIGITS.test(String(jac)) ? String(jac) : ''
}
export function classProgress(rosterStudents, sessionRows) {
  const roster = (rosterStudents || []).filter((s) => s && NINE_DIGITS.test(String(s.jac_number || '')))
  const rows = (sessionRows || []).filter(Boolean)
  const hasList = roster.length > 0
  const onList = new Set(roster.map((s) => String(s.jac_number)))
  const started = new Set()
  const finished = new Set()
  const timeRanOut = new Set()
  const unlisted = new Set()
  for (const row of rows) {
    const jac = rowJac(row)
    // without a class list a student is whoever the row says it is: the JAC number, else the name as typed
    const key = jac ? `jac:${jac}` : `name:${row.student_label || ''}`
    if (hasList && !onList.has(jac)) {
      unlisted.add(key)
      continue
    }
    started.add(key)
    if (row.status !== 'active') finished.add(key)
    if (row.ended_reason === TIME_RAN_OUT) timeRanOut.add(key)
  }
  const notStarted = roster
    .filter((s) => !started.has(`jac:${s.jac_number}`))
    .map((s) => `${s.first_name || ''} ${s.last_name || ''}`.trim() || String(s.jac_number))
  return { listed: roster.length, started: started.size, finished: finished.size, timeRanOut: timeRanOut.size, notStarted, unlisted: unlisted.size }
}

// the sentence the Class progress card shows for those counts
export function classProgressText(progress) {
  if (!progress.listed) return `Started: ${progress.started}. Finished: ${progress.finished}.`
  return `Class list: ${progress.listed} student${progress.listed === 1 ? '' : 's'}. Started: ${progress.started}. ` +
    `Finished: ${progress.finished}. Time ran out: ${progress.timeRanOut}. Not started: ${progress.notStarted.length}.`
}

// Read a course's class list for the Class progress card. roster: api.roster. Never throws. state says what the
// card may claim: 'loaded' (the answer is in; no students means the course has no class list) or 'failed' (the
// read failed, so nobody knows whether there is one). The card starts in 'loading' until this answers.
export async function readClassList(roster, courseId) {
  try {
    return { course: courseId, students: (await roster(courseId)).students || [], state: 'loaded' }
  } catch {
    return { course: courseId, students: [], state: 'failed' }
  }
}

// the line under the counts while no class list is on screen: only a finished read may say there is none
export function classListNote(state) {
  if (state === 'loading') return 'Loading the class list.'
  if (state === 'failed') return 'The class list could not be read, so who has not started is not shown. Open this exam again to retry.'
  return 'Add a class list in Setup to see who has not started.'
}

// ---- Setup: is this setup ready to run? ----
// exam: the chosen exam from the course list (visible_questions); avatar: the chosen examiner from the avatars
// list (status, kind); mode: the chosen mode (label, ready); identityCheck: 'class_list' or 'off'; rosterExists:
// the course has a class list; rosterState: 'loading' until the class list read has answered, then 'loaded' or
// 'failed' (left out: 'loaded'); dirty: the form differs from what was last saved. Returns the rows of the
// "Ready to run" card, in order: { ok, text }. The class list row is left out when check-in is off, and while
// the class list is still being read: only a finished read may say that none is loaded.
export const ROSTER_UNREAD = 'The class list could not be read. Reload this page to check again.'
export function readiness({ exam, avatar, mode, identityCheck, rosterExists, rosterState = 'loaded', dirty }) {
  const rows = []
  const count = Number(exam && exam.visible_questions) || 0
  if (!exam) rows.push({ ok: false, text: 'No exam is chosen yet.' })
  else if (count > 0) rows.push({ ok: true, text: `The exam has ${count} question${count === 1 ? '' : 's'}.` })
  else rows.push({ ok: false, text: 'The exam has no questions yet.' })
  // the same rule as the examiner picker: a preset is always ready, a custom avatar once its build finished
  if (!avatar) rows.push({ ok: false, text: 'No examiner is chosen yet.' })
  else if (avatar.status === 'ready' || avatar.kind === 'preset') rows.push({ ok: true, text: 'The examiner is ready.' })
  else rows.push({ ok: false, text: 'The examiner is still being built.' })
  const label = (mode && mode.label) || 'this mode'
  rows.push(mode && mode.ready
    ? { ok: true, text: `Mode ${label} is ready.` }
    : { ok: false, text: `Mode ${label} is not built yet and runs like an oral exam.` })
  if (identityCheck === 'class_list' && rosterState === 'failed') {
    rows.push({ ok: false, text: ROSTER_UNREAD })
  } else if (identityCheck === 'class_list' && rosterState !== 'loading') {
    rows.push(rosterExists
      ? { ok: true, text: 'The class list is loaded.' }
      : { ok: false, text: 'Student check-in needs a class list and none is loaded.' })
  }
  rows.push(dirty ? { ok: false, text: 'You have changes that are not saved yet.' } : { ok: true, text: 'Everything is saved.' })
  return rows
}

// what a student gets after a save: the course, the exam, how many questions one session asks, and the mode
export function studentsGetText({ course, exam, questions, mode }) {
  const visible = Number(exam && exam.visible_questions) || 0
  const asked = visible > 0 ? Math.min(Number(questions) || visible, visible) : 0
  const count = asked === 0 ? 'no questions yet' : `${asked} question${asked === 1 ? '' : 's'}`
  return `Students now get: ${(course && course.title) || 'no course'}, ${(exam && exam.title) || 'no exam'}, ${count}, ${(mode && mode.label) || 'Oral exam'}.`
}

// The address students type: this page's own origin. A window on the server itself (the kiosk browser, a laptop
// running the app for itself) has a loopback address no other computer can open, so that is said in words.
export function studentAddressText(location) {
  const host = String((location && location.hostname) || '')
  if (!location || !location.origin || host === 'localhost' || host === '[::1]' || host.startsWith('127.')) {
    return "the class server's address on the lab network (this window is on the server itself)"
  }
  return location.origin
}

// the defaults a professor may not have looked at, in words: who can start, and when a session ends
export function defaultsText({ identityCheck, sessionMinutes }) {
  const who = identityCheck === 'class_list'
    ? 'Only students on the class list can start.'
    : 'Check-in is off: anyone who opens the page can start.'
  const minutes = Number(sessionMinutes) || 0
  return `${who} ${minutes > 0 ? `The exam ends after ${minutes} minutes.` : 'A session has no time limit.'}`
}

// ---- Exams tab (2026-11-11, was the Sessions tab): each course, every exam in it, open to students or not ----
// The professor tabs, and the old name of the Exams tab, which still opens it (#/professor/sessions and the
// sessionStorage place the exam report remembers).
export const PROFESSOR_TABS = ['setup', 'banks', 'avatars', 'live', 'exams']
export const TAB_ALIASES = { sessions: 'exams' }
export function professorTab(id) {
  const value = TAB_ALIASES[id] || id
  return PROFESSOR_TABS.includes(value) ? value : null
}
// #/professor/<tab> opens that tab; #/professor/sessions opens Exams. Anything else: null (the default tab).
export function tabFromHash(hash) {
  const match = /^#\/professor\/([a-z]+)/.exec(typeof hash === 'string' ? hash : '')
  return match ? professorTab(match[1]) : null
}

// An exam without the field is open, as GET /interview/exams treats it (controller/interview.py _open_exams).
export function examOpen(exam) {
  return Boolean(exam) && exam.open_to_students !== false
}

// Course > exam > student > sessions, from the catalog (every exam, with or without sessions) plus every saved
// session; sessions whose course or exam is no longer in the catalog get their own entries (open: null, unknown).
export function examsTree(courses, rows) {
  const map = new Map()
  for (const c of courses || []) {
    map.set(c.id, {
      id: c.id, title: c.title, code: c.code || '', count: 0, last: null,
      exams: (c.exams || []).map((e) => ({
        id: e.id, title: e.title, mode: e.mode || 'oral_exam', questions: Number(e.visible_questions) || 0,
        open: examOpen(e), students: [], count: 0
      }))
    })
  }
  for (const r of rows || []) {
    if (!map.has(r.course_id)) map.set(r.course_id, { id: r.course_id, title: r.course_title, code: '', exams: [], count: 0, last: null })
    const course = map.get(r.course_id)
    let exam = course.exams.find((e) => e.id === r.exam_id)
    if (!exam) course.exams.push((exam = { id: r.exam_id, title: r.exam_title, mode: r.mode || 'oral_exam', questions: 0, open: null, students: [], count: 0 }))
    const key = r.student?.jac_number ? `jac:${r.student.jac_number}` : `legacy:${r.student_label}`
    let student = exam.students.find((s) => s.key === key)
    if (!student) exam.students.push((student = { key, name: r.student_label, jac: r.student?.jac_number, sessions: [] }))
    student.sessions.push(r)
    exam.count += 1
    course.count += 1
    if (!course.last || r.created > course.last) course.last = r.created
  }
  return [...map.values()].map((course) => ({ ...course, openCount: course.exams.filter((e) => e.open === true).length }))
}

// On a course's card: how many of its exams students can choose right now.
export function openCountText(course) {
  const total = (course && course.exams ? course.exams : []).filter((e) => e.open !== null).length
  if (!total) return 'No exams yet'
  const open = course.openCount || 0
  return `${open} of ${total} exam${total === 1 ? '' : 's'} open to students`
}

// Under an exam's switch: what a student sees because of it.
export function openSwitchText(exam) {
  if (!exam || exam.open === null) return 'Not in the course list any more.'
  if (!exam.open) return 'Closed: students cannot choose this exam.'
  if (!exam.questions) return 'Open, but students cannot choose it until it has a question.'
  return 'Open: students can choose this exam.'
}

// ---- Setup: auto-close (2026-11-11) ----
// "Close an unfinished attempt after N minutes of no activity" (0: never), said in words under the field.
export function idleCloseText(minutes) {
  const n = Number(minutes) || 0
  if (n <= 0) return '0 means never: an unfinished attempt stays open until it is ended.'
  return `An attempt with no activity for ${n} minute${n === 1 ? '' : 's'} is ended. What was answered is kept.`
}
// "Closes on": the server keeps an ISO time in UTC; the datetime-local field shows and takes this computer's time.
const pad = (n) => String(n).padStart(2, '0')
export function closeTimeToLocal(iso) {
  if (!iso) return ''
  const when = new Date(iso)
  if (Number.isNaN(when.getTime())) return ''
  return `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())}T${pad(when.getHours())}:${pad(when.getMinutes())}`
}
export function localToCloseTime(value) {
  if (!value) return null
  const when = new Date(value) // a datetime-local value has no zone: the browser reads it as local time
  return Number.isNaN(when.getTime()) ? null : when.toISOString()
}
