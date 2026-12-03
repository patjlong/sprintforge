import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { closeTimeToLocal, idleCloseText, localToCloseTime } from './profRules.js'
import { bankHeading, classListNote, examOpen, examsTree, openCountText, openSwitchText, professorTab, tabFromHash, classProgress, classProgressText, defaultsText, examCountLabel, examOptionLabel, idleMinutes, idleText, liveState, modeForExam, newActiveSessions, olderLeftOpen, pickLive, readClassList, readiness, serverNowMs, studentAddressText, studentsGetText } from './profRules.js'

const source = (name) => readFile(new URL(`./${name}`, import.meta.url), 'utf8')

test('modeForExam: the exam\'s own mode when it has one, else the current mode', () => {
  assert.equal(modeForExam({ id: 'cards', mode: 'index_cards' }, 'oral_exam'), 'index_cards')
  assert.equal(modeForExam({ id: 'old' }, 'oral_exam'), 'oral_exam')
  assert.equal(modeForExam({ id: 'old', mode: '' }, 'interview'), 'interview')
  assert.equal(modeForExam(null, 'oral_exam'), 'oral_exam')
  assert.equal(modeForExam(undefined, 'quiz'), 'quiz')
})

test('examOptionLabel: says how many questions a student can be asked', () => {
  assert.equal(examOptionLabel({ title: 'Invented midterm', visible_questions: 0 }), 'Invented midterm (no questions yet)')
  assert.equal(examOptionLabel({ title: 'Invented midterm', visible_questions: 1 }), 'Invented midterm (1 question)')
  assert.equal(examOptionLabel({ title: 'Invented midterm', visible_questions: 5 }), 'Invented midterm (5 questions)')
  assert.equal(examOptionLabel({ title: 'Invented midterm' }), 'Invented midterm (no questions yet)')
})

test('one count for one exam: the exam list, the editor heading and Setup agree', async () => {
  const placeholder = { text: 'Replace this with your first question.' }
  const real = { text: 'What does a sprint review show the product owner?' }
  // a new exam holds only the placeholder: Setup says "(no questions yet)", and so do the other two
  assert.equal(examCountLabel({ questions: 1, visible_questions: 0 }), 'no questions yet')
  assert.equal(bankHeading([placeholder]), 'Questions (none a student can be asked yet, 1 not written yet)')
  assert.equal(examOptionLabel({ title: 'Invented new exam', questions: 1, visible_questions: 0 }), 'Invented new exam (no questions yet)')
  assert.equal(examCountLabel({ questions: 5, visible_questions: 3 }), '3 of 5 shown')
  assert.equal(examCountLabel({ questions: 1, visible_questions: 1 }), '1 of 1 shown')
  assert.equal(examCountLabel({}), 'no questions yet')
  assert.equal(bankHeading([real, { ...real, hidden: true }, { text: '   ' }, placeholder, real]), 'Questions (2 shown, 1 hidden, 2 not written yet)')
  assert.equal(bankHeading([real, real]), 'Questions (2 shown, 0 hidden)')
  assert.equal(bankHeading([real, { ...real, hidden: true }]), 'Questions (1 shown, 1 hidden)')
  assert.equal(bankHeading([{ ...real, hidden: true }]), 'Questions (none a student can be asked yet, 1 hidden)')
  assert.equal(bankHeading([]), 'Questions (none a student can be asked yet)')
  assert.equal(bankHeading(undefined), 'Questions (none a student can be asked yet)')
  const file = await source('BanksTab.vue')
  assert.ok(file.includes('{{ modeLabel(e.mode) }} · {{ examCountLabel(e) }} · {{ e.materials }} files'))
  assert.ok(file.includes('<h3>{{ bankHeading(bank.questions) }}</h3>'))
  assert.ok(!file.includes('visibleCount'))
})

test('Setup: choosing an exam sets its mode, and never on load', async () => {
  const file = await source('SetupTab.vue')
  const template = file.split('<script setup>')[0]
  assert.match(template, /<select v-model="config\.exam_id" class="sf-select" @change="chooseExam">/)
  assert.match(template, /\{\{ examOptionLabel\(e\) \}\}/)
  assert.ok(template.includes('Use the exam\'s mode'))
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /function pickMode\(\) \{\s*config\.value\.mode = modeForExam\(selectedExam\.value, config\.value\.mode\)\s*\}/)
  const load = script.split('async function load()')[1].split('\n}\n')[0]
  assert.doesNotMatch(load, /pickMode|modeForExam|chooseExam|pickExam/) // the saved setup stays what it was until the professor acts
})

// ---- Sessions and Live tell the truth about an "active" session (2026-11-11) ----
const NOW = Date.parse('2026-11-11T15:00:00+00:00')
const ago = (minutes) => new Date(NOW - minutes * 60000).toISOString()

test('liveState: running, left open or finished', () => {
  assert.equal(liveState({ status: 'active', updated: ago(1) }, NOW), 'running')
  assert.equal(liveState({ status: 'active', updated: ago(15) }, NOW), 'running')
  assert.equal(liveState({ status: 'active', updated: ago(16) }, NOW), 'left_open')
  assert.equal(liveState({ status: 'done', updated: ago(1) }, NOW), 'finished')
  assert.equal(liveState({ status: 'active' }, NOW), 'running') // no time: never called abandoned by mistake
  assert.equal(liveState({ status: 'active', updated: 'not a date' }, NOW), 'running')
  assert.equal(liveState(null, NOW), 'finished')
  assert.equal(liveState({ status: 'active', updated: '2026-11-11T14:40:00+00:00' }, NOW), 'left_open') // the server's own format
})

