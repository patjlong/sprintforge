<!--
  SessionsTab.vue: the professor's Exams tab (called Sessions until 2026-11-11), used by ProfessorView.vue. A
  breadcrumb browser: the signed-in professor's courses (each card says how many exams are open to students), every
  exam in a course whether or not it has sessions (title, mode, question count, an "Open to students" switch that
  saves through api.setExamOpen, and its session count), then the exam's students, then one student's sessions with
  the transcript (TranscriptView.vue). The tree is profRules.js examsTree: api.courses plus every saved session;
  older sessions that predate courses get their own group. A closed exam is left out of the student's exam list
  (GET /interview/exams); an exam with no "open_to_students" field is open.
  What it does: browse; Open exam report (Live only) opens api.reportUrl in this window: controller/session_report.py's
  page with the full recording and, per question, how and when it was asked, the response and the documents used;
  Export transcript links to api.exportUrl and downloads as sprintforge-session-{id}.md (in Demo, a file made in
  the browser or a captured export); the exam level shows a Class progress card (profRules.js classProgress: who on
  the class list has started, finished and not started, as counts and names, never a grade; the class list comes from
  api.roster, read once per exam view; until it answers the card says it is loading, and a failed read says so
  instead of claiming there is no class list); End exam (api.endByProfessor) closes a session that is still open and keeps its
  recordings and transcript; Delete session removes one; Allow one more attempt (api.allowRetake) lets a student
  on a class list start again. A load error is shown, and an account with no sessions says so.
  The system never grades. Grading takes place outside SprintForge.
