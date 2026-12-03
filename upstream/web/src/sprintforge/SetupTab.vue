<!--
  SetupTab.vue: the professor's Setup tab, the setup the student view uses when a student presses Begin. Used by
  ProfessorView.vue. On open it loads courses, modes, avatars and the saved setup in parallel through api.js.
  Save setup posts it (POST /gw/interview/config in Live; the gateway keeps it in runtime/interview-config.json;
  Demo keeps it in the in-browser demo store). Preview voice plays api.voicePreview (POST /gw/tts in Live, a
  recorded clip in Demo). Open student view opens the student flow in this window as a demo that saves nothing
  (studentGuards.js professorDemoUrl; Exit demo comes back here). Auto-close (2026-11-11): Close an unfinished attempt
  after N minutes of no activity (0 never) and an optional Closes on time, both enforced by the gateway. An exam that carries the settings it
  was written for (the demo exams; examPresets.js) shows them with Use these settings, which fills this form and
  saves nothing. The avatar picker lists every preset
  and every ready custom avatar. With the Index cards mode chosen, the exam details show how many of the 25 cards
  have questions, an Upload question list button (api.uploadQuestionList: a study guide's questions join the bank)
  and, when cards are missing, Draft the missing cards (api.fillBoard: drafted from course materials, reviewed
  before they reach the bank; Accept all is api.acceptAllDrafts, or review them one by one in Question banks).
  Below the form: "Ready to run" (profRules.js readiness: questions, examiner, mode, class list, saved or not, each
  row marked OK or Check in words; the class list row waits for the class list read, and a failed read says so),
  where students go, and after a save what students now get; a professor with no
  course yet is sent to Question banks (emits go); and "Consent notice students see" shows the notice the student
  page shows (api.consentDocument, read only: replacing it is an operator task, docs/consent.md).
-->
<template>
  <section class="grid-2">
    <div class="sf-card pad">
      <p class="sf-eyebrow">Prepare</p><h2>Set up your next exam</h2>
      <p class="sf-muted intro-line">Choose the exam, follow-up options, and examiner your students will see.</p>
      <div v-if="loaded && !courses.length" class="first-steps" role="status">
        <p class="first-title">You have no course yet.</p>
        <p>Open Question banks, press New course, then New exam, then come back here.</p>
        <button class="sf-btn small primary" @click="emit('go', 'banks')">Open Question banks</button>
      </div>
      <p v-if="config.other_professor_active" class="note" role="status">Another professor's exam is the one students get right now. Saving this setup replaces it.</p>
      <div class="form">
        <section class="setup-group"><h3 class="group-title"><span>1</span> Exam details</h3>
        <div class="row">
          <label class="sf-field">
            <span>Course</span>
            <select v-model="config.course_id" class="sf-select" @change="chooseCourse">
              <option v-for="c in courses" :key="c.id" :value="c.id">{{ c.title }}</option>
            </select>
          </label>
          <label class="sf-field">
            <span>Exam</span>
            <select v-model="config.exam_id" class="sf-select" @change="chooseExam">
              <option v-for="e in exams" :key="e.id" :value="e.id">{{ examOptionLabel(e) }}</option>
            </select>
          </label>
        </div>
        <!-- an exam saved with another mode than the one it was written for: say so, and offer the exam's own -->
        <p v-if="examModeDiffers" class="note" role="status">
          This exam was written for {{ modeName(selectedExam.mode) }}. Mode is set to {{ modeName(config.mode) }}.
          <button class="sf-btn small" @click="pickMode">Use the exam's mode</button>
        </p>
        <!-- an exam that carries the settings it was written for (examPresets.js): one click fills this form -->
        <div v-if="presetLine" class="preset-note">
          <p><strong>This exam comes with its own settings:</strong> {{ presetLine }}, and its examiner and background.</p>
          <button class="sf-btn small primary" @click="usePreset">Use these settings</button>
          <p v-if="presetNote" class="preset-done" role="status">{{ presetNote }}</p>
        </div>
        <div class="row">
          <label class="sf-field">
            <span>Mode</span>
            <select v-model="config.mode" class="sf-select">
              <option v-for="m in modes" :key="m.id" :value="m.id" :disabled="!m.ready">{{ m.label }}{{ m.ready ? '' : ' (coming soon)' }}</option>
            </select>
          </label>
          <label class="sf-field">
            <span>{{ cardsMode ? 'Cards to answer per session' : 'Questions per session' }}</span>
            <input v-model.number="config.questions" type="number" min="1" :max="cardsMode ? Math.max(1, cardCount) : selectedExam ? selectedExam.visible_questions : 60" class="sf-input" />
          </label>
        </div>
        <!-- Index cards: one card per visible question on a 5 x 5 table; the student flips any card, answers it and one follow-up -->
        <div v-if="cardsMode && selectedExam" class="cards-panel">
          <div class="cards-meter" aria-hidden="true"><i v-for="n in 25" :key="n" :class="{ on: n <= cardCount }"></i></div>
          <div class="cards-copy">
            <p class="cards-title">{{ cardCount }} of 25 cards have questions</p>
            <p class="sf-muted small">Each visible question in this exam is one card. Students flip any card, answer it, then answer one follow-up on it.
              <template v-if="cardCount < 25"> With fewer than 25 questions the table is smaller.</template></p>
            <div class="cards-actions">
              <label class="sf-btn small">
                Upload question list
                <input type="file" accept=".docx,.pptx,.pdf,.csv,.md,.txt" class="sr-only" :disabled="cardsBusy" @change="uploadList" />
              </label>
              <button v-if="cardCount < 25" class="sf-btn small primary" :disabled="cardsBusy" @click="fillBoard">
                {{ cardsBusy === 'fill' ? 'Drafting questions...' : `Draft the missing ${25 - cardCount} from course materials` }}
              </button>
              <button v-if="drafted > 0" class="sf-btn small" :disabled="cardsBusy" @click="acceptAll">Accept all {{ drafted }} drafted</button>
            </div>
            <p v-if="cardsMessage" class="small cards-message" role="status">{{ cardsMessage }}</p>
            <p v-if="drafted > 0" class="sf-muted small">Drafted questions reach the cards only after you accept them. To read or edit them one by one, open Question banks.</p>
          </div>
        </div>
        <p v-if="selectedMode && !selectedMode.ready" class="note">
          {{ selectedMode.label }} is a placeholder. For now it runs like an oral exam.
        </p>
        </section><section class="setup-group"><h3 class="group-title"><span>2</span> Question delivery</h3>
        <div class="row">
          <label class="sf-field">
            <span>Follow-up questions</span>
            <select v-model="config.follow_up_policy" class="sf-select">
              <option :value="null">Use question bank settings</option>
              <option value="none">None</option>
              <option value="when_vague">Only when an answer is vague</option>
              <option value="one_per_question">One per question</option>
            </select>
          </label>
          <label v-if="config.follow_up_policy === 'when_vague'" class="sf-field">
            <span>Most follow-ups per question</span>
            <select v-model="config.max_follow_ups" class="sf-select" :disabled="config.follow_up_policy !== 'when_vague'">
              <option :value="null">Use question bank limit</option>
              <option :value="0">0</option>
              <option :value="1">1</option>
              <option :value="2">2</option>
            </select>
            <small>This limit applies to the vague-answer option. The other enabled modes ask at most one follow-up per question.</small>
          </label>
        </div>
        <details class="sf-disclosure">
          <summary>Additional settings</summary>
        <div class="row">
          <label class="sf-field">
            <span>Question order</span>
            <select v-model="config.question_order" class="sf-select">
              <option value="in_order">In the order set for the exam</option>
              <option value="random">Random (high priority questions first)</option>
            </select>
          </label>
          <label class="sf-field">
            <span>Time limit per answer</span>
            <select v-model="config.time_limit_seconds" class="sf-select">
              <option :value="null">No limit</option>
              <option :value="30">30 seconds</option>
              <option :value="60">1 minute</option>
              <option :value="120">2 minutes</option>
              <option :value="180">3 minutes</option>
              <option :value="300">5 minutes</option>
            </select>
          </label>
          <label class="sf-field">
            <span>Redos allowed per question</span>
            <select v-model.number="config.redos_allowed" class="sf-select">
              <option :value="0">None: the first recording is the answer</option>
              <option :value="1">1</option>
              <option :value="2">2</option>
              <option :value="3">3</option>
            </select>
          </label>
        </div>
        <label class="soft-toggle">
          <input v-model="config.show_transcript_to_student" type="checkbox" />
          <span>Show students what was heard (the transcript of each answer) during the exam</span>
        </label>
        <p class="sf-muted small">
          Off: students can still listen back to a recording and redo it, but see no text. You always see every transcript in Exams.
        </p>
        <label class="sf-field answer-style">
          <span>How students answer</span>
          <select v-model="config.answer_style" class="sf-select">
            <option value="hold">Hold to talk: hold the button or the space bar while answering</option>
            <option value="hands_free">Hands-free, like a video call: just talk, and pause when done</option>
          </select>
        </label>
        <p class="sf-muted small">
          Hands-free: the microphone turns on during the student's turn and the answer is sent after a 2-second pause.
          Students redo by saying so ("can I redo that one?"), even after the examiner has moved on; the redos allowed above
          still apply, and you still see the earlier answer in Exams, marked withdrawn. Headphones work best.
        </p>
        </details>

        </section><section class="setup-group"><h3 class="group-title"><span>3</span> Choose an examiner</h3>
        <div class="sf-field">
          <span class="sr-only">Examiner avatar</span>
          <div class="avatar-pick">
            <button
              v-for="a in pickable"
              :key="a.id"
              type="button"
              class="avatar-card"
              :class="{ on: config.avatar_id === a.id }"
              @click="config.avatar_id = a.id"
            >
              <span class="pic">
                <img :src="a.image_url" :alt="a.name" :class="{ 'pixel-pic': a.render === 'pixel' }" />
                <span v-if="a.render === 'sprite'" class="sprite-tag">2D sprite</span>
                <span v-if="a.render === 'pixel'" class="sprite-tag">Pixel</span>
              </span>
              <span class="avatar-name">{{ a.name }}</span>
              <span class="avatar-meta">{{ renderLabel(a.render) }} · {{ voiceName(a.voice) }}</span>
            </button>
          </div>
          <p class="sf-muted small">Create or upload avatars in the Avatars tab.</p>
        </div>
        </section><section class="setup-group"><h3 class="group-title"><span>4</span> Exam background</h3>
        <p class="sf-muted small group-lede">The room students see behind the examiner, like a video-call background.</p>
        <div class="bg-layout">
          <!-- what the student will see: the chosen examiner over the chosen background -->
          <div class="bg-preview" aria-label="Preview of the student's view">
            <ExamStage :background="previewBackground" :soft="config.background_soft" :cutout="previewCutout">
              <PixelAvatar v-if="selectedAvatar && selectedAvatar.render === 'pixel'" :key="'p' + selectedAvatar.id"
                           :avatar-id="selectedAvatar.id" :version="selectedAvatar.pixel_version || 0" compact
                           :fallback-src="selectedAvatar.image_url" :label="selectedAvatar.name" />
              <PuppetAvatar v-else-if="selectedAvatar && selectedAvatar.render === 'puppet'" :key="'u' + selectedAvatar.id"
                            :rig="puppetRig(selectedAvatar)" :cutout="previewCutout" compact
                            :fallback-src="selectedAvatar.image_url" :label="selectedAvatar.name" />
              <SpriteAvatar v-else-if="selectedAvatar && selectedAvatar.render === 'sprite'" :key="'s' + selectedAvatar.id"
                            :avatar-id="selectedAvatar.id" compact :fallback-src="selectedAvatar.image_url" :label="selectedAvatar.name" />
              <img v-else-if="selectedAvatar" class="preview-still" :src="selectedAvatar.image_url" :alt="selectedAvatar.name" />
            </ExamStage>
            <span class="preview-tag">Student view preview</span>
          </div>
          <div class="sf-field">
            <span class="sr-only">Exam background</span>
            <div class="bg-pick">
              <button type="button" class="bg-card" :class="{ on: config.background_id === 'none' }" @click="config.background_id = 'none'">
                <span class="bg-thumb plain"></span>
                <span class="bg-name">None</span>
                <span class="bg-meta">Plain stage</span>
              </button>
              <button
                v-for="b in backgrounds"
                :key="b.id"
                type="button"
                class="bg-card"
                :class="{ on: config.background_id === b.id }"
                @click="config.background_id = b.id"
              >
                <img class="bg-thumb" :src="b.image_url" :alt="b.name" loading="lazy" />
                <span class="bg-name">{{ b.name }}</span>
                <span class="bg-meta">{{ b.kind === 'preset' ? 'Preset' : 'Uploaded' }}</span>
              </button>
            </div>
            <label class="soft-toggle">
              <input v-model="config.background_soft" type="checkbox" :disabled="config.background_id === 'none'" />
              <span>Soft focus: blur the background slightly so the examiner stands out</span>
            </label>
            <p v-if="config.background_id !== 'none' && selectedAvatar && !selectedAvatar.cutout" class="sf-muted small">
              {{ selectedAvatar.name }} has its own photo backdrop, so its edges are blended into the room.
            </p>
            <p class="sf-muted small">Upload your own backgrounds in the Avatars &amp; backgrounds tab.</p>
          </div>
        </div>
        </section><section class="setup-group"><h3 class="group-title"><span>5</span> Student check-in</h3>
        <p class="sf-muted small group-lede">Who may start this exam, how long a session lasts, and how many tries each student gets.</p>
        <div class="row">
          <label class="sf-field">
            <span>Check students</span>
            <select v-model="config.identity_check" class="sf-select">
              <option value="class_list">Against the class list (name and JAC card number)</option>
              <option value="off">Off: anyone can start (practice)</option>
            </select>
          </label>
          <label class="sf-field">
            <span>Time allowed per session (minutes)</span>
            <input v-model.number="config.session_minutes" type="number" min="5" max="240" step="5" class="sf-input" placeholder="No limit" />
            <small>Counted from the first start. A disconnected student can come back and continue until it runs out.</small>
          </label>
        </div>
        <!-- auto-close (2026-11-11): the gateway ends stale attempts and hides the exam after its close time -->
        <div class="row">
          <label class="sf-field">
            <span>Close an unfinished attempt after N minutes of no activity</span>
            <input v-model.number="config.idle_close_minutes" type="number" min="0" max="10080" step="5" class="sf-input" />
            <small>{{ idleCloseText(config.idle_close_minutes) }}</small>
          </label>
          <label class="sf-field">
            <span>Closes on (optional)</span>
            <input v-model="closesLocal" type="datetime-local" class="sf-input" />
            <small>After this date and time students can no longer choose this exam, and attempts in progress are ended with what was answered kept. Leave it empty to keep the exam open.</small>
          </label>
        </div>
        <div v-if="config.identity_check === 'class_list'" class="row">
          <label class="sf-field">
            <span>Attempts allowed per student</span>
            <select v-model.number="config.attempts_allowed" class="sf-select">
              <option :value="1">1 (one session per exam)</option>
              <option :value="2">2</option>
              <option :value="3">3</option>
            </select>
            <small>You can allow one more for a single student in Exams.</small>
          </label>
        </div>
        <!-- the class list belongs to the course: one upload covers every exam in it -->
        <div class="roster" :class="{ missing: config.identity_check === 'class_list' && rosterRead === 'loaded' && !roster.exists }">
          <div class="roster-head">
            <div>
              <p class="roster-title">Class list for {{ selectedCourse ? selectedCourse.title : 'this course' }}</p>
              <p v-if="roster.exists" class="sf-muted small">{{ roster.count }} student{{ roster.count === 1 ? '' : 's' }} · from {{ roster.source }} · updated {{ fmtDate(roster.updated) }}</p>
              <p v-else-if="rosterRead === 'loading'" class="sf-muted small" role="status">Checking the class list.</p>
              <p v-else-if="rosterRead === 'failed'" class="sf-muted small" role="alert">{{ ROSTER_UNREAD }}</p>
              <p v-else class="sf-muted small">No class list yet.<template v-if="config.identity_check === 'class_list'"> Students cannot start until you upload one.</template></p>
            </div>
            <div class="roster-actions">
              <label class="sf-btn small primary upload-btn" :class="{ busy: rosterBusy }">
                {{ rosterBusy ? 'Uploading' : roster.exists ? 'Replace class list' : 'Upload class list (CSV)' }}
                <input type="file" accept=".csv,text/csv" class="sr-only" :disabled="rosterBusy || !config.course_id" @change="uploadRoster" />
              </label>
              <a class="sf-btn small" :href="api.rosterSampleUrl" download>Download sample</a>
              <button v-if="roster.exists" class="sf-btn small danger" :disabled="rosterBusy" @click="removeRoster">Remove</button>
            </div>
          </div>
          <p v-if="rosterMessage" class="small roster-message">{{ rosterMessage }}</p>
          <details v-if="roster.exists" class="sf-disclosure">
            <summary>View the class list</summary>
            <table class="roster-table">
              <thead><tr><th>First name</th><th>Last name</th><th>Preferred</th><th>JAC card number</th></tr></thead>
              <tbody>
                <tr v-for="r in roster.students" :key="r.jac_number"><td>{{ r.first_name }}</td><td>{{ r.last_name }}</td><td>{{ r.preferred_name }}</td><td>{{ r.jac_number }}</td></tr>
              </tbody>
            </table>
          </details>
          <p class="sf-muted small">Columns: first_name, last_name, jac_number, and optionally preferred_name. A Canvas gradebook export works too. {{ BOX ? 'Saved on the class server. The SprintForge team can read it.' : 'Saved only on this laptop.' }}</p>
        </div>
        </section>
      </div>
      <div class="bar-actions">
        <span class="saved" v-if="savedAt">Saved {{ savedAt }}</span>
        <button class="sf-btn" :disabled="previewing" @click="preview">{{ previewing ? 'Playing' : 'Preview voice' }}</button>
        <button class="sf-btn" @click="openStudent">Open student view</button>
        <button class="sf-btn primary" @click="save">Save setup</button>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
    </div>
    <div class="sf-card pad side ready">
      <h2>Ready to run</h2>
      <ul class="ready-list">
        <li v-for="(row, i) in ready" :key="i" :class="{ check: !row.ok }"><span class="ready-mark">{{ row.ok ? 'OK' : 'Check' }}</span><span>{{ row.text }}</span></li>
      </ul>
      <p v-if="savedSummary && !dirty" class="now-get" role="status">{{ savedSummary }}</p>
      <p class="sf-muted small">{{ defaultsText({ identityCheck: config.identity_check, sessionMinutes: config.session_minutes }) }}</p>
      <p class="small">Students open <strong class="origin">{{ studentAddress }}</strong> and choose Student.</p>
      <p class="sf-muted small">Open student view runs a demo: nothing is saved, and Exit demo brings you back here. A test run started from the student page itself is saved like a real exam; delete it in Exams.</p>
    </div>
    <div class="sf-card pad side">
      <h2>How a session runs</h2>
      <ol class="how">
        <li>The student enters their details, reviews the recording notice, and confirms both consent steps. The avatar greets them and asks the first question.</li>
        <li>They answer out loud. Speech is transcribed locally and submitted answer recordings are kept for professor playback.</li>
        <li>The examiner asks the next question or a follow-up according to your settings.</li>
        <li>Review transcripts and recordings in Exams. Optional AI suggestions are available; grading takes place outside SprintForge.</li>
      </ol>
      <p class="sf-muted small">{{ BOX ? 'Sessions are stored on this box only, in the team profile.' : 'Session records are saved with this installation.' }}</p>
    </div>
    <div class="sf-card pad side">
      <h2>Consent notice students see</h2>
      <template v-if="notice">
        <p class="sf-muted small">Version: {{ notice.version }}<template v-if="notice.sha256"> · text fingerprint (SHA-256, first 12 characters): {{ notice.sha256.slice(0, 12) }}</template></p>
        <div class="notice-text" tabindex="0" role="region" aria-label="The consent notice text">{{ notice.text }}</div>
      </template>
      <p v-else class="sf-muted small">{{ noticeError || 'Loading the notice.' }}</p>
      <p class="sf-muted small">This wording is a prototype and is not university-approved. The team replaces it when the instructor approves a form (docs/consent.md).</p>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { api, clock, fmtDate, voiceName } from './api.js'
import { closeTimeToLocal, defaultsText, examOptionLabel, idleCloseText, localToCloseTime, modeForExam, readiness, ROSTER_UNREAD, studentAddressText, studentsGetText } from './profRules.js'
import { professorDemoUrl } from './studentGuards.js'
import { questionListMessage } from './uploads.js'
import ExamStage from './ExamStage.vue'
import PixelAvatar from './PixelAvatar.vue'
import PuppetAvatar from './PuppetAvatar.vue'
import SpriteAvatar from './SpriteAvatar.vue'
import { applyPreset, pickExam, presetMessage, presetSummary } from './examPresets.js'

// Box build (VITE_SF_BOX=1, replaced at build time): the page runs on the Ubuntu box, not the laptop
const BOX = import.meta.env.VITE_SF_BOX === '1'

const courses = ref([])
const modes = ref([])
const avatars = ref([])
const backgrounds = ref([])
const roster = ref({ exists: false, count: 0, students: [] })
// 'loading' until the class list read for the chosen course has answered, then 'loaded' or 'failed'. Until then
// nothing on this page may say that there is no class list.
const rosterState = ref('loading')
const rosterBusy = ref(false)
const rosterMessage = ref('')
const config = ref({ course_id: '', exam_id: '', mode: 'oral_exam', questions: 5, follow_up_policy: null, max_follow_ups: null, avatar_id: '', question_order: 'in_order', time_limit_seconds: null, background_id: 'none', background_soft: false, identity_check: 'off', session_minutes: 30, attempts_allowed: 1, redos_allowed: 1, show_transcript_to_student: false, answer_style: 'hold', idle_close_minutes: 60, closes_at: null })
// "Closes on" in this computer's time; the setup keeps it as an ISO time in UTC
const closesLocal = computed({
  get: () => closeTimeToLocal(config.value.closes_at),
  set: (value) => { config.value.closes_at = localToCloseTime(value) }
})
const savedAt = ref('')
const error = ref('')
const previewing = ref(false)
const emit = defineEmits(['go']) // go('banks'): ProfessorView.vue opens that tab
const loaded = ref(false) // the first load finished, so "no course yet" is known and not a flash
const lastSaved = ref('') // the setup as last loaded or saved, as JSON: the form is dirty when it differs
const savedSummary = ref('') // "Students now get: ..." after a successful save
const notice = ref(null) // the consent notice the student page shows (api.consentDocument)
const noticeError = ref('')
const studentAddress = studentAddressText(typeof window !== 'undefined' ? window.location : null)

const exams = computed(() => (courses.value.find((c) => c.id === config.value.course_id) || { exams: [] }).exams)
const selectedExam = computed(() => exams.value.find((e) => e.id === config.value.exam_id))
const selectedCourse = computed(() => courses.value.find((c) => c.id === config.value.course_id))
const selectedMode = computed(() => modes.value.find((m) => m.id === config.value.mode))
const dirty = computed(() => JSON.stringify(config.value) !== lastSaved.value)
// Index cards: the table holds one card per visible question, at most 25
const cardsMode = computed(() => config.value.mode === 'index_cards')
const cardCount = computed(() => Math.min(25, selectedExam.value ? selectedExam.value.visible_questions : 0))
const cardsBusy = ref('')
const cardsMessage = ref('')
const drafted = ref(0)
async function refreshCourses() {
  courses.value = (await api.courses()).courses
}
async function uploadList(event) {
  const file = event.target.files && event.target.files[0]
  event.target.value = ''
  if (!file) return
  cardsBusy.value = 'upload'
  cardsMessage.value = ''
  try {
    const result = await api.uploadQuestionList(config.value.course_id, config.value.exam_id, file)
    await refreshCourses()
    cardsMessage.value = questionListMessage(result, file.name) // also names the lines that were not read as questions
  } catch (e) { cardsMessage.value = e.message }
  finally { cardsBusy.value = '' }
}
async function fillBoard() {
  cardsBusy.value = 'fill'
  cardsMessage.value = 'Drafting questions from the course materials. This can take a minute or two.'
  try {
    const result = await api.fillBoard(config.value.course_id, config.value.exam_id)
    drafted.value = (await api.drafts(config.value.course_id, config.value.exam_id)).drafts.length
    cardsMessage.value = result.message
  } catch (e) { cardsMessage.value = e.message }
  finally { cardsBusy.value = '' }
}
async function acceptAll() {
  cardsBusy.value = 'accept'
  try {
    const result = await api.acceptAllDrafts(config.value.course_id, config.value.exam_id)
    await refreshCourses()
    drafted.value = (await api.drafts(config.value.course_id, config.value.exam_id)).drafts.length
    cardsMessage.value = `Accepted ${result.accepted} drafted question${result.accepted === 1 ? '' : 's'}.${result.message ? ' ' + result.message : ''}`
  } catch (e) { cardsMessage.value = e.message }
  finally { cardsBusy.value = '' }
}
watch(() => [config.value.mode, config.value.exam_id], async () => { // waiting drafts for this exam, so Accept all shows
  drafted.value = 0
  cardsMessage.value = ''
  if (!cardsMode.value || !config.value.exam_id) return
  try { drafted.value = (await api.drafts(config.value.course_id, config.value.exam_id)).drafts.length } catch { /* Demo, or an older gateway */ }
})
const renderLabel = (render) => ({ lipsync: 'Lip-sync', sprite: '2D sprite', pixel: 'Pixel art', puppet: 'Talking animation' }[render] || 'Animated image')
const pickable = computed(() => avatars.value.filter((a) => a.status === 'ready' || a.kind === 'preset'))
const selectedAvatar = computed(() => avatars.value.find((a) => a.id === config.value.avatar_id))
// with no course chosen there is no class list to read: that is a finished answer, not a wait
const rosterRead = computed(() => (config.value.course_id ? rosterState.value : 'loaded'))
const ready = computed(() => readiness({ exam: selectedExam.value, avatar: selectedAvatar.value, mode: selectedMode.value,
  identityCheck: config.value.identity_check, rosterExists: roster.value.exists, rosterState: rosterRead.value, dirty: dirty.value }))
const previewBackground = computed(() => backgrounds.value.find((b) => b.id === config.value.background_id) || null)
const previewCutout = computed(() => Boolean(previewBackground.value && selectedAvatar.value && selectedAvatar.value.cutout))
const puppetRig = (a) => `${import.meta.env.BASE_URL}avatars/${a.id}-puppet/`

// choosing an exam sets the mode it was written for; the saved setup is never changed on load, only when the
// professor picks an exam or presses "Use the exam's mode"
function pickMode() {
  config.value.mode = modeForExam(selectedExam.value, config.value.mode)
}
const examModeDiffers = computed(() => Boolean(selectedExam.value && selectedExam.value.mode && selectedExam.value.mode !== config.value.mode))
const modeName = (id) => (modes.value.find((m) => m.id === id) || { label: String(id || '').replace(/_/g, ' ') }).label

// The station keeps one saved setup, not one per exam. An exam may carry the settings it was written for (the
// demo exams do): Use these settings copies them into this form. Students get them only after Save setup.
const presetLine = computed(() => presetSummary(selectedExam.value, modes.value))
const presetNote = ref('')
function usePreset() {
  const result = applyPreset(config.value, selectedExam.value, { avatars: avatars.value, backgrounds: backgrounds.value, modes: modes.value })
  config.value = result.config
  presetNote.value = presetMessage(result)
}
// another exam: its own note. One string, not an array: an array is a new value every time the form object is
// replaced, which Use these settings itself does, and the note would be cleared the moment it was written
watch(() => `${config.value.course_id}/${config.value.exam_id}`, () => { presetNote.value = '' })

// Choosing an exam (or a course, which chooses its first exam) fills in the settings the exam carries, so an exam
// named "hands-free" does not stay hold-to-talk until a second button is pressed. Nothing is saved.
async function chooseExam() {
  const result = pickExam(config.value, selectedExam.value, { avatars: avatars.value, backgrounds: backgrounds.value, modes: modes.value })
  config.value = result.config
  await nextTick() // after the watcher above cleared the last exam's note
  presetNote.value = result.filled ? presetMessage(result) : ''
}
function chooseCourse() {
  pickFirstExam()
  return chooseExam()
}

function pickFirstExam() {
  const first = exams.value[0]
  config.value.exam_id = first ? first.id : ''
  if (first) config.value.mode = first.mode
}

async function load() {
  error.value = ''
  try {
    const [c, m, a, cfg, bg] = await Promise.all([api.courses(), api.modes(), api.avatars(), api.config(), api.backgrounds().catch(() => ({ backgrounds: [] }))]) // an older gateway has no backgrounds: the rest still loads
    courses.value = c.courses
    modes.value = m.modes
    avatars.value = a.avatars
    backgrounds.value = bg.backgrounds
    config.value = { ...config.value, ...cfg }
    lastSaved.value = JSON.stringify(config.value)
    // no course chosen (a new account, or another professor's exam is the active one): offer the first course.
    // That is a change the professor has not saved, and the Ready to run card says so.
    if (courses.value.length && !config.value.course_id) {
      config.value.course_id = courses.value[0].id
      pickFirstExam()
    }
    loaded.value = true
  } catch (e) {
    error.value = e.message
  }
  loadNotice()
}

async function loadNotice() {
  try { notice.value = await api.consentDocument() } catch (e) { noticeError.value = e.message }
}

async function loadRoster() {
  rosterMessage.value = ''
  const course = config.value.course_id
  roster.value = { exists: false, count: 0, students: [] } // never another course's list while this one is read
  if (!course) return
  rosterState.value = 'loading'
  try {
    const answer = await api.roster(course)
    if (config.value.course_id !== course) return // the course changed while this was read: its own read answers
    roster.value = answer
    rosterState.value = 'loaded'
  } catch {
    if (config.value.course_id === course) rosterState.value = 'failed'
  }
}
watch(() => config.value.course_id, loadRoster)

async function uploadRoster(event) {
  const file = event.target.files && event.target.files[0]
  event.target.value = ''
  if (!file) return
  rosterBusy.value = true
  rosterMessage.value = ''
  error.value = ''
  try {
    roster.value = await api.uploadRoster(config.value.course_id, file)
    rosterState.value = 'loaded'
    const skipped = roster.value.skipped || []
    rosterMessage.value = `Imported ${roster.value.count} student${roster.value.count === 1 ? '' : 's'}.` +
      (skipped.length ? ` Skipped ${skipped.length} row${skipped.length === 1 ? '' : 's'}: ` + skipped.slice(0, 4).map((r) => `row ${r.row} (${r.reason})`).join('; ') + (skipped.length > 4 ? '; and more' : '') + '.' : '')
  } catch (e) { error.value = e.message }
  finally { rosterBusy.value = false }
}

async function removeRoster() {
  if (!window.confirm('Remove the class list for this course? Students cannot start an exam that checks the class list until you upload one again.')) return
  rosterBusy.value = true
  try { await api.deleteRoster(config.value.course_id); await loadRoster() } catch (e) { error.value = e.message }
  finally { rosterBusy.value = false }
}

async function save() {
  error.value = ''
  try {
    config.value = await api.saveConfig(config.value)
    lastSaved.value = JSON.stringify(config.value)
    savedSummary.value = studentsGetText({ course: selectedCourse.value, exam: selectedExam.value, questions: config.value.questions, mode: selectedMode.value })
    savedAt.value = clock()
  } catch (e) {
    error.value = e.message
  }
}

async function preview() {
  const avatar = avatars.value.find((a) => a.id === config.value.avatar_id)
  if (!avatar) return
  previewing.value = true
  try {
    const url = await api.voicePreview(`Hi, I'm ${avatar.name}. I'll be asking your questions today.`, avatar.voice)
    const audio = new Audio(url)
    audio.onended = () => { previewing.value = false; URL.revokeObjectURL(url) }
    await audio.play()
  } catch (e) {
    previewing.value = false
    error.value = e.message
  }
}

// the student flow as a demo: nothing is saved (studentGuards.js professorDemoUrl); Exit demo comes back here
function openStudent() {
  window.location.assign(professorDemoUrl(window.location))
}

onMounted(load)
</script>

<style scoped>
.grid-2 { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(280px, 0.75fr); gap: var(--sf-space-lg); align-items: start; }
.pad { padding: var(--sf-space-lg) var(--sf-space-xl) var(--sf-space-xl); }
h2 { margin: 0 0 var(--sf-space-2xs); }
.intro-line { margin: 0 0 var(--sf-space-lg); }
/* the form sits in courses: each row of two fields is one course, separated by a hairline */
.form { display: grid; gap: 0; border-top: var(--sf-rule) solid var(--sf-line); }
.row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--sf-space-lg); padding: var(--sf-space-md) 0; border-bottom: var(--sf-rule) solid var(--sf-line); }
.form > .sf-field { padding-top: var(--sf-space-md); }
.note { margin: 0; padding: var(--sf-space-xs) var(--sf-space-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); border-bottom: var(--sf-rule) solid var(--sf-line); }
/* Index cards: a 5 x 5 meter of the table, filled cards in purple */
.cards-panel { display: flex; gap: var(--sf-space-md); align-items: flex-start; margin-top: var(--sf-space-sm); padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); }
.cards-meter { display: grid; grid-template-columns: repeat(5, 14px); gap: 3px; flex: none; margin-top: 4px; }
.cards-meter i { width: 14px; height: 9px; border-radius: 2px; background: var(--sf-line); }
.cards-meter i.on { background: var(--sf-accent); }
.cards-copy { display: grid; gap: var(--sf-space-2xs); min-width: 0; }
.cards-title { margin: 0; font-weight: 700; }
.cards-actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs); margin-top: var(--sf-space-2xs); }
.cards-actions label { cursor: pointer; }
.cards-message { margin: 0; color: var(--sf-text-2); }
.ph { display: inline-block; margin-left: var(--sf-space-xs); padding: 0 6px; border-radius: var(--sf-radius-sm); background: var(--sf-gold); color: var(--sf-ink-on-gold); font-style: normal; font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; vertical-align: 1px; }
.avatar-pick { display: grid; grid-template-columns: repeat(auto-fill, minmax(136px, 1fr)); gap: var(--sf-space-sm); }
.avatar-card {
  display: grid;
  gap: var(--sf-space-2xs);
  align-content: start;
  padding: var(--sf-space-xs);
  border-radius: var(--sf-radius);
  border: var(--sf-rule) solid var(--sf-line);
  background: var(--sf-surface-2);
  color: var(--sf-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  min-width: 0;
  transition: border-color var(--sf-dur-fast) var(--sf-ease-out), background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.avatar-card:hover { border-color: var(--sf-line-strong); }
.avatar-card img { width: 100%; aspect-ratio: 3 / 4; object-fit: cover; border-radius: var(--sf-radius-sm); background: var(--sf-stage); display: block; }
.pic { position: relative; display: block; margin-bottom: var(--sf-space-2xs); }
.sprite-tag { position: absolute; left: 6px; top: 6px; padding: 1px 6px; border-radius: var(--sf-radius-sm); background: var(--sf-surface); border: var(--sf-rule) solid var(--sf-line-strong); color: var(--sf-text); font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; }
/* pixel art keeps hard pixels */
.avatar-card img.pixel-pic { object-fit: contain; background: var(--sf-stage); image-rendering: pixelated; }
.avatar-card.on { border-color: var(--sf-accent); background: var(--sf-select); box-shadow: inset 0 0 0 1px var(--sf-accent); }
.avatar-card.on .avatar-name { color: var(--sf-accent-text); }
.avatar-name { font-weight: 650; overflow-wrap: anywhere; }
.avatar-meta { color: var(--sf-text-3); font-size: var(--sf-fs-label); line-height: 1.4; }
.bar-actions { display: flex; justify-content: flex-end; align-items: center; gap: var(--sf-space-xs); margin-top: var(--sf-space-lg); padding-top: var(--sf-space-lg); border-top: var(--sf-rule) solid var(--sf-line); flex-wrap: wrap; }
.saved { margin-right: auto; color: var(--sf-ok); font-size: var(--sf-fs-sm); font-weight: 600; }
/* the numbered steps read like a printed procedure */
.side .how { list-style: none; counter-reset: step; margin: var(--sf-space-md) 0 var(--sf-space-md); padding: 0; color: var(--sf-text-2); border-top: var(--sf-rule) solid var(--sf-line); }
.side .how li { counter-increment: step; display: grid; grid-template-columns: 28px minmax(0, 1fr); gap: var(--sf-space-sm); margin: 0; padding: var(--sf-space-sm) 0; border-bottom: var(--sf-rule) solid var(--sf-line); font-size: var(--sf-fs-ui); line-height: 1.55; }
.side .how li::before { content: counter(step); font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); line-height: 1.2; color: var(--sf-accent-text); }
.side.pad { padding: var(--sf-space-lg); }
/* Ready to run: each row says OK or Check in words, so the state never depends on colour alone */
.ready-list { list-style: none; margin: var(--sf-space-sm) 0; padding: 0; border-top: var(--sf-rule) solid var(--sf-line); }
.ready-list li { display: grid; grid-template-columns: 64px minmax(0, 1fr); gap: var(--sf-space-sm); padding: var(--sf-space-xs) 0; border-bottom: var(--sf-rule) solid var(--sf-line); font-size: var(--sf-fs-ui); }
.ready-mark { font-weight: 700; color: var(--sf-ok); }
.ready-list li.check .ready-mark { color: var(--sf-brick); }
.ready-list li.check { font-weight: 600; }
.now-get { margin: 0 0 var(--sf-space-sm); padding: var(--sf-space-xs) var(--sf-space-sm); border: var(--sf-rule) solid var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); font-weight: 600; overflow-wrap: anywhere; }
.ready .small { margin-top: var(--sf-space-xs); }
.origin { overflow-wrap: anywhere; }
.first-steps { display: grid; gap: var(--sf-space-xs); justify-items: start; margin: 0 0 var(--sf-space-md); padding: var(--sf-space-md); border: var(--sf-rule) solid var(--sf-gold); border-radius: var(--sf-radius); background: var(--sf-surface-2); }
.first-steps p { margin: 0; }
.first-title { font-weight: 700; }
.notice-text { max-height: 260px; overflow: auto; margin: var(--sf-space-sm) 0; padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); white-space: pre-wrap; font-size: var(--sf-fs-sm); line-height: 1.6; }
.small { font-size: var(--sf-fs-sm); margin: 0; }
.sf-field > .small { margin-top: var(--sf-space-2xs); }
.error { margin: var(--sf-space-sm) 0 0; color: var(--sf-brick); font-weight: 600; }
@media (max-width: 900px) { .grid-2, .row { grid-template-columns: minmax(0, 1fr); } .row { gap: var(--sf-space-md); } }
@media (max-width: 600px) { .pad, .side.pad { padding: var(--sf-space-md); } .avatar-pick { grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); } }

