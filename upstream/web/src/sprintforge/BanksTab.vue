<!--
  BanksTab.vue: the professor's Question banks tab, used by ProfessorView.vue.
  Left: the course and exam index (api.courses, api.modes) with inline New course and New exam forms
  (api.saveCourse, api.saveExam). Right: the open exam's editor, with MaterialsPanel.vue (course files and
  drafted questions), the question list (topic, priority, order, hide, remove, probe hints, an optional written
  follow-up and strong-answer points), an Add your own question form, and the opening and closing lines.
  Save questions maps the editor fields back to probe_hints, follow_up and strong_points and posts the bank
  (POST /gw/interview/bank in Live, where the gateway writes config/question-banks/{bank id}.json; Demo keeps
  edits in the in-browser demo store). A draft accepted in MaterialsPanel is already in the saved bank; it
  arrives through the accepted event and is shown here, and a lone placeholder question is dropped.
  2026-11-11: Upload question list, for any exam (it used to exist only on Setup, and only in Index cards mode).
  The file (Word, PowerPoint, PDF, CSV, Markdown or text) goes to api.uploadQuestionList; the gateway adds its
  questions to the saved bank and answers with it. The new questions are added to the editor too, so unsaved
  edits stay and a later Save questions keeps both.
-->
<template>
  <section class="banks">
    <div class="sf-card pad tree">
      <h2>Courses and exams</h2>
      <p v-if="loading" role="status">Loading courses and exams...</p>
      <p v-else-if="!error && !courses.length" class="sf-muted">No courses have been created yet.</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <button v-if="error" class="sf-btn small" :disabled="loading" @click="load">Retry loading</button>
      <div v-for="c in courses" :key="c.id" class="course">
        <p class="course-title">{{ c.title }} <span v-if="c.code" class="code">{{ c.code }}</span></p>
        <button
          v-for="e in c.exams"
          :key="e.id"
          class="exam-item"
          :class="{ on: sel.course === c.id && sel.exam === e.id }"
          @click="openExam(c, e)"
        >
          <span class="exam-title">{{ e.title }}</span>
          <span class="exam-meta">{{ modeLabel(e.mode) }} · {{ examCountLabel(e) }} · {{ e.materials }} files</span>
        </button>
        <div v-if="addingExamFor === c.id" class="inline-form">
          <input v-model="newExam.title" class="sf-input" placeholder="Exam name, e.g. Final oral exam" />
          <select v-model="newExam.mode" class="sf-select">
            <option v-for="m in modes" :key="m.id" :value="m.id">{{ m.label }}{{ m.ready ? '' : ' (placeholder)' }}</option>
          </select>
          <div class="inline-actions">
            <button class="sf-btn small" @click="addingExamFor = null">Cancel</button>
            <button class="sf-btn small primary" :disabled="!newExam.title.trim()" @click="createExam(c)">Add exam</button>
          </div>
        </div>
        <button v-else class="link" @click="startExam(c.id)">+ New exam in this course</button>
      </div>
      <div v-if="addingCourse" class="inline-form">
        <input v-model="newCourse.title" class="sf-input" placeholder="Course name, e.g. CIS 454 Systems Analysis" />
        <input v-model="newCourse.code" class="sf-input" placeholder="Code, e.g. CIS 454" />
        <div class="inline-actions">
          <button class="sf-btn small" @click="addingCourse = false">Cancel</button>
          <button class="sf-btn small primary" :disabled="!newCourse.title.trim()" @click="createCourse">Add course</button>
        </div>
      </div>
      <button v-else class="sf-btn small new" @click="addingCourse = true">New course</button>
    </div>

    <div v-if="bank" class="editor">
      <div class="sf-card pad">
        <div class="editor-head">
          <div>
            <p class="sf-eyebrow">{{ courseTitle }}</p>
            <h2>{{ examTitle }}</h2>
          </div>
          <span v-if="bank.sample" class="sf-badge gold">Sample, invented questions</span>
        </div>
      </div>

      <MaterialsPanel
        :key="`${sel.course}/${sel.exam}`"
        :course="sel.course"
        :exam="sel.exam"
        @uploaded="refreshCourses"
        @accepted="onAccepted"
        @write-own="writeOwnFrom"
      />

      <div class="sf-card pad">
        <div class="section-head">
          <h3>{{ bankHeading(bank.questions) }}</h3>
          <div class="head-actions">
            <label class="sf-btn small upload-list" :class="{ busy: listBusy }">
              {{ listBusy ? 'Uploading' : 'Upload question list' }}
              <input type="file" accept=".docx,.pptx,.pdf,.csv,.md,.txt" class="sr-only" :disabled="listBusy" @change="uploadList" />
            </label>
            <button class="sf-btn small" @click="focusOwn">Add your own question</button>
          </div>
        </div>
        <p class="sf-muted list-help">Upload question list reads a Word, PowerPoint, PDF, CSV, Markdown or text file: one question per numbered or bulleted line, or per line that ends with a question mark. A line starting with "Follow-up:" becomes the follow-up of the question above it.</p>
        <p v-if="listMessage" class="notice" role="status">{{ listMessage }}</p>
        <p v-if="listError" class="error" role="alert">{{ listError }}</p>
        <p v-if="notice" class="notice">{{ notice }}</p>
        <div v-for="(q, i) in bank.questions" :key="q._key" class="q" :class="{ hidden: q.hidden }">
          <div class="q-top">
            <span class="q-num">{{ i + 1 }}</span>
            <input v-model="q.topic" class="sf-input topic" placeholder="Topic" />
            <select v-model="q.priority" class="sf-select prio" :aria-label="`Priority for question ${i + 1}`">
              <option value="high">High priority</option>
              <option value="normal">Normal</option>
              <option value="low">Low priority</option>
            </select>
            <div class="q-tools">
              <button class="sf-btn small" :disabled="i === 0" aria-label="Move up" @click="move(i, -1)">Up</button>
              <button class="sf-btn small" :disabled="i === bank.questions.length - 1" aria-label="Move down" @click="move(i, 1)">Down</button>
              <button class="sf-btn small" @click="q.hidden = !q.hidden">{{ q.hidden ? 'Show' : 'Hide' }}</button>
              <button class="sf-btn small danger" @click="bank.questions.splice(i, 1)">Remove</button>
            </div>
          </div>
          <p v-if="originText(q)" class="origin">{{ originText(q) }}</p>
          <label class="sf-field"><span>Question</span><textarea v-model="q.text" class="sf-textarea" rows="2" placeholder="The question, as the avatar should say it"></textarea></label>
          <label class="sf-field">
            <span>Expected answer for the main question</span>
            <select v-model="q.answerRequirement" class="sf-input" aria-label="Expected answer requirement"><option value="auto">Infer from the question</option><option value="identify">Identify / list the items</option><option value="explain">Explain the expected points</option></select><small>One bullet per line. Add accepted alternatives with |, e.g. Associations | connections.</small><textarea v-model="q.pointsText" class="sf-textarea" rows="3" placeholder="Write one bullet per line describing what the expected answer should include."></textarea>
          </label>
          <details class="extras">
            <summary>Follow-up question</summary>
            <fieldset class="follow-choice"><legend>Follow-up for this question</legend>
              <label><input v-model="q.followUpMode" type="radio" :name="`follow-${q._key}`" value="none" /> None</label>
              <label><input v-model="q.followUpMode" type="radio" :name="`follow-${q._key}`" value="written" /> Write the follow-up myself</label>
              <label><input v-model="q.followUpMode" type="radio" :name="`follow-${q._key}`" value="generated" /> Let the model create it</label>
            </fieldset>
            <template v-if="q.followUpMode === 'written'">
              <label class="sf-field"><span>Written follow-up question</span><input v-model="q.followUp" class="sf-input" placeholder="Write exactly what the examiner should ask." /></label>
              <label class="sf-field"><span>Expected answer for this follow-up</span><select v-model="q.followAnswerRequirement" class="sf-input" aria-label="Expected answer for this follow-up requirement"><option value="auto">Infer from the question</option><option value="identify">Identify / list the items</option><option value="explain">Explain the expected points</option></select><small>One bullet per line. Add accepted alternatives with |, e.g. Associations | connections.</small><textarea v-model="q.followPointsText" class="sf-textarea" rows="3" placeholder="Write one bullet per line describing what the follow-up answer should include."></textarea></label>
            </template>
            <label v-else-if="q.followUpMode === 'generated'" class="sf-field"><span>Guidance for the model’s follow-up</span><textarea v-model="q.hintsText" class="sf-textarea" rows="2" placeholder="Tell the model what to explore in its follow-up. Separate topics with semicolons, e.g. explain the system boundary; give an example."></textarea><small>This guides the model when it writes a follow-up. It is not read aloud or shown to the student.</small></label>
          </details>
        </div>

        <section ref="ownForm" class="own" aria-labelledby="own-title">
          <h4 id="own-title">Add your own question</h4>
          <p v-if="own.source" class="origin">
            Writing from {{ own.source.file }}, {{ own.source.where }}.
            <button class="link" @click="own.source = null">Clear the source</button>
          </p>
          <div class="own-grid">
            <label class="sf-field"><span>Topic (optional)</span><input v-model="own.topic" class="sf-input" placeholder="For example: Gear ratios" /></label>
            <label class="sf-field">
              <span>Priority</span>
              <select v-model="own.priority" class="sf-select">
                <option value="high">High priority</option>
                <option value="normal">Normal</option>
                <option value="low">Low priority</option>
              </select>
            </label>
          </div>
          <label class="sf-field">
            <span>Question, as the avatar should say it</span>
            <textarea ref="ownText" v-model="own.text" class="sf-textarea" rows="3"></textarea>
          </label>
          <label class="sf-field"><span>Expected answer for the main question</span><select v-model="own.answerRequirement" class="sf-input" aria-label="Expected answer requirement"><option value="auto">Infer from the question</option><option value="identify">Identify / list the items</option><option value="explain">Explain the expected points</option></select><small>One bullet per line. Add accepted alternatives with |, e.g. Associations | connections.</small><textarea v-model="own.points" class="sf-textarea" rows="3" placeholder="Write one bullet per line describing what the expected answer should include."></textarea></label>
          <fieldset class="follow-choice"><legend>Follow-up for this question</legend>
            <label><input v-model="own.followUpMode" type="radio" name="new-follow" value="none" /> None</label>
            <label><input v-model="own.followUpMode" type="radio" name="new-follow" value="written" /> Write the follow-up myself</label>
            <label><input v-model="own.followUpMode" type="radio" name="new-follow" value="generated" /> Let the model create it</label>
          </fieldset>
          <p class="help">Used with question bank settings. Written questions or model guidance enable a follow-up; choosing None does not.</p>
          <template v-if="own.followUpMode === 'written'">
            <label class="sf-field"><span>Written follow-up question</span><input v-model="own.follow_up" class="sf-input" placeholder="Write exactly what the examiner should ask." /></label>
            <label class="sf-field"><span>Expected answer for this follow-up</span><select v-model="own.followAnswerRequirement" class="sf-input" aria-label="Expected answer for this follow-up requirement"><option value="auto">Infer from the question</option><option value="identify">Identify / list the items</option><option value="explain">Explain the expected points</option></select><small>One bullet per line. Add accepted alternatives with |, e.g. Associations | connections.</small><textarea v-model="own.followPoints" class="sf-textarea" rows="3" placeholder="Write one bullet per line describing what the follow-up answer should include."></textarea></label>
          </template>
          <label v-else-if="own.followUpMode === 'generated'" class="sf-field"><span>Guidance for the model’s follow-up</span><textarea v-model="own.guidance" class="sf-textarea" rows="2" placeholder="Tell the model what to explore in its follow-up. Separate topics with semicolons."></textarea><small>This guides the model; it is not read aloud or shown to the student.</small></label>
          <p class="help">Expected answers guide advisory suggestions. Students do not see them; grading stays outside this system.</p>
          <div class="own-actions">
            <button class="sf-btn" @click="resetOwn">Clear</button>
            <button class="sf-btn primary" :disabled="!own.text.trim()" @click="addOwn">Add to the bank and save</button>
          </div>
        </section>

        <details class="lines">
          <summary>Opening and closing lines</summary>
          <label class="sf-field"><span>Opening line</span><textarea v-model="bank.opening" class="sf-textarea" rows="2"></textarea></label>
          <label class="sf-field"><span>Closing line</span><textarea v-model="bank.closing" class="sf-textarea" rows="2"></textarea></label>
        </details>
        <div class="bar-actions">
          <span class="saved" v-if="savedAt">Saved {{ savedAt }}</span>
          <button class="sf-btn primary" @click="save">Save questions</button>
        </div>
      </div>
    </div>
    <div v-else class="sf-card pad empty">
      <p class="sf-muted">Pick an exam on the left to see and edit its questions.</p>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { api, clock, modeLabel } from './api.js'