-->
<template>
  <section class="sessions">
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="loading" class="sf-muted" role="status">Loading sessions.</p>
    <nav class="crumbs" aria-label="Exams path">
      <button :class="{ here: !path.course }" @click="go()">All courses</button>
      <template v-if="course">
        <span>/</span><button :class="{ here: !path.exam }" @click="go(path.course)">{{ course.title }}</button>
      </template>
      <template v-if="exam">
        <span>/</span><button :class="{ here: !path.student }" @click="go(path.course, path.exam)">{{ exam.title }}</button>
      </template>
      <template v-if="path.student">
        <span>/</span><button class="here">{{ student ? student.name : path.student }}</button>
      </template>
    </nav>

    <!-- Level 1: courses -->
    <div v-if="!path.course" class="tiles">
      <button v-for="c in tree" :key="c.id" class="tile sf-card" @click="go(c.id)">
        <span class="tile-title">{{ c.title }}</span>
        <span class="tile-meta tile-open" :class="{ none: !c.openCount }">{{ openCountText(c) }}</span>
        <span class="tile-meta">{{ c.exams.length }} exam{{ c.exams.length === 1 ? '' : 's' }} · {{ c.count }} session{{ c.count === 1 ? '' : 's' }}</span>
        <span class="tile-meta" v-if="c.last">Last activity {{ fmtDate(c.last) }}</span>
      </button>
      <p v-if="!loading && !error && !tree.length" class="sf-muted">No sessions yet. After a student finishes an exam it appears here, under course, exam and student.</p>
    </div>

    <!-- Level 2: every exam in a course, with or without sessions, and whether students can choose it -->
    <div v-else-if="!path.exam" class="exam-list">
      <p class="sf-muted small">Students choose from the exams that are open. {{ openCountText(course) }}.</p>
      <div v-for="e in course.exams" :key="e.id" class="exam-card sf-card">
        <div class="exam-main">
          <span class="tile-title">{{ e.title }}</span>
          <span class="tile-meta">{{ modeLabel(e.mode) }} · {{ e.questions }} question{{ e.questions === 1 ? '' : 's' }} · {{ e.count ? `${e.count} session${e.count === 1 ? '' : 's'}` : 'No sessions yet' }}</span>
        </div>
        <div class="exam-side">
          <label v-if="e.open !== null" class="switch">
            <input type="checkbox" role="switch" :checked="e.open" :disabled="switching === e.id" :aria-label="`Open to students: ${e.title}`" @change="toggleOpen(e, $event.target.checked)" />
            <span>Open to students</span>
          </label>
          <span class="switch-note" :class="{ closed: e.open === false }">{{ openSwitchText(e) }}</span>
          <button class="sf-btn small" @click="go(path.course, e.id)">{{ e.count ? 'View sessions' : 'Open' }}</button>
        </div>
      </div>
      <p v-if="!course.exams.length" class="sf-muted">No exams in this course yet.</p>
    </div>

    <!-- Level 3: students who took the exam -->
    <div v-else-if="!path.student" class="exam-level">
    <div class="sf-card pad progress" aria-label="Class progress">
      <h2>Class progress</h2>
      <p class="progress-line">{{ classProgressText(progress) }}</p>
      <template v-if="progress.listed">
        <details v-if="progress.notStarted.length" class="sf-disclosure">
          <summary>Not started ({{ progress.notStarted.length }})</summary>
          <ul class="not-started"><li v-for="(name, i) in progress.notStarted" :key="i">{{ name }}</li></ul>
          <button class="sf-btn small" @click="copyNotStarted">Copy list</button>
          <span v-if="copyMessage" class="sf-muted small" role="status">{{ copyMessage }}</span>
        </details>
        <p v-if="progress.unlisted" class="sf-muted small">{{ progress.unlisted }} student{{ progress.unlisted === 1 ? '' : 's' }} with a session here {{ progress.unlisted === 1 ? 'is' : 'are' }} not on the class list.</p>
      </template>
      <p v-else class="sf-muted small" role="status">{{ classListNote(classListState) }}</p>
      <p class="sf-muted small">Counts only. Nothing here is a grade.</p>
    </div>
    <div class="sf-card pad">
      <h2>Students</h2>
      <p v-if="!exam.students.length" class="sf-muted">No sessions yet. No one has taken this exam yet.</p>
      <button v-for="s in exam.students" :key="s.key" class="row-item" @click="go(path.course, path.exam, s.key)">
        <span class="row-title">{{ s.name }}</span>
        <span v-if="s.jac" class="row-meta">JAC card number: {{ s.jac }}</span>
        <span class="row-meta">{{ s.sessions.length }} session{{ s.sessions.length === 1 ? '' : 's' }} · last {{ fmtDate(s.sessions[0].created) }}</span>
      </button>
    </div>
    </div>

    <!-- Level 4: a student's saved sessions, with the transcript -->
    <div v-else class="student-level">
      <div class="sf-card pad list">
        <h2>{{ student ? student.name : path.student }}</h2>
        <template v-for="s in (student ? student.sessions : [])" :key="s.id">
        <button class="row-item" :class="{ on: picked && picked.id === s.id }" @click="pick(s.id)">
          <span class="row-title">{{ fmtDate(s.created) }}</span>
          <span class="row-meta">{{ s.answers }} answer{{ s.answers === 1 ? '' : 's' }} · {{ rowStatus(s) }} · {{ s.avatar_name }}</span>
        </button>
        <div class="row-actions">
          <button v-if="s.status === 'active'" class="sf-btn small" :disabled="ending" @click="endExam(s)">End exam</button>
          <button class="sf-btn small danger" :disabled="deleting" @click="removeSession(s)">Delete session</button>
        </div>
        </template>
      </div>
      <div class="sf-card pad" v-if="picked">
        <div class="detail-head">
          <div>
            <h2>{{ (picked.exam && picked.exam.title) || picked.bank.title }}</h2>
            <p class="sf-muted">{{ fmtDate(picked.created) }} · {{ picked.student_label }}</p>
          </div>
          <div class="head-actions">
            <a v-if="api.reportUrl(picked.id)" class="sf-btn small primary" :href="api.reportUrl(picked.id)" @click="rememberPlace">Open exam report</a>
            <a class="sf-btn small" :href="api.exportUrl(picked.id)" :download="`sprintforge-session-${picked.id}.md`">Export transcript</a>
          </div>
        </div>
        <dl v-if="picked.student" class="student-details">
          <dt>First name</dt><dd>{{ picked.student.first_name }}</dd>
          <dt>Last name</dt><dd>{{ picked.student.last_name }}</dd>
          <dt>JAC card number</dt><dd>{{ picked.student.jac_number }}</dd>
        </dl>
        <p v-else class="sf-muted">Legacy session: separate student details were not collected.</p>
        <!-- how the student was checked in, attempts on this exam, and a one-off retake -->
        <div v-if="picked.identity && picked.identity.method === 'class_list'" class="checkin">
          <p class="checkin-line">
            <span class="sf-badge purple">Matched class list</span>
            <span>{{ fmtDate(picked.identity.checked_at) }}</span>
            <span v-if="picked.time_allowed_minutes">· {{ picked.time_allowed_minutes }} minutes allowed</span>
            <span v-if="picked.resumes && picked.resumes.length">· resumed {{ picked.resumes.length }} time{{ picked.resumes.length === 1 ? '' : 's' }}</span>
            <span v-if="picked.ended && picked.ended.reason">· {{ picked.ended.reason }}</span>
          </p>
          <p v-if="attempts.tracked" class="sf-muted small">Attempts on this exam: {{ attempts.used }} of {{ attempts.allowed }} used<span v-if="attempts.retakes"> ({{ attempts.retakes }} extra allowed by you)</span>.</p>
          <button class="sf-btn small" :disabled="retaking" @click="allowRetake">Allow one more attempt</button>
          <p v-if="retakeMessage" class="small retake-message">{{ retakeMessage }}</p>
        </div>
        <p v-else-if="picked.identity" class="sf-muted small">Not checked against a class list (check-in was off).</p>
        <TranscriptView :session="picked" @session-updated="picked = $event" />
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmtDate, modeLabel } from './api.js'
import { classListNote, classProgress, classProgressText, examsTree, idleMinutes, idleText, liveState, openCountText, openSwitchText, readClassList, serverNowMs } from './profRules.js'
import TranscriptView from './TranscriptView.vue'