test('idleText: long waits are said in hours and days, not thousands of minutes', () => {
  for (const [minutes, want] of [[0, '0 minutes'], [1, '1 minute'], [16, '16 minutes'], [59, '59 minutes'], [60, '1 hour'], [119, '1 hour'],
    [120, '2 hours'], [47 * 60 + 59, '47 hours'], [48 * 60, '2 days'], [4320, '3 days']]) assert.equal(idleText(minutes), want, String(minutes))
})

test('idleMinutes and pickLive', () => {
  assert.equal(idleMinutes({ updated: ago(16.9) }, NOW), 16)
  assert.equal(idleMinutes({ updated: 'not a date' }, NOW), 0)
  assert.equal(idleMinutes({}, NOW), 0)
  const done = { id: 'done', status: 'done', updated: ago(2) }
  const stale = { id: 'stale', status: 'active', updated: ago(90) }
  const running = { id: 'running', status: 'active', updated: ago(3) }
  assert.equal(pickLive([done, stale, running], NOW).id, 'running')
  // the list is newest first. An exam that just finished is shown, not an older one somebody walked away from
  assert.equal(pickLive([done, stale], NOW).id, 'done')
  assert.equal(pickLive([stale, done], NOW).id, 'stale') // left open and the newest: still shown, with End exam
  assert.equal(pickLive([done], NOW).id, 'done')
  assert.deepEqual(olderLeftOpen([done, stale, running], NOW, 'done').map((s) => s.id), ['stale'])
  assert.deepEqual(olderLeftOpen([stale, done], NOW, 'stale'), []) // the one on screen is not counted again
  assert.deepEqual(olderLeftOpen(undefined, NOW, null), [])
  assert.equal(pickLive([], NOW), null)
  assert.equal(pickLive(undefined, NOW), null)
})