import MaterialsPanel from './MaterialsPanel.vue'
import { bankHeading, examCountLabel } from './profRules.js'
import { questionListMessage } from './uploads.js'

// ---- state: the course index, the open bank and the add-course, add-exam and own-question forms ----
const PLACEHOLDER = 'Replace this with your first question.'
const courses = ref([])
const modes = ref([])
const sel = ref({ course: '', exam: '' })
const bank = ref(null)
const savedAt = ref('')
const notice = ref('')
const error = ref('')
const loading = ref(false)
const addingCourse = ref(false)
const newCourse = ref({ title: '', code: '' })
const addingExamFor = ref(null)
const newExam = ref({ title: '', mode: 'oral_exam' })
const ownForm = ref(null)
const ownText = ref(null)
const blankOwn = () => ({ topic: '', text: '', follow_up: '', points: '', answerRequirement: 'auto', followAnswerRequirement: 'auto', followUpMode: 'none', followPoints: '', guidance: '', priority: 'normal', source: null })
const own = ref(blankOwn())
const listBusy = ref(false)   // a question list upload is running
const listMessage = ref('')   // what it added and what it did not read
const listError = ref('')
let keySeed = 0

// ---- derived values and editor helpers ----
const course = computed(() => courses.value.find((c) => c.id === sel.value.course))
const exam = computed(() => course.value && course.value.exams.find((e) => e.id === sel.value.exam))
const courseTitle = computed(() => (course.value ? course.value.title : ''))
const examTitle = computed(() => (exam.value ? exam.value.title : ''))
const lines = (text) => (text || '').split('\n').map((s) => s.trim().replace(/^[-•*]\s*/, '')).filter(Boolean)
const isPlaceholder = (q) => (q.text || '').trim() === PLACEHOLDER && !(q.topic || '').trim()