const RETURN_KEY = 'sprintforge-sessions-return' // sessionStorage: where to reopen after the exam report
const courses = ref([])
const rows = ref([])
const path = ref({ course: null, exam: null, student: null })
const picked = ref(null)
const deleting = ref(false)
const ending = ref(false)
const loading = ref(true)
const error = ref('')
const loadedAt = ref(Date.now()) // when the rows were read, on the server's clock: "left open" is measured against it

// what a row says about itself: an exam still "active" on the server may have been walked away from
function rowStatus(s) {
  const state = liveState(s, loadedAt.value)
  if (state === 'running') return 'in progress'
  if (state === 'left_open') return `left open, no activity for ${idleText(idleMinutes(s, loadedAt.value))}`
  if (s.ended_reason === 'Ended by the professor.') return 'ended by the professor'
  // auto-close: "closed after 60 minutes without activity" or "the exam closed"
  if (s.ended_reason === 'The exam closed' || /^Closed after /.test(s.ended_reason || '')) return s.ended_reason.charAt(0).toLowerCase() + s.ended_reason.slice(1)
  return s.ended_reason === 'The time allowed ran out.' ? 'time ran out' : 'finished'
}

// Course > exam > student > sessions: every exam in the catalog (with or without sessions) plus every saved
// session; older sessions that predate courses land in their own group instead of disappearing (profRules.js).
const tree = computed(() => examsTree(courses.value, rows.value))