.grid-2 { grid-template-columns: minmax(0, 1fr); }
.form { border: 0; gap: 20px; margin-top: 28px; }
.setup-group { padding: 24px; background: var(--sf-ground); border: 1px solid var(--sf-line); border-radius: var(--sf-radius); }
.group-title { display: flex; align-items: center; gap: 12px; margin: 0 0 16px; font: 700 18px var(--sf-font); color: var(--sf-accent-text); }
.group-title span { display: grid; place-items: center; width: 30px; height: 30px; background: var(--sf-accent); color: var(--sf-accent-ink); font-size: 14px; }
.row { border: 0; padding: 8px 0 16px; }
.avatar-pick { grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); }
.avatar-card { grid-template-columns: 64px minmax(0, 1fr); column-gap: 12px; padding: 14px; background: var(--sf-surface); }
.avatar-card .pic { grid-row: 1 / 3; margin: 0; }
.avatar-name { align-self: end; }
.avatar-meta { grid-column: 2; }
.side .how { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px 24px; border: 0; }
.side .how li { border: 0; }
.bar-actions { background: var(--sf-surface); padding: 20px 0 0; }
@media (max-width: 650px) { .setup-group { padding: 16px; } .side .how { grid-template-columns: 1fr; } .row { grid-template-columns: 1fr; } }