// a bank question as the editor holds it: the saved fields plus editable text for hints, follow-up and points
function forEditor(q) {
  return {
    ...q, answerRequirement: q.answer_requirement || 'auto', followAnswerRequirement: q.follow_up_answer_requirement || 'auto', priority: q.priority || 'normal', hidden: !!q.hidden, hintsText: (q.probe_hints || []).join('; '),
    followUpMode: q.follow_up_mode || (q.follow_up ? 'written' : q.probe_hints?.length ? 'generated' : 'none'), followPointsText: (q.follow_up_strong_points || []).join('\n'), followUp: q.follow_up || '', pointsText: (q.strong_points || []).join('\n'), _key: ++keySeed
  }
}

function originText(q) {
  const where = q.source && q.source.file ? `${q.source.file}${q.source.where ? `, ${q.source.where}` : ''}` : ''
  if (q.origin === 'materials') return `Drafted from materials${where ? `: ${where}` : ''}`
  if (q.origin === 'professor') return where ? `Written by you, from ${where}` : 'Written by you'
  return ''
}

const extrasCount = (q) => (q.followUp.trim() ? 1 : 0) + (lines(q.pointsText).length ? 1 : 0)

// ---- loading the index and opening an exam's bank ----
async function load() {
  loading.value = true
  error.value = ''
  try {
    const [c, m] = await Promise.all([api.courses(), api.modes()])
    courses.value = c.courses
    modes.value = m.modes
    if (!bank.value) {
      const chosen = courses.value.find((item) => item.id === sel.value.course) || courses.value[0]
      const exam = chosen?.exams.find((item) => item.id === sel.value.exam) || chosen?.exams[0]
      if (exam) await openExam(chosen, exam)
    }
  } catch (e) {
    error.value = `Courses and exams could not be loaded: ${e.message}`
  } finally {
    loading.value = false
  }
}