// "Open to students": saved at once on the exam (POST /catalog/exam/open); the students' list follows it
const switching = ref('')
async function toggleOpen(e, open) {
  if (switching.value) return
  switching.value = e.id
  error.value = ''
  try {
    const saved = await api.setExamOpen(path.value.course, e.id, open)
    const c = courses.value.find((row) => row.id === path.value.course)
    const stored = c && (c.exams || []).find((row) => row.id === e.id)
    if (stored) stored.open_to_students = saved.open_to_students !== false
  } catch (err) {
    error.value = err.message
  } finally {
    courses.value = [...courses.value] // the switch shows what is saved
    switching.value = ''
  }
}

const course = computed(() => tree.value.find((c) => c.id === path.value.course))
const exam = computed(() => course.value && course.value.exams.find((e) => e.id === path.value.exam))
const student = computed(() => exam.value && exam.value.students.find((s) => s.key === path.value.student))

// Class progress for the exam on screen: the course's class list (read once per exam view) against this exam's rows
// state: 'loading' until the read for this course answers, then 'loaded' or 'failed' (profRules.js readClassList)
const classList = ref({ course: null, students: [], state: 'loading' })
const copyMessage = ref('')
const progress = computed(() => {
  const examRows = exam.value ? exam.value.students.flatMap((s) => s.sessions) : []
  const students = classList.value.course === path.value.course ? classList.value.students : []
  return classProgress(students, examRows)
})
const classListState = computed(() => (classList.value.course === path.value.course ? classList.value.state : 'loading'))
async function loadClassList(courseId) {
  copyMessage.value = ''
  // another course, or an earlier read that failed: say "Loading" until this read answers. The same course
  // already on screen keeps its list while it is read again.
  const shown = classList.value.course === courseId && classList.value.state === 'loaded'
  if (!shown) classList.value = { course: courseId, students: [], state: 'loading' }
  const answer = await readClassList(api.roster, courseId)
  if (path.value.course !== courseId) return
  if (answer.state === 'failed' && shown) return // keep the list that is on screen
  classList.value = answer
}
async function copyNotStarted() {
  try {
    await navigator.clipboard.writeText(progress.value.notStarted.join('\n'))
    copyMessage.value = 'Copied.'
  } catch { copyMessage.value = 'Copying is not available here. Select the names above instead.' }
}

function go(courseId = null, examId = null, studentName = null) {
  path.value = { course: courseId, exam: examId, student: studentName }
  picked.value = null
  if (courseId && examId && !studentName) loadClassList(courseId)
  if (studentName && student.value && student.value.sessions[0]) pick(student.value.sessions[0].id)
}

const attempts = ref({ tracked: false })
const retaking = ref(false)
const retakeMessage = ref('')

async function pick(id) {
  try {
    picked.value = await api.session(id)
  } catch (e) {
    error.value = e.message
    return
  }
  retakeMessage.value = ''
  attempts.value = { tracked: false }
  if (picked.value.identity && picked.value.identity.method === 'class_list') {
    try { attempts.value = await api.attempts(id) } catch { /* older gateway */ }
  }
}

async function allowRetake() {
  const s = picked.value
  if (!s || !window.confirm(`Let ${s.student_label} take this exam one more time? Their earlier sessions stay saved.`)) return
  retaking.value = true
  error.value = ''
  try {
    attempts.value = await api.allowRetake(s.id, 'Allowed from the Exams tab')
    retakeMessage.value = `Done. ${s.student_label} can now start a new session for this exam.`
  } catch (e) { error.value = e.message }
  finally { retaking.value = false }
}

// End exam: for a session that is still open (a student who walked away, or one the professor has to stop)
async function endExam(row) {
  if (ending.value) return
  if (!window.confirm('End this exam now? The student cannot continue it. Recordings and transcript are kept.')) return
  ending.value = true
  error.value = ''
  try {
    await api.endByProfessor(row.id)
    const answer = await api.sessions()
    rows.value = answer.sessions
    loadedAt.value = serverNowMs(answer, Date.now())
    if (picked.value) await pick(picked.value.id)
  } catch (e) {
    error.value = e.message
  } finally { ending.value = false }
}