test('serverNowMs: "left open" is measured on the clock of the server, not of the professor laptop', async () => {
  assert.equal(serverNowMs({ now: '2026-11-11T15:00:00+00:00' }, 5), NOW)
  assert.equal(serverNowMs({}, 5), 5) // an older gateway sends no time: the browser clock is all there is
  assert.equal(serverNowMs({ now: 'not a date' }, 5), 5)
  assert.equal(serverNowMs(null, 5), 5)
  // the class server has no time sync. Its clock is an hour behind this laptop's and a student answered a minute ago:
  const laptop = NOW + 60 * 60000
  const answering = { status: 'active', updated: ago(1) }
  assert.equal(liveState(answering, laptop), 'left_open') // the laptop's clock would call a live exam abandoned
  assert.equal(liveState(answering, serverNowMs({ now: new Date(NOW).toISOString() }, laptop)), 'running')
  // and a server clock that is ahead no longer hides an exam that really was left open
  const behind = NOW - 60 * 60000
  const abandoned = { status: 'active', updated: ago(40) }
  assert.equal(liveState(abandoned, behind), 'running')
  assert.equal(liveState(abandoned, serverNowMs({ now: new Date(NOW).toISOString() }, behind)), 'left_open')
  const live = await source('LiveTab.vue')
  assert.match(live, /const now = serverNowMs\(answer, Date\.now\(\)\)/)
  const tab = await source('SessionsTab.vue')
  assert.equal((tab.match(/loadedAt\.value = serverNowMs\(/g) || []).length, 2)
  assert.doesNotMatch(tab, /loadedAt\.value = Date\.now\(\)/)
})

test('Sessions tab: load errors show, an empty account says so, a stuck exam can be ended', async () => {
  const file = await source('SessionsTab.vue')
  assert.ok(file.includes('No sessions yet. After a student finishes an exam it appears here, under course, exam and student.'))
  assert.ok(file.includes('Loading sessions.'))
  assert.match(file, /onMounted\(async \(\) => \{\s*try \{/)
  assert.match(file, /async function pick\(id\) \{\s*try \{/)
  assert.doesNotMatch(file, /professor notes/i)
  assert.doesNotMatch(file, /Save notes/)
  assert.ok(file.includes("window.confirm('End this exam now? The student cannot continue it. Recordings and transcript are kept.')"))
  // the professor's own route, so the record says who ended the exam (the student route cannot tell)
  assert.match(file, /await api\.endByProfessor\(row\.id\)\s*const answer = await api\.sessions\(\)\s*rows\.value = answer\.sessions/)
  assert.doesNotMatch(file, /api\.end\(/)
  assert.ok(file.includes("if (s.ended_reason === 'Ended by the professor.') return 'ended by the professor'"))
  const live = await source('LiveTab.vue')
  assert.match(live, /await api\.endByProfessor\(live\.value\.id\)/)
  assert.doesNotMatch(live, /api\.end\(/)
  const api = await source('api.js')
  assert.ok(api.includes("endByProfessor: (sessionId) => post('/gw/interview/professor_end', { session_id: sessionId }),"))
  assert.ok((await source('demo/demoApi.js')).includes('  endByProfessor: end,'))
  assert.ok(file.includes('`left open, no activity for ${idleText(idleMinutes(s, loadedAt.value))}`'))
  assert.match(file, /v-if="s\.status === 'active'"[^>]*@click="endExam\(s\)">End exam</)
})

test('Live tab: honest wording, a slower timer that rests while hidden', async () => {
  const file = await source('LiveTab.vue')
  assert.doesNotMatch(file, /placeholder/i)
  assert.ok(file.includes('Shows the exam running now. Updates every few seconds.'))
  assert.ok(file.includes('No exam is running. Showing the latest finished session.'))
  assert.ok(file.includes('This exam was left open. No activity for {{ idleText(idle) }}.'))
  assert.ok(file.includes('left open. You can end'))
  assert.match(file, /setInterval\(tick, 5000\)/)
  assert.match(file, /if \(!document\.hidden\) refresh\(\)/)
  assert.match(file, /pickLive\(list, now\)/)
})

// ---- nothing on the professor side reads like a grade (2026-11-11) ----
test('Transcript: routing is described as routing, never with the raw labels', async () => {
  const file = await source('TranscriptView.vue')
  assert.ok(file.includes('Show how the examiner chose the next step (routing only, never a judgment of the answer)'))
  assert.ok(file.includes('Optional: suggested coverage of your expected points'))
  assert.doesNotMatch(file, /Next step: \$\{item\.label\}/)
  assert.equal((file.match(/`Next step: \$\{label\}/g) || []).length, 3)
  const script = file.split('<script setup>')[1].split('</script>')[0]
  const labels = script.split('const LABELS = {')[1].split('}')[0]
  for (const key of ['answered', 'partial', 'clarify', 'skip', 'off_topic', 'stop', 'time_up']) assert.match(labels, new RegExp(`\\b${key}: '`))
  assert.match(script, /const label = LABELS\[item\.label\] \|\| 'chose the next step'/)
})

// Codex council re-vote 3 (quiet-speech, 2026-11-24): a recording speech recognition heard nothing in is kept and
// marked audio_check for the professor; the transcript shows the mark on the turn and lists recordings handed back
test('Transcript: a recording marked for a listen shows the mark, and recordings handed back are listed with a player', async () => {
  const file = await source('TranscriptView.vue')
  const template = file.split('<script setup>')[0]
  assert.match(template, /v-if="item\.audioCheck" class="audio-check"/)
  assert.match(template, /v-for="kept in session\.unheard \|\| \[\]"/)
  assert.match(template, /<AnswerPlayer :key="session\.id \+ kept\.recording\.id" :session-id="session\.id" :recording="kept\.recording" \/>/)
  assert.match(file, /audioCheck: student \? turn\.audio_check \|\| null : null/)
  assert.doesNotMatch(file, /[\u2013\u2014]/)
  // an answer saved after the exam closed (the edge delivered it after End) says so on the turn
  assert.match(file, /\(turn\.late \? ' · arrived after the exam ended' : ''\)/)
})

test('Coverage suggestions: worded as coverage of the professor\'s points, with the advisory line first', async () => {
  const file = await source('AttainmentReview.vue')
  assert.doesNotMatch(file, /Not demonstrated|Partially demonstrated|'Demonstrated'|'Missing'|'Contradicted'/)
  const template = file.split('<script setup>')[0]
  const heading = template.indexOf('Suggested coverage of your expected points (not a grade)')
  const advisory = template.indexOf('This is a suggestion only. Review the transcript and recording. You do all grading, outside SprintForge.')
  const sure = template.indexOf('That number is not a confidence in this suggestion.')
  assert.ok(heading > 0 && advisory > heading && sure > advisory && sure < template.indexOf('No expected answer provided'))
  // what was found in the transcript, never a verdict: "Covers none" stated a fact the model cannot know
  for (const text of ['Expected points found in the transcript', 'Some expected points found in the transcript', 'No expected point found in the transcript',
    'Needs your review', 'Found in the transcript', 'Not found in the transcript', 'Conflicts with the point', 'Unclear']) assert.ok(file.includes(`'${text}'`), text)
  assert.doesNotMatch(file, /Covers none|Not mentioned/)
  assert.doesNotMatch(file, /[\u2013\u2014]/)
})

// ---- the professor is told when a student starts an exam (2026-11-11) ----
test('newActiveSessions: active sessions the page has not been told about', () => {
  const ada = { id: 'a1', status: 'active', student_label: 'Ada Sample', exam_title: 'Invented midterm' }
  const ben = { id: 'b2', status: 'active', student_label: 'Ben Example', exam_title: 'Invented midterm' }
  const finished = { id: 'c3', status: 'done', student_label: 'Cy Placeholder', exam_title: 'Invented midterm' }
  assert.deepEqual(newActiveSessions(new Set(), [ada]), [ada])
  assert.deepEqual(newActiveSessions(new Set(['a1']), [ada]), []) // already seen
  assert.deepEqual(newActiveSessions(new Set(), [finished]), []) // new, but not running
  assert.deepEqual(newActiveSessions(new Set(['c3']), [ada, finished, ben]), [ada, ben])
  assert.deepEqual(newActiveSessions(new Set(), null), [])
  const seen = new Set(['a1'])
  const list = Object.freeze([ada, ben])
  assert.deepEqual(newActiveSessions(seen, list), [ben])
  assert.deepEqual([...seen], ['a1']) // neither argument is changed
  assert.equal(list.length, 2)
})

// the script of ProfessorView.vue with stand-ins for Vue, the api and the browser
async function professorView(sessions) {
  const file = await source('ProfessorView.vue')
  const script = file.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  const hooks = { mounted: [], unmount: [], watchers: [], intervals: [], cleared: [], listeners: new Map(), removed: [] }
  const document = { hidden: false, title: 'SprintForge - Professor' }
  const mocks = {
    ref: (value) => ({ value }), computed: (fn) => ({ get value() { return fn() } }),
    watch: (target, fn) => hooks.watchers.push([target, fn]),
    onMounted: (fn) => hooks.mounted.push(fn), onBeforeUnmount: (fn) => hooks.unmount.push(fn),
    api: { sessions: async () => { const next = sessions(); if (next instanceof Error) throw next; return { sessions: next } } },
    newActiveSessions, professorTab, tabFromHash, defineProps() {}, defineEmits: () => () => {}, document,
    window: { location: { hash: '#/professor' }, sessionStorage: { getItem: () => null }, addEventListener: (name, fn) => hooks.listeners.set(name, fn), removeEventListener: (name) => hooks.removed.push(name) },
    setInterval: (fn, ms) => { hooks.intervals.push([fn, ms]); return hooks.intervals.length },
    clearInterval: (id) => hooks.cleared.push(id)
  }
  const result = new Function(...Object.keys(mocks), script + '\nreturn { started, startedText, checkStarted, openLive, dismissStarted, tab }')(...Object.values(mocks))
  const titleWatcher = () => hooks.watchers.find(([target]) => target === result.started)[1](result.started.value)
  return { result, hooks, document, titleWatcher }
}

test('Professor view: a banner when a student starts, none for exams already running, quiet on errors', async () => {
  const ada = { id: 'a1', status: 'active', student_label: 'Ada Sample', exam_title: 'Invented midterm' }
  const ben = { id: 'b2', status: 'active', student_label: 'Ben Example', exam_title: 'Invented midterm' }
  const cy = { id: 'c3', status: 'active', student_label: '', exam_title: '' }
  let list = [ada]
  const f = await professorView(() => list)
  f.hooks.mounted.forEach((fn) => fn())
  await new Promise((done) => setTimeout(done))
  assert.deepEqual(f.result.started.value, []) // Ada was already taking her exam when the page opened
  assert.equal(f.hooks.intervals[0][1], 5000)
  const tick = async () => { f.hooks.intervals[0][0](); await new Promise((done) => setTimeout(done)); f.titleWatcher() }
  await tick()
  assert.deepEqual(f.result.started.value, [])
  list = new Error('SprintForge could not be reached.')
  await tick() // a failed check says nothing and changes nothing
  assert.deepEqual(f.result.started.value, [])
  list = [ben, ada]
  f.document.hidden = true
  await tick() // the page is hidden: no request, so no banner yet
  assert.deepEqual(f.result.started.value, [])
  f.document.hidden = false
  await tick()
  assert.equal(f.result.startedText.value, 'Ben Example started Invented midterm.')
  assert.equal(f.document.title, 'Student started | SprintForge - Professor')
  await tick() // the same exam is not announced twice
  assert.equal(f.result.started.value.length, 1)
  list = [cy, ben, ada]
  await tick()
  assert.equal(f.result.startedText.value, '2 students started an exam.')
  f.result.dismissStarted()
  f.titleWatcher()
  assert.deepEqual(f.result.started.value, [])
  assert.equal(f.document.title, 'SprintForge - Professor')
  list = [{ ...cy, id: 'd4' }, cy, ben, ada]
  await tick()
  assert.equal(f.result.startedText.value, 'A student started an exam.') // rows without a name or title still read as a sentence
  f.result.openLive()
  f.titleWatcher()
  assert.equal(f.result.tab.value, 'live')
  assert.deepEqual(f.result.started.value, [])
  assert.equal(f.document.title, 'SprintForge - Professor')
  f.hooks.listeners.get('sf-signin-lost')() // the sign-in ended: stop asking
  assert.equal(f.hooks.cleared.length, 1)
  assert.equal(f.hooks.intervals.length, 1)
  // the same professor signed in again and this view was kept (SprintForgeShell.vue): ask again, announce again
  f.hooks.listeners.get('sf-signin-back')()
  assert.equal(f.hooks.intervals.length, 2)
  assert.equal(f.hooks.intervals[1][1], 5000)
  f.hooks.listeners.get('sf-signin-back')() // a second event never starts a second timer
  assert.equal(f.hooks.intervals.length, 2)
  list = [{ ...cy, id: 'e5' }, { ...cy, id: 'd4' }, cy, ben, ada]
  f.hooks.intervals[1][0]()
  await new Promise((done) => setTimeout(done))
  assert.equal(f.result.started.value.length, 1)
  f.hooks.unmount.forEach((fn) => fn())
  assert.ok(f.hooks.removed.includes('sf-signin-lost'))
  assert.ok(f.hooks.removed.includes('sf-signin-back'))
})

test('Professor view: the banner is a status region above the workspace, and the timer is cleaned up', async () => {
  const file = await source('ProfessorView.vue')
  const template = file.split('<script setup>')[0]
  assert.match(template, /<div role="status">\s*<div v-if="started\.length" class="started">/)
  assert.ok(template.indexOf('role="status"') < template.indexOf('class="workspace"'))
  assert.ok(template.includes('@click="openLive">Open Live</button>'))
  assert.ok(template.includes('@click="dismissStarted">Dismiss</button>'))
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /startedTimer = setInterval\(\(\) => \{ if \(!document\.hidden\) checkStarted\(\) \}, 5000\)/)
  assert.match(script, /onBeforeUnmount\(\(\) => \{\s*stopStartedCheck\(\)/)
  assert.match(script, /function stopStartedCheck\(\) \{\s*clearInterval\(startedTimer\)/)
  assert.doesNotMatch(file, /new Audio|\.play\(\)/) // no sound
})

// ---- Class progress (SessionsTab.vue, the exam level): counts and names, never a grade ----
// an invented class list of five, the shape the roster API returns
const ROSTER = [
  { first_name: 'Ada', last_name: 'Sample', preferred_name: '', jac_number: '000000001' },
  { first_name: 'Ben', last_name: 'Example', preferred_name: '', jac_number: '000000002' },
  { first_name: 'Cy', last_name: 'Placeholder', preferred_name: '', jac_number: '000000003' },
  { first_name: 'Dee', last_name: 'Invented', preferred_name: 'D', jac_number: '000000004' },
  { first_name: 'Eli', last_name: 'Madeup', preferred_name: '', jac_number: '000000005' }
]
// one api.sessions row for an invented student
const sessionRow = (jac, status = 'done', ended_reason = null, label = 'Invented Student') =>
  ({ id: `s-${jac}-${status}-${ended_reason || 'x'}`, status, ended_reason, student_label: label, student: jac ? { jac_number: jac } : null })

test('classProgress: nobody has started', () => {
  const p = classProgress(ROSTER, [])
  assert.deepEqual(p, { listed: 5, started: 0, finished: 0, timeRanOut: 0, unlisted: 0,
    notStarted: ['Ada Sample', 'Ben Example', 'Cy Placeholder', 'Dee Invented', 'Eli Madeup'] })
  assert.equal(classProgressText(p), 'Class list: 5 students. Started: 0. Finished: 0. Time ran out: 0. Not started: 5.')
})

test('classProgress: two started and one finished, the rest keep class list order', () => {
  const p = classProgress(ROSTER, [sessionRow('000000004', 'active'), sessionRow('000000002', 'done')])
  assert.deepEqual(p, { listed: 5, started: 2, finished: 1, timeRanOut: 0, unlisted: 0,
    notStarted: ['Ada Sample', 'Cy Placeholder', 'Eli Madeup'] })
  assert.equal(classProgressText(p), 'Class list: 5 students. Started: 2. Finished: 1. Time ran out: 0. Not started: 3.')
})

test('classProgress: a student with two sessions counts once', () => {
  const p = classProgress(ROSTER, [sessionRow('000000001', 'done'), sessionRow('000000001', 'active'), sessionRow('000000001', 'done', 'Ended by the professor.')])
  assert.equal(p.started, 1)
  assert.equal(p.finished, 1)
  assert.equal(p.notStarted.length, 4)
})

test('classProgress: a session that ran out of time is counted, once per student', () => {
  const p = classProgress(ROSTER, [sessionRow('000000003', 'done', 'The time allowed ran out.'), sessionRow('000000003', 'done', 'The time allowed ran out.'),
    sessionRow('000000005', 'done', 'Ended by the professor.')])
  assert.deepEqual([p.started, p.finished, p.timeRanOut], [2, 2, 1])
})

test('classProgress: a session from a JAC number that is not on the class list is unlisted, not started', () => {
  const p = classProgress(ROSTER, [sessionRow('000000009', 'done'), sessionRow('000000009', 'done'), sessionRow('', 'done', null, 'Typed Name'),
    sessionRow('000000001', 'done')])
  assert.deepEqual([p.started, p.finished, p.unlisted], [1, 1, 2])
  assert.equal(p.notStarted.length, 4)
  // names are never used to match: a typed name equal to a listed student's name is still unlisted
  assert.equal(classProgress(ROSTER, [sessionRow('', 'done', null, 'Ada Sample')]).started, 0)
})

test('classProgress: with no class list the counts come from the rows alone', () => {
  for (const none of [[], null, undefined]) {
    const p = classProgress(none, [sessionRow('000000001', 'done'), sessionRow('000000001', 'active'), sessionRow('000000002', 'active'),
      sessionRow('', 'done', null, 'Typed Name')])
    assert.deepEqual(p, { listed: 0, started: 3, finished: 2, timeRanOut: 0, notStarted: [], unlisted: 0 })
    assert.equal(classProgressText(p), 'Started: 3. Finished: 2.')
  }
  assert.deepEqual(classProgress([], []), { listed: 0, started: 0, finished: 0, timeRanOut: 0, notStarted: [], unlisted: 0 })
  assert.equal(classProgressText(classProgress([ROSTER[0]], [])), 'Class list: 1 student. Started: 0. Finished: 0. Time ran out: 0. Not started: 1.')
})

test('classProgress: a row may carry student_jac instead of student, and a class list row without a real JAC number is ignored', () => {
  const p = classProgress([...ROSTER, { first_name: 'No', last_name: 'Number', jac_number: '' }], [{ status: 'done', student_jac: '000000002' }])
  assert.deepEqual([p.listed, p.started, p.finished], [5, 1, 1])
})

test('Sessions tab: the Class progress card says counts only, and shows no average, percentage or level', async () => {
  const file = await source('SessionsTab.vue')
  const template = file.split('<script setup>')[0]
  const card = template.slice(template.indexOf('<h2>Class progress</h2>'), template.indexOf('<h2>Students</h2>'))
  assert.ok(card.includes('{{ classProgressText(progress) }}'))
  assert.ok(card.includes('Counts only. Nothing here is a grade.'))
  assert.ok(card.includes('{{ classListNote(classListState) }}'))
  assert.ok(!card.includes('Add a class list in Setup')) // only a finished read may say so (classListNote)
  assert.ok(card.includes('@click="copyNotStarted">Copy list</button>'))
  assert.doesNotMatch(card, /%|average|percent|attainment|level|score/i)
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /try \{\s*await navigator\.clipboard\.writeText\(progress\.value\.notStarted\.join\('\\n'\)\)/)
  assert.match(script, /if \(courseId && examId && !studentName\) loadClassList\(courseId\)/) // once per exam view
  assert.match(script, /const answer = await readClassList\(api\.roster, courseId\)/)
  // the card starts in "loading", and a course that is not the one read is "loading" too
  assert.match(script, /const classList = ref\(\{ course: null, students: \[\], state: 'loading' \}\)/)
  assert.match(script, /classList\.value\.course === path\.value\.course \? classList\.value\.state : 'loading'/)
  assert.match(script, /if \(!shown\) classList\.value = \{ course: courseId, students: \[\], state: 'loading' \}/)
})

test('class list read: only a finished read says there is no class list; a failed read says it failed', async () => {
  const loaded = await readClassList(async (course) => ({ course_id: course, exists: true, students: ROSTER }), 'lab')
  assert.deepEqual(loaded, { course: 'lab', students: ROSTER, state: 'loaded' })
  // a course with no class list: the gateway answers exists false with no students
  const none = await readClassList(async () => ({ exists: false, count: 0, students: [] }), 'lab')
  assert.deepEqual(none, { course: 'lab', students: [], state: 'loaded' })
  assert.deepEqual(await readClassList(async () => ({}), 'lab'), { course: 'lab', students: [], state: 'loaded' })
  // the gateway is busy, the network dropped, or the course is not this account's: nobody knows
  const failed = await readClassList(async () => { throw new Error('HTTP 502') }, 'lab')
  assert.deepEqual(failed, { course: 'lab', students: [], state: 'failed' })
  assert.equal(classListNote('loading'), 'Loading the class list.')
  assert.equal(classListNote('loaded'), 'Add a class list in Setup to see who has not started.')
  assert.match(classListNote('failed'), /^The class list could not be read/)
  for (const state of ['loading', 'failed']) assert.doesNotMatch(classListNote(state), /Add a class list/)
})

// ---- Setup: Ready to run ----
const READY = { exam: { title: 'Invented midterm', visible_questions: 5 }, avatar: { id: 'duke', kind: 'preset' },
  mode: { id: 'oral_exam', label: 'Oral exam', ready: true }, identityCheck: 'class_list', rosterExists: true, dirty: false }

test('readiness: a fully ready setup has every row OK', () => {
  const rows = readiness(READY)
  assert.deepEqual(rows.map((r) => r.text), ['The exam has 5 questions.', 'The examiner is ready.', 'Mode Oral exam is ready.',
    'The class list is loaded.', 'Everything is saved.'])
  assert.ok(rows.every((r) => r.ok === true))
  assert.equal(readiness({ ...READY, exam: { visible_questions: 1 } })[0].text, 'The exam has 1 question.')
  // a custom examiner counts once its build finished
  assert.deepEqual(readiness({ ...READY, avatar: { id: 'mine', kind: 'custom', status: 'ready' } })[1], { ok: true, text: 'The examiner is ready.' })
})

test('readiness: an exam with 0 questions, and no exam at all', () => {
  assert.deepEqual(readiness({ ...READY, exam: { title: 'New', visible_questions: 0 } })[0], { ok: false, text: 'The exam has no questions yet.' })
  assert.deepEqual(readiness({ ...READY, exam: { title: 'New' } })[0], { ok: false, text: 'The exam has no questions yet.' })
  assert.deepEqual(readiness({ ...READY, exam: undefined })[0], { ok: false, text: 'No exam is chosen yet.' })
})

test('readiness: an examiner that is still being built, and none chosen', () => {
  assert.deepEqual(readiness({ ...READY, avatar: { id: 'mine', kind: 'custom', status: 'building' } })[1], { ok: false, text: 'The examiner is still being built.' })
  assert.deepEqual(readiness({ ...READY, avatar: undefined })[1], { ok: false, text: 'No examiner is chosen yet.' })
})

test('readiness: a mode that is not built yet', () => {
  assert.deepEqual(readiness({ ...READY, mode: { id: 'quiz', label: 'Quiz', ready: false } })[2],
    { ok: false, text: 'Mode Quiz is not built yet and runs like an oral exam.' })
  assert.equal(readiness({ ...READY, mode: undefined })[2].ok, false)
})

test('readiness: class list check-in without a class list, and check-in off has no class list row', () => {
  assert.deepEqual(readiness({ ...READY, rosterExists: false })[3], { ok: false, text: 'Student check-in needs a class list and none is loaded.' })
  const off = readiness({ ...READY, identityCheck: 'off', rosterExists: false })
  assert.equal(off.length, 4)
  assert.ok(!off.some((r) => /class list/.test(r.text)))
  assert.ok(off.every((r) => r.ok))
})

test('readiness: the class list row waits for the read, and a failed read is not "none is loaded"', () => {
  // the roster call has not answered yet: rosterExists is still false, and that must not read as a problem
  const waiting = readiness({ ...READY, rosterExists: false, rosterState: 'loading' })
  assert.deepEqual(waiting.map((r) => r.text), ['The exam has 5 questions.', 'The examiner is ready.', 'Mode Oral exam is ready.', 'Everything is saved.'])
  assert.ok(waiting.every((r) => r.ok))
  const failed = readiness({ ...READY, rosterExists: false, rosterState: 'failed' })
  assert.deepEqual(failed[3], { ok: false, text: 'The class list could not be read. Reload this page to check again.' })
  assert.ok(!failed.some((r) => /none is loaded/.test(r.text)))
  // a finished read is the only one that says so, and rosterState left out means a finished read
  assert.deepEqual(readiness({ ...READY, rosterExists: false, rosterState: 'loaded' })[3], { ok: false, text: 'Student check-in needs a class list and none is loaded.' })
  assert.deepEqual(readiness({ ...READY, rosterState: 'loaded' })[3], { ok: true, text: 'The class list is loaded.' })
  // with check-in off the class list is never a row, whatever the read did
  for (const rosterState of ['loading', 'failed', 'loaded']) {
    assert.equal(readiness({ ...READY, identityCheck: 'off', rosterExists: false, rosterState }).length, 4)
  }
})

test('Setup tab: the class list read has a state, and nothing says "no class list" before it answers', async () => {
  const file = await source('SetupTab.vue')
  const template = file.split('<script setup>')[0]
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /const rosterState = ref\('loading'\)/)
  assert.match(script, /const rosterRead = computed\(\(\) => \(config\.value\.course_id \? rosterState\.value : 'loaded'\)\)/)
  assert.match(script, /rosterExists: roster\.value\.exists, rosterState: rosterRead\.value, dirty: dirty\.value/)
  const load = script.slice(script.indexOf('async function loadRoster()'), script.indexOf('watch(() => config.value.course_id, loadRoster)'))
  assert.match(load, /rosterState\.value = 'loading'\s+try \{\s+const answer = await api\.roster\(course\)/)
  assert.match(load, /roster\.value = answer\s+rosterState\.value = 'loaded'/)
  assert.match(load, /catch \{\s+if \(config\.value\.course_id === course\) rosterState\.value = 'failed'/)
  assert.doesNotMatch(load, /catch \{ roster\.value = \{ exists: false/) // a failed read is not "no class list"
  assert.match(script, /roster\.value = await api\.uploadRoster\(config\.value\.course_id, file\)\s+rosterState\.value = 'loaded'/)
  // the class list box: gold border and "No class list yet." only after a finished read
  assert.ok(template.includes(`missing: config.identity_check === 'class_list' && rosterRead === 'loaded' && !roster.exists`))
  const box = template.slice(template.indexOf('<p class="roster-title">'), template.indexOf('<div class="roster-actions">'))
  const order = ['v-if="roster.exists"', `v-else-if="rosterRead === 'loading'"`, 'Checking the class list.', `v-else-if="rosterRead === 'failed'"`,
    '{{ ROSTER_UNREAD }}', 'No class list yet.'].map((text) => box.indexOf(text))
  assert.ok(order.every((at, i) => at >= 0 && (i === 0 || at > order[i - 1])), String(order))
})

test('readiness: unsaved changes are the last row', () => {
  const rows = readiness({ ...READY, dirty: true })
  assert.deepEqual(rows[rows.length - 1], { ok: false, text: 'You have changes that are not saved yet.' })
  assert.equal(rows.filter((r) => !r.ok).length, 1)
})

test('studentsGetText: what students get after a save', () => {
  const course = { title: 'Invented course' }
  const exam = { title: 'Invented midterm', visible_questions: 5 }
  const mode = { label: 'Oral exam' }
  assert.equal(studentsGetText({ course, exam, questions: 3, mode }), 'Students now get: Invented course, Invented midterm, 3 questions, Oral exam.')
  assert.equal(studentsGetText({ course, exam, questions: 9, mode }), 'Students now get: Invented course, Invented midterm, 5 questions, Oral exam.') // never more than the exam has
  assert.equal(studentsGetText({ course, exam, questions: 1, mode }), 'Students now get: Invented course, Invented midterm, 1 question, Oral exam.')
  assert.equal(studentsGetText({ course, exam: { title: 'New exam', visible_questions: 0 }, questions: 5, mode: { label: 'Index cards' } }),
    'Students now get: Invented course, New exam, no questions yet, Index cards.')
})

test('defaultsText and studentAddressText: who can start, when it ends, and where students go', () => {
  assert.equal(defaultsText({ identityCheck: 'off', sessionMinutes: 30 }), 'Check-in is off: anyone who opens the page can start. The exam ends after 30 minutes.')
  assert.equal(defaultsText({ identityCheck: 'class_list', sessionMinutes: null }), 'Only students on the class list can start. A session has no time limit.')
  assert.equal(studentAddressText({ origin: 'https://192.0.2.254:8600', hostname: '192.0.2.254' }), 'https://192.0.2.254:8600')
  for (const hostname of ['127.0.0.1', 'localhost', '[::1]']) {
    assert.match(studentAddressText({ origin: `http://${hostname}:8601`, hostname }), /this window is on the server itself/)
  }
  assert.match(studentAddressText(null), /class server's address/)
})

test('Setup tab: where students go, the first steps for a new professor, and the consent notice', async () => {
  const file = await source('SetupTab.vue')
  const template = file.split('<script setup>')[0]
  assert.ok(template.includes('Students open'))
  assert.ok(template.includes('Consent notice students see'))
  assert.ok(template.includes('You have no course yet.'))
  assert.ok(template.includes('Open student view runs a demo: nothing is saved, and Exit demo brings you back here.'))
  assert.ok(template.includes("Another professor's exam is the one students get right now. Saving this setup replaces it."))
  assert.ok(template.includes('This wording is a prototype and is not university-approved.'))
  // the state is said in words, not by colour alone
  assert.ok(template.includes("{{ row.ok ? 'OK' : 'Check' }}"))
  assert.ok(template.includes(`@click="emit('go', 'banks')"`))
  assert.ok(template.includes('{{ notice.version }}') && template.includes('notice.sha256.slice(0, 12)'))
  const script = file.split('<script setup>')[1].split('</script>')[0]
  assert.match(script, /const dirty = computed\(\(\) => JSON\.stringify\(config\.value\) !== lastSaved\.value\)/)
  assert.equal(script.split('lastSaved.value = JSON.stringify(config.value)').length - 1, 2) // after load and after save
  assert.match(script, /if \(courses\.value\.length && !config\.value\.course_id\) \{\s*config\.value\.course_id = courses\.value\[0\]\.id\s*pickFirstExam\(\)/)
  assert.match(script, /notice\.value = await api\.consentDocument\(\)/)
  const professor = await source('ProfessorView.vue')
  assert.ok(professor.includes(`<SetupTab v-if="tab === 'setup'" @go="openTab" />`))
  assert.match(professor, /function openTab\(id\) \{\s*const wanted = professorTab\(id\)[^\n]*\n\s*if \(wanted\) tab\.value = wanted/)
})

// ---- Exams tab (2026-11-11): was Sessions; every exam of every course, with an "Open to students" switch ----
const CATALOG = [
  { id: 'inv-101', title: 'Invented 101', exams: [
    { id: 'mid', title: 'Midterm', mode: 'oral_exam', visible_questions: 4 },
    { id: 'fin', title: 'Final', mode: 'interview', visible_questions: 0, open_to_students: false },
    { id: 'quiz', title: 'Quiz', mode: 'quiz', visible_questions: 2, open_to_students: true }] },
  { id: 'inv-202', title: 'Invented 202', exams: [] }
]
const SESSION_ROWS = [
  { id: 's1', course_id: 'inv-101', course_title: 'Invented 101', exam_id: 'mid', exam_title: 'Midterm', created: '2026-11-10T10:00:00Z', student_label: 'Robin Example', student: { jac_number: '000000001' } },
  { id: 's2', course_id: 'old', course_title: 'Old course', exam_id: 'gone', exam_title: 'Gone', created: '2026-11-09T10:00:00Z', student_label: 'Sam Sample' }
]

test('examOpen: an exam without the field is open, only false closes it', () => {
  assert.equal(examOpen({ id: 'x' }), true)
  assert.equal(examOpen({ id: 'x', open_to_students: true }), true)
  assert.equal(examOpen({ id: 'x', open_to_students: false }), false)
  assert.equal(examOpen(null), false)
})

test('examsTree: every exam of every course, with or without sessions, and the open count per course', () => {
  const tree = examsTree(CATALOG, SESSION_ROWS)
  const course = tree.find((c) => c.id === 'inv-101')
  assert.deepEqual(course.exams.map((e) => [e.id, e.open, e.questions, e.count]), [['mid', true, 4, 1], ['fin', false, 0, 0], ['quiz', true, 2, 0]])
  assert.equal(course.openCount, 2)
  assert.equal(openCountText(course), '2 of 3 exams open to students')
  assert.equal(openCountText(tree.find((c) => c.id === 'inv-202')), 'No exams yet')
  const old = tree.find((c) => c.id === 'old')
  assert.equal(old.exams[0].open, null) // a session whose exam left the catalog: kept, switch not offered
  assert.equal(openCountText(old), 'No exams yet')
  assert.equal(course.exams[0].students[0].name, 'Robin Example')
})

test('openSwitchText: what the switch means for a student', () => {
  assert.equal(openSwitchText({ open: true, questions: 3 }), 'Open: students can choose this exam.')
  assert.equal(openSwitchText({ open: true, questions: 0 }), 'Open, but students cannot choose it until it has a question.')
  assert.equal(openSwitchText({ open: false, questions: 3 }), 'Closed: students cannot choose this exam.')
})

test('the Sessions tab is now Exams, and the old name still opens it', () => {
  assert.equal(professorTab('sessions'), 'exams')
  assert.equal(professorTab('exams'), 'exams')
  assert.equal(professorTab('setup'), 'setup')
  assert.equal(professorTab('nothing'), null)
  assert.equal(tabFromHash('#/professor/sessions'), 'exams')
  assert.equal(tabFromHash('#/professor/exams'), 'exams')
  assert.equal(tabFromHash('#/professor'), null)
})

test('Exams tab: labelled Exams, never Sessions viewer, with the switch on each exam', async () => {
  const view = await source('ProfessorView.vue')
  assert.ok(view.includes("{ id: 'exams', label: 'Exams' }"))
  assert.doesNotMatch(view, /label: 'Sessions'/)
  const tab = await source('SessionsTab.vue')
  assert.doesNotMatch(tab, /sessions viewer/i)
  assert.ok(tab.includes('Open to students'))
  assert.ok(tab.includes('api.setExamOpen('))
  assert.ok(tab.includes('{{ openCountText(c) }}'))
  assert.ok(tab.includes('No sessions yet'))
})

// ---- Setup: auto-close (2026-11-11) ----
test('idleCloseText: 0 means never, any other number says what happens', () => {
  assert.equal(idleCloseText(0), '0 means never: an unfinished attempt stays open until it is ended.')
  assert.equal(idleCloseText(''), '0 means never: an unfinished attempt stays open until it is ended.')
  assert.equal(idleCloseText(60), 'An attempt with no activity for 60 minutes is ended. What was answered is kept.')
  assert.equal(idleCloseText(1), 'An attempt with no activity for 1 minute is ended. What was answered is kept.')
})

test('Closes on: the field shows local time and saves the same moment in UTC', () => {
  assert.equal(closeTimeToLocal(null), '')
  assert.equal(closeTimeToLocal('not a date'), '')
  assert.equal(localToCloseTime(''), null)
  const local = closeTimeToLocal('2026-12-01T17:30:00+00:00')
  assert.match(local, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/)
  assert.equal(new Date(localToCloseTime(local)).toISOString(), '2026-12-01T17:30:00.000Z')
})

test('Setup tab: both auto-close fields are on the form', async () => {
  const template = (await source('SetupTab.vue')).split('<script setup>')[0]
  assert.ok(template.includes('Close an unfinished attempt after N minutes of no activity'))
  assert.ok(template.includes('v-model.number="config.idle_close_minutes"'))
  assert.ok(template.includes('<input v-model="closesLocal" type="datetime-local"'))
})