async function refreshCourses() {
  courses.value = (await api.courses()).courses
}

async function openExam(c, e) {
  error.value = ''
  savedAt.value = ''
  notice.value = ''
  listMessage.value = ''
  listError.value = ''
  own.value = blankOwn()
  sel.value = { course: c.id, exam: e.id }
  bank.value = null
  try {
    const data = await api.bank(e.bank_id)
    data.questions = data.questions.map(forEditor)
    bank.value = data
  } catch (e) {
    error.value = `This exam could not be loaded: ${e.message}`
  }
}

// ---- editing and saving the questions ----
function move(i, delta) {
  const list = bank.value.questions
  const [item] = list.splice(i, 1)
  list.splice(i + delta, 0, item)
}

async function save() {
  error.value = ''
  try {
    if (bank.value.questions.some(q => q.followUpMode === 'written' && !q.followUp.trim())) throw new Error('Enter each written follow-up or choose Let the model create it.')
    const payload = {
      ...bank.value,
      questions: bank.value.questions.map((q, i) => ({
        id: q.id || `q${i + 1}`, topic: q.topic, text: q.text, priority: q.priority, hidden: q.hidden,
        probe_hints: (q.hintsText || '').split(';').map((s) => s.trim()).filter(Boolean),
        answer_requirement: q.answerRequirement, follow_up_answer_requirement: q.followAnswerRequirement, follow_up_mode: q.followUpMode, follow_up_strong_points: lines(q.followPointsText), follow_up: (q.followUp || '').trim(), strong_points: lines(q.pointsText),
        origin: q.origin, source: q.source, type: q.type, difficulty: q.difficulty
      }))
    }
    await api.saveBank(payload)
    savedAt.value = clock()
    await refreshCourses()
    return true
  } catch (e) {
    error.value = e.message
    return false
  }
}