async function removeSession(row) {
  if (deleting.value) return
  const activeWarning = row.status === 'active' ? ' This exam is in progress; its student will need to start a new session.' : ''
  if (!window.confirm(`Delete the session for ${row.student_label} from ${fmtDate(row.created)}? This permanently removes its answer recordings and transcript.${activeWarning}`)) return
  deleting.value = true
  error.value = ''
  try {
    await api.deleteSession(row.id)
    rows.value = rows.value.filter(r => r.id !== row.id)
    if (picked.value?.id === row.id) picked.value = null
    if (!student.value) go(path.value.course, path.value.exam)
    else if (!picked.value && student.value.sessions.length) await pick(student.value.sessions[0].id)
  } catch (e) {
    error.value = e.message
  } finally { deleting.value = false }
}

// The report opens in this same window (the box's WebKit window ignores new-window links). Its "Back to Sessions"
// link reloads the app, so remember where the professor was and reopen that student's session.
function rememberPlace() {
  try { window.sessionStorage.setItem(RETURN_KEY, JSON.stringify({ ...path.value, id: picked.value?.id })) } catch { /* private window */ }
}
function takePlace() {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(RETURN_KEY) || 'null')
    window.sessionStorage.removeItem(RETURN_KEY)
    return saved
  } catch { return null }
}