/* 4. Exam background: a live preview of the student's stage beside cards shaped like the examiner cards */
.group-lede { margin: -8px 0 16px; }
.bg-layout { display: grid; grid-template-columns: minmax(280px, 0.9fr) minmax(0, 1.1fr); gap: 20px; align-items: start; }
.bg-preview { position: relative; aspect-ratio: 16 / 9; border-radius: var(--sf-radius); overflow: hidden; border: var(--sf-rule) solid var(--sf-line-strong); background: var(--sf-stage); }
.preview-still { width: 100%; height: 100%; object-fit: cover; display: block; }
.preview-tag { position: absolute; left: 8px; top: 8px; padding: 2px 8px; border-radius: var(--sf-radius-sm); background: var(--sf-surface); border: var(--sf-rule) solid var(--sf-line-strong); font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: var(--sf-text); }
.bg-pick { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: var(--sf-space-sm); }
.bg-card {
  display: grid;
  gap: 2px;
  align-content: start;
  padding: 10px;
  border-radius: var(--sf-radius);
  border: var(--sf-rule) solid var(--sf-line);
  background: var(--sf-surface);
  color: var(--sf-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  min-width: 0;
  transition: border-color var(--sf-dur-fast) var(--sf-ease-out), background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.bg-card:hover { border-color: var(--sf-line-strong); }
.bg-card.on { border-color: var(--sf-accent); background: var(--sf-select); box-shadow: inset 0 0 0 1px var(--sf-accent); }
.bg-card.on .bg-name { color: var(--sf-accent-text); }
.bg-name { font-weight: 650; overflow-wrap: anywhere; }
.bg-meta { color: var(--sf-text-3); font-size: var(--sf-fs-label); line-height: 1.4; }
.bg-thumb { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--sf-radius-sm); margin-bottom: 6px; background: var(--sf-stage); }
.bg-thumb.plain { border: var(--sf-rule) dashed var(--sf-line-strong); }
.soft-toggle { display: flex; gap: 10px; align-items: flex-start; margin: 14px 0 6px; font-size: var(--sf-fs-sm); color: var(--sf-text-2); cursor: pointer; }
.soft-toggle input { margin-top: 3px; }
.answer-style { margin-top: 14px; }
@media (max-width: 900px) { .bg-layout { grid-template-columns: 1fr; } }

/* 5. Student check-in: the course's class list */
.roster { display: grid; gap: 10px; margin-top: 8px; padding: 16px; border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius); background: var(--sf-surface); }
.roster.missing { border-color: var(--sf-gold); }
.roster-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.roster-title { margin: 0 0 2px; font-weight: 700; }
.roster-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.upload-btn { position: relative; cursor: pointer; }
.upload-btn.busy { opacity: 0.7; pointer-events: none; }
.roster-message { margin: 0; color: var(--sf-ok); font-weight: 600; }
.roster-table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: var(--sf-fs-sm); font-variant-numeric: tabular-nums; }
.roster-table th, .roster-table td { text-align: left; padding: 6px 8px; border-bottom: var(--sf-rule) solid var(--sf-line); }
.roster-table th { color: var(--sf-text-3); font-weight: 650; }

/* an exam that carries its own settings: what they are, and the one button that fills the form with them */
.preset-note { display: grid; gap: var(--sf-space-xs); justify-items: start; margin: 0 0 var(--sf-space-sm); padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-surface); font-size: var(--sf-fs-sm); }
.preset-note p { margin: 0; overflow-wrap: anywhere; }
.preset-done { color: var(--sf-ok); font-weight: 600; }
</style>