// ---- questions from MaterialsPanel, and the own-question form ----
function dropPlaceholder() {
  const list = bank.value.questions
  if (list.length === 1 && isPlaceholder(list[0])) list.splice(0, 1)
}

// a draft the professor accepted is already in the bank on disk; show it here too, so a later Save keeps it
function onAccepted({ question }) {
  dropPlaceholder()
  bank.value.questions.push(forEditor(question))
  notice.value = `Added to the bank: "${question.text}"`
  refreshCourses()
}

// Upload question list: the gateway has already added the file's questions to the saved bank (result.bank). Show
// the new ones here as well, after whatever is being edited, so a later Save questions keeps them and keeps the edits.
async function uploadList(event) {
  const file = event.target.files && event.target.files[0]
  event.target.value = ''
  if (!file || !bank.value) return
  listBusy.value = true
  listMessage.value = ''
  listError.value = ''
  const course = sel.value.course
  const exam = sel.value.exam
  try {
    const result = await api.uploadQuestionList(course, exam, file)
    if (sel.value.course === course && sel.value.exam === exam && bank.value) { // still the same exam on screen
      const have = new Set(bank.value.questions.map((q) => q.id))
      const added = ((result.bank && result.bank.questions) || []).filter((q) => !have.has(q.id))
      if (added.length) dropPlaceholder()
      for (const q of added) bank.value.questions.push(forEditor(q))
      listMessage.value = questionListMessage(result, file.name)
    }
    refreshCourses().catch(() => {}) // the count beside the exam; the questions themselves are already on screen
  } catch (e) {
    listError.value = e.message
  } finally {
    listBusy.value = false
  }
}

async function focusOwn() {
  await nextTick()
  if (ownForm.value) ownForm.value.scrollIntoView({ behavior: 'smooth', block: 'center' })
  if (ownText.value) ownText.value.focus({ preventScroll: true })
}

function writeOwnFrom(topic) {
  own.value = { ...blankOwn(), topic: topic.topic || '', source: { file: topic.source.file, where: topic.source.where } }
  focusOwn()
}

function resetOwn() {
  own.value = blankOwn()
}

async function addOwn() {
  const form = own.value
  if (form.followUpMode === 'written' && !form.follow_up.trim()) { error.value = 'Write the follow-up question or choose Let the model create it.'; return }
  dropPlaceholder()
  bank.value.questions.push(forEditor({
    id: `p${Date.now().toString(36)}`, topic: form.topic.trim(), text: form.text.trim(), priority: form.priority, hidden: false,
    probe_hints: form.guidance.split(';').map(s => s.trim()).filter(Boolean), answer_requirement: form.answerRequirement, follow_up_answer_requirement: form.followAnswerRequirement, follow_up_mode: form.followUpMode, follow_up_strong_points: lines(form.followPoints), follow_up: form.follow_up.trim(), strong_points: lines(form.points), origin: 'professor',
    source: form.source || undefined
  }))
  if (await save()) {
    notice.value = `Added to the bank and saved: "${form.text.trim()}"`
    own.value = blankOwn()
  }
}

// ---- new courses and exams ----
async function createCourse() {
  error.value = ''
  try {
    await api.saveCourse({ title: newCourse.value.title, code: newCourse.value.code })
    newCourse.value = { title: '', code: '' }
    addingCourse.value = false
    await refreshCourses()
  } catch (e) {
    error.value = e.message
  }
}