onMounted(async () => {
  try {
    const [c, s] = await Promise.all([api.courses(), api.sessions()])
    courses.value = c.courses
    rows.value = s.sessions
    loadedAt.value = serverNowMs(s, Date.now())
    const place = takePlace()
    if (place && place.course) {
      go(place.course, place.exam, place.student)
      if (place.id && student.value && student.value.sessions.some((row) => row.id === place.id)) await pick(place.id)
    }
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.student-details { display: grid; grid-template-columns: auto 1fr; gap: 8px 20px; }
.checkin { display: grid; gap: 6px; justify-items: start; margin: 12px 0 16px; padding: 12px 14px; border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); }
.checkin-line { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 0; font-size: var(--sf-fs-sm); color: var(--sf-text-2); }
.retake-message { margin: 0; color: var(--sf-ok); font-weight: 600; }
.student-details dt { font-weight: 600; }
.student-details dd { margin: 0; overflow-wrap: anywhere; }
.error { color: var(--sf-brick); font-weight: 600; }
.row-actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs); margin: var(--sf-space-2xs) 0 var(--sf-space-sm); }
.sessions { display: grid; gap: var(--sf-space-md); }
.tile-open { color: var(--sf-ok); font-weight: 650; }
.tile-open.none { color: var(--sf-text-3); }
.exam-list { display: grid; gap: var(--sf-space-sm); }
.exam-list > p { margin: 0; }
.exam-card { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: var(--sf-space-sm) var(--sf-space-lg); padding: var(--sf-space-md) var(--sf-space-lg); min-width: 0; }
.exam-main { display: grid; gap: var(--sf-space-2xs); min-width: 0; flex: 1 1 260px; }
.exam-main .tile-title { margin: 0; padding: 0; border: 0; }
.exam-side { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-xs) var(--sf-space-md); }
.switch { display: inline-flex; align-items: center; gap: var(--sf-space-xs); font-weight: 650; cursor: pointer; }
.switch input { width: 20px; height: 20px; accent-color: var(--sf-accent); }
.switch-note { color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.switch-note.closed { color: var(--sf-brick); }
.exam-level { display: grid; gap: var(--sf-space-md); }
.exam-level > * { min-width: 0; }
.progress-line { margin: 0 0 var(--sf-space-xs); font-weight: 600; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.progress p.small { margin: var(--sf-space-xs) 0 0; }
.not-started { margin: var(--sf-space-xs) 0 var(--sf-space-sm); padding-left: var(--sf-space-lg); }
.pad { padding: var(--sf-space-lg); }
h2 { margin: 0 0 var(--sf-space-sm); }
/* the path, set as a quiet line of links */
.crumbs { display: flex; flex-wrap: wrap; gap: var(--sf-space-2xs); align-items: center; color: var(--sf-text-3); font-size: var(--sf-fs-ui); padding-bottom: var(--sf-space-xs); }
.crumbs button { border: 0; background: none; color: var(--sf-accent-text); font: inherit; font-weight: 600; cursor: pointer; padding: 2px var(--sf-space-2xs); text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 3px; text-decoration-color: var(--sf-line-strong); overflow-wrap: anywhere; text-align: left; }
.crumbs button:hover { text-decoration-color: currentColor; }
.crumbs button.here { color: var(--sf-text); cursor: default; text-decoration: none; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 260px), 1fr)); gap: var(--sf-space-md); }
.tile { display: grid; gap: var(--sf-space-2xs); align-content: start; padding: var(--sf-space-md) var(--sf-space-lg) var(--sf-space-lg); text-align: left; color: var(--sf-text); font: inherit; cursor: pointer; transition: border-color var(--sf-dur-fast) var(--sf-ease-out), transform var(--sf-dur-fast) var(--sf-ease-out); min-width: 0; }
.tile:hover { border-color: var(--sf-accent); }
.tile:active { transform: translateY(1px); }
.tile-title { font-family: var(--sf-font-display); font-weight: 400; font-size: var(--sf-fs-h2); line-height: 1.2; margin-bottom: var(--sf-space-xs); padding-bottom: var(--sf-space-sm); border-bottom: var(--sf-rule) solid var(--sf-line); overflow-wrap: anywhere; }
.tile-meta { color: var(--sf-text-3); font-size: var(--sf-fs-sm); font-variant-numeric: tabular-nums; }
/* students and sessions: ruled rows */
.row-item { display: grid; gap: 2px; width: 100%; text-align: left; padding: var(--sf-space-sm) var(--sf-space-md); margin: 0; border: 0; border-top: var(--sf-rule) solid var(--sf-line); border-radius: 0; background: transparent; color: var(--sf-text); font: inherit; cursor: pointer; transition: background-color var(--sf-dur-fast) var(--sf-ease-out); }
.row-item:last-child { border-bottom: var(--sf-rule) solid var(--sf-line); }
.row-item:hover { background: var(--sf-surface-2); }
.row-item.on { background: var(--sf-select); box-shadow: inset 0 0 0 1px var(--sf-accent); }
.row-item.on .row-title { color: var(--sf-accent-text); }
.row-title { font-weight: 650; overflow-wrap: anywhere; }
.row-meta { color: var(--sf-text-3); font-size: var(--sf-fs-sm); font-variant-numeric: tabular-nums; }
.student-level { display: grid; grid-template-columns: minmax(230px, 0.5fr) minmax(0, 1.5fr); gap: var(--sf-space-md); align-items: start; }
.student-level > * { min-width: 0; }
.detail-head { display: flex; justify-content: space-between; align-items: flex-end; gap: var(--sf-space-md); flex-wrap: wrap; margin-bottom: var(--sf-space-md); padding-bottom: var(--sf-space-md); border-bottom: var(--sf-rule) solid var(--sf-line); }
.detail-head > div { min-width: 0; }
.detail-head h2 { margin: 0; }
.detail-head p { margin: var(--sf-space-2xs) 0 0; }
.head-actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs); }
.notes { margin-top: var(--sf-space-lg); padding-top: var(--sf-space-md); border-top: var(--sf-rule) solid var(--sf-line); }
.bar-actions { display: flex; justify-content: flex-end; align-items: center; gap: var(--sf-space-xs); margin-top: var(--sf-space-sm); }
.saved { margin-right: auto; color: var(--sf-ok); font-size: var(--sf-fs-sm); font-weight: 600; }
@media (max-width: 900px) { .student-level { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 600px) { .pad { padding: var(--sf-space-md); } .tile { padding: var(--sf-space-md); } }
</style>