function startExam(courseId) {
  addingExamFor.value = courseId
  newExam.value = { title: '', mode: 'oral_exam' }
}

async function createExam(c) {
  error.value = ''
  try {
    const created = await api.saveExam({ course_id: c.id, title: newExam.value.title, mode: newExam.value.mode })
    addingExamFor.value = null
    await refreshCourses()
    const fresh = courses.value.find((x) => x.id === c.id)
    await openExam(fresh, fresh.exams.find((e) => e.id === created.id))
  } catch (e) {
    error.value = e.message
  }
}

onMounted(load)
</script>

<style scoped>
.follow-choice { border: 0; padding: 12px 0; display: grid; gap: 10px; }
.follow-choice legend { font-weight: 600; }
.follow-choice label { display: flex; gap: 8px; align-items: center; }
.banks { display: grid; grid-template-columns: minmax(250px, 0.55fr) minmax(0, 1.5fr); gap: var(--sf-space-lg); align-items: start; }
.pad { padding: var(--sf-space-lg); }
h2 { margin: 0 0 var(--sf-space-sm); }
h3 { margin: 0; }
h4 { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); font-weight: 700; color: var(--sf-text); }
/* left column: an index of courses, each exam one ruled line */
.tree { display: grid; gap: var(--sf-space-lg); }
.tree > h2 { margin: 0; }
.course { display: grid; gap: 0; }
.course-title { margin: 0 0 var(--sf-space-xs); font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); font-weight: 700; color: var(--sf-text); overflow-wrap: anywhere; }
.code { margin-left: var(--sf-space-xs); color: var(--sf-text-3); font-family: var(--sf-font); font-size: var(--sf-fs-label); font-weight: 650; letter-spacing: 0.08em; }
.exam-item {
  display: grid;
  gap: 2px;
  text-align: left;
  padding: var(--sf-space-sm);
  border: 0;
  border-top: var(--sf-rule) solid var(--sf-line);
  border-radius: 0;
  background: transparent;
  color: var(--sf-text);
  font: inherit;
  cursor: pointer;
  transition: background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.exam-item { border-bottom: var(--sf-rule) solid var(--sf-line); }
.exam-item + .exam-item { border-top: 0; }
.exam-item:hover { background: var(--sf-surface-2); }
.exam-item.on { background: var(--sf-select); box-shadow: inset 0 0 0 1px var(--sf-accent); }
.exam-item.on .exam-title { color: var(--sf-accent-text); }
.exam-title { font-weight: 650; }
.exam-meta { color: var(--sf-text-3); font-size: var(--sf-fs-label); font-variant-numeric: tabular-nums; }
.link { justify-self: start; margin-top: var(--sf-space-xs); border: 0; background: none; color: var(--sf-accent-text); font: inherit; font-size: var(--sf-fs-sm); font-weight: 600; cursor: pointer; padding: 2px 0; text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 3px; text-decoration-color: var(--sf-line-strong); }
.link:hover { text-decoration-color: currentColor; }
.inline-form { display: grid; gap: var(--sf-space-xs); margin-top: var(--sf-space-xs); padding: var(--sf-space-sm); border: var(--sf-rule) dashed var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); }
.inline-actions { display: flex; justify-content: flex-end; gap: var(--sf-space-xs); flex-wrap: wrap; }
.new { justify-self: start; }
/* right column: the exam, its materials, its questions */
.editor { display: grid; gap: var(--sf-space-md); min-width: 0; }
.editor-head { display: flex; justify-content: space-between; align-items: flex-end; gap: var(--sf-space-sm); flex-wrap: wrap; }
.editor-head > div { min-width: 0; }
.editor-head h2 { margin: 0; }
.section-head { display: flex; justify-content: space-between; align-items: center; gap: var(--sf-space-sm); flex-wrap: wrap; margin-bottom: var(--sf-space-md); padding-bottom: var(--sf-space-sm); border-bottom: var(--sf-rule) solid var(--sf-line); }
.head-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-sm); }
.upload-list { position: relative; cursor: pointer; }
.upload-list.busy { opacity: 0.7; pointer-events: none; }
.upload-list:focus-within { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
.list-help { margin: 0 0 var(--sf-space-sm); font-size: var(--sf-fs-sm); line-height: 1.5; }
.notice { margin: 0 0 var(--sf-space-sm); padding: var(--sf-space-xs) var(--sf-space-sm); border-left: var(--sf-rule-heavy) solid var(--sf-ok); color: var(--sf-ok); font-size: var(--sf-fs-sm); font-weight: 600; overflow-wrap: anywhere; }
/* questions: ruled entries, not boxes in a box */
.q { display: grid; gap: var(--sf-space-xs); padding: var(--sf-space-md) 0; border-bottom: var(--sf-rule) solid var(--sf-line); transition: opacity var(--sf-dur) var(--sf-ease-out); }
.q.hidden { opacity: 0.6; border-bottom-style: dashed; }
.q-top { display: flex; gap: var(--sf-space-xs); align-items: center; flex-wrap: wrap; }
.q-num { width: 30px; height: 30px; border-radius: var(--sf-radius-sm); display: grid; place-items: center; background: var(--sf-purple); color: var(--sf-ink-on-purple); font-family: var(--sf-font-display); font-weight: 700; font-size: var(--sf-fs-ui); font-variant-numeric: tabular-nums; flex: none; }
.topic { flex: 1; min-width: 140px; width: auto; }
.prio { width: 150px; }
.q-tools { display: flex; gap: var(--sf-space-2xs); flex-wrap: wrap; }
.origin { margin: 0; color: var(--sf-text-3); font-size: var(--sf-fs-label); font-weight: 600; letter-spacing: 0.02em; overflow-wrap: anywhere; }
.extras { display: grid; gap: var(--sf-space-sm); }
.extras summary { cursor: pointer; color: var(--sf-text-2); font-weight: 600; font-size: var(--sf-fs-sm); }
.extras summary:hover { color: var(--sf-accent-text); }
.extras[open] summary { margin-bottom: var(--sf-space-xs); }
/* add your own: the same fields as a bank entry, set apart by a heavier rule */
.own { display: grid; gap: var(--sf-space-sm); margin-top: var(--sf-space-lg); padding: var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line-strong); border-top: var(--sf-rule-heavy) solid var(--sf-accent); border-radius: var(--sf-radius-sm); background: var(--sf-surface); scroll-margin: var(--sf-space-2xl); }
.own-grid { display: grid; grid-template-columns: minmax(0, 1fr) 180px; gap: var(--sf-space-sm) var(--sf-space-md); }
.help { margin: 0; color: var(--sf-text-3); font-size: var(--sf-fs-label); max-width: 72ch; }
.own-actions { display: flex; justify-content: flex-end; gap: var(--sf-space-xs); flex-wrap: wrap; }
.lines { margin: var(--sf-space-md) 0 0; display: grid; gap: var(--sf-space-sm); }
.lines summary { cursor: pointer; color: var(--sf-text-2); font-weight: 600; font-size: var(--sf-fs-ui); margin-bottom: var(--sf-space-xs); }
.lines summary:hover { color: var(--sf-accent-text); }
.bar-actions { display: flex; justify-content: flex-end; align-items: center; gap: var(--sf-space-xs); margin-top: var(--sf-space-md); padding-top: var(--sf-space-md); border-top: var(--sf-rule) solid var(--sf-line); flex-wrap: wrap; }
.saved { margin-right: auto; color: var(--sf-ok); font-size: var(--sf-fs-sm); font-weight: 600; }
.error { margin: var(--sf-space-sm) 0 0; color: var(--sf-brick); font-weight: 600; }
.empty { display: grid; place-items: center; min-height: 200px; }
@media (max-width: 900px) { .banks { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 600px) {
  .pad { padding: var(--sf-space-md); }
  .prio { width: 100%; }
  .topic { min-width: 0; flex-basis: calc(100% - 40px); }
  .own-grid { grid-template-columns: minmax(0, 1fr); }
}

.q > .sf-field { margin-top: var(--sf-space-md); }
.q > .sf-field > span { color: var(--sf-accent-text); font-weight: 700; }
.extras { border-top: 1px solid var(--sf-line); padding-top: var(--sf-space-md); margin-top: var(--sf-space-md); }
.extras .sf-field { margin-top: var(--sf-space-sm); }

.q { border: 1px solid var(--sf-line); border-left: 4px solid var(--sf-purple); border-radius: var(--sf-radius); padding: 24px; margin: 20px 0; background: var(--sf-surface); }
.q-top { padding-bottom: 16px; border-bottom: 1px solid var(--sf-line); }
.q > .sf-field { margin-top: 20px; }
.q .extras { background: var(--sf-ground); padding: 16px; }
@media (max-width: 650px) { .q { padding: 16px; } }
</style>
