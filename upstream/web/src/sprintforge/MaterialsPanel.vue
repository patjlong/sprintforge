<!--
  MaterialsPanel.vue: course materials and question drafting for one exam. BanksTab.vue mounts one per open exam
  (keyed by course and exam) and listens for its uploaded, accepted and write-own events.
  Course materials: upload Word, PowerPoint, Excel, PDF, CSV, Markdown or text files (api.uploadMaterial, sent as
  a raw body). The gateway stores each file and converts it to Markdown (controller/materials_md.py). View
  Markdown and Convert again use api.materialMarkdown and api.reconvertMaterial.
  Drafting: the settings (files to draw from, what to look for, focus and avoid terms, count, difficulty mix,
  question types, follow-ups, strong points, skip duplicates) load and save with api.draftSettings and
  api.saveDraftSettings. Draft runs api.draftQuestions, where the local model writes drafts
  (controller/question_drafts.py, through materials_routes.py). Each draft is accepted, edited or rejected
  with api.decideDraft. Nothing enters the bank until the professor accepts it.
  If the running gateway predates these routes (HTTP 404), the panel says so and uses FALLBACK_OPTIONS.
  Demo mode: uploading and converting need Live mode, and Draft returns drafts captured earlier.
-->
<template>
  <div class="materials">
    <div class="sf-card pad">
      <div class="section-head">
        <h3>Course materials</h3>
        <span class="sf-badge">{{ BOX ? 'Stored on the class server' : 'Stays on this computer' }}</span>
      </div>
      <p class="sf-muted small">
        Upload Word, PowerPoint, Excel, PDF, CSV, Markdown or text files for this exam. Each file is converted to
        Markdown as soon as it is stored and saved beside the original, so drafting reads plain text split at headings,
        slides and pages.
      </p>
      <label class="drop">
        <input type="file" multiple :accept="ACCEPT" @change="upload" />
        <span>{{ uploading ? 'Uploading and converting' : 'Choose files to upload' }}</span>
      </label>
      <ul v-if="materials.length" class="files">
        <li v-for="m in materials" :key="m.name">
          <div class="file-top">
            <span class="file-name" :title="m.name">{{ m.name }}</span>
            <span class="file-meta">{{ m.kind }} · {{ size(m.bytes) }} · {{ fmtDate(m.uploaded) }}</span>
          </div>
          <p class="conv" :class="converted(m) ? 'ok' : 'off'">{{ convLabel(m) }}</p>
          <p v-if="m.markdown && m.markdown.hint" class="conv-extra">{{ m.markdown.hint }}</p>
          <p v-if="m.markdown && m.markdown.warnings && m.markdown.warnings.length" class="conv-extra">
            Note: {{ m.markdown.warnings.join('; ') }}.
          </p>
          <div class="file-actions">
            <button v-if="converted(m)" class="sf-btn small" :aria-expanded="viewing.name === m.name" @click="toggleView(m)">
              {{ viewing.name === m.name ? 'Hide Markdown' : 'View Markdown' }}
            </button>
            <button class="sf-btn small" :disabled="!ready || busy[m.name]" @click="reconvert(m)">
              {{ busy[m.name] ? 'Converting' : 'Convert again' }}
            </button>
          </div>
          <div v-if="viewing.name === m.name" class="md-view">
            <p class="md-note">
              This is the Markdown drafting reads.
              <span v-if="viewing.truncated">It is long, so only the first part is shown here; drafting reads all of it.</span>
            </p>
            <p v-if="viewing.loading" class="md-note">Loading</p>
            <p v-else-if="viewing.error" class="error">{{ viewing.error }}</p>
            <pre v-else tabindex="0">{{ viewing.text }}</pre>
          </div>
        </li>
      </ul>
      <p v-else class="sf-muted small">No files yet.</p>
      <p v-if="!ready && materials.length" class="note">
        The gateway running now is older than this page, so uploads are stored but not converted to Markdown yet.
        Restart SprintForge to turn on conversion and drafting.
      </p>
    </div>

    <div class="sf-card pad">
      <div class="section-head">
        <h3>Draft questions from these materials</h3>
        <span class="sf-badge">Local model</span>
      </div>
      <p class="sf-muted small">
        Choose how drafting should read your files, then draft. Each draft comes from one section and says where it came
        from. Nothing is added to the bank until you accept it, and the system never grades.
      </p>
      <p v-if="!ready" class="note">Drafting needs the updated gateway. Restart SprintForge to turn it on.</p>

      <details class="settings" :open="settingsOpen" @toggle="settingsOpen = $event.target.open">
        <summary>Drafting settings</summary>
        <fieldset>
          <legend>Materials to draw from</legend>
          <div v-if="materials.length" class="checks column">
            <label v-for="m in materials" :key="m.name" class="check" :class="{ dim: !converted(m) }">
              <input type="checkbox" :disabled="!converted(m)" :checked="converted(m) && !settings.skip_materials.includes(m.name)"
                     @change="toggleMaterial(m.name, $event.target.checked)" />
              <span>{{ m.name }}<span v-if="!converted(m)" class="aside"> (not converted, so it cannot be used)</span></span>
            </label>
          </div>
          <p v-else class="sf-muted small">Upload a file first.</p>
        </fieldset>
        <fieldset>
          <legend>How to find what matters</legend>
          <div class="checks">
            <label v-for="(label, key) in options.identify" :key="key" class="check">
              <input v-model="settings.identify" type="checkbox" :value="key" />
              <span>{{ label }}</span>
            </label>
          </div>
        </fieldset>
        <div class="grid2">
          <label class="sf-field">
            <span>Focus on these topics or keywords</span>
            <input v-model="focusText" class="sf-input" placeholder="For example: gear ratios, sprockets" />
          </label>
          <label class="sf-field">
            <span>Avoid these topics or keywords</span>
            <input v-model="avoidText" class="sf-input" placeholder="For example: history of widgets" />
          </label>
        </div>
        <p class="field-help">Separate with commas. Sections that match a focus come first; a heading that matches an avoid is skipped.</p>
        <div class="grid2">
          <label class="sf-field">
            <span>How many questions</span>
            <input v-model.number="settings.count" class="sf-input count" type="number" min="1" :max="options.max_count" />
          </label>
          <label class="sf-field">
            <span>Difficulty mix</span>
            <select v-model="settings.difficulty" class="sf-select">
              <option v-for="(mix, key) in options.mixes" :key="key" :value="key">{{ mix.label }} ({{ splitText(mix.split) }})</option>
            </select>
          </label>
        </div>
        <fieldset>
          <legend>Question types</legend>
          <div class="checks">
            <label v-for="(label, key) in options.types" :key="key" class="check">
              <input v-model="settings.types" type="checkbox" :value="key" />
              <span>{{ label }}</span>
            </label>
          </div>
        </fieldset>
        <fieldset>
          <legend>With each question</legend>
          <div class="checks column">
            <label class="check"><input v-model="settings.follow_up" type="checkbox" /><span>Suggest one follow-up question</span></label>
            <label class="check">
              <input v-model="settings.strong_points" type="checkbox" />
              <span>Write the points a strong answer covers <span class="aside">(for you when grading, never shown to students)</span></span>
            </label>
            <label class="check">
              <input v-model="settings.skip_duplicates" type="checkbox" />
              <span>Skip questions that duplicate ones already in the bank, or drafts you accepted or rejected</span>
            </label>
          </div>
        </fieldset>
        <div class="settings-actions">
          <span v-if="settingsNote" class="saved">{{ settingsNote }}</span>
          <button class="sf-btn small" :disabled="!ready || savingSettings" @click="saveSettings">Save settings</button>
        </div>
      </details>

      <div class="draft-bar">
        <button class="sf-btn primary" :disabled="!canDraft" @click="draft">
          {{ drafting ? `Drafting, ${elapsed} s` : drafts.length ? 'Draft again' : 'Draft questions from these materials' }}
        </button>
        <span class="draft-hint">{{ draftHint }}</span>
      </div>
      <p v-if="message" class="msg" :class="messageKind">{{ message }}</p>
      <p v-if="error" class="error">{{ error }}</p>

      <section v-if="drafts.length" class="review" aria-label="Drafts to review">
        <div class="review-head">
          <h4>Drafts to review ({{ drafts.length }})</h4>
          <button class="sf-btn small" :disabled="anyBusy" @click="rejectAll">Reject all remaining</button>
        </div>
        <article v-for="d in drafts" :key="d.id" class="draft">
          <div class="draft-meta">
            <span class="sf-badge">{{ options.types[d.type] || d.type }}</span>
            <span class="sf-badge">{{ options.levels[d.difficulty] || d.difficulty }}</span>
            <span class="src">From {{ d.source.file }}, {{ d.source.where }}</span>
          </div>
          <template v-if="!edits[d.id]">
            <p class="draft-q">{{ d.question }}</p>
            <p v-if="d.follow_up" class="draft-line"><span class="lbl">Follow-up</span> {{ d.follow_up }}</p>
            <div v-if="d.strong_points && d.strong_points.length" class="draft-line">
              <span class="lbl">A strong answer covers (for you only)</span>
              <ul><li v-for="(p, i) in d.strong_points" :key="i">{{ p }}</li></ul>
            </div>
          </template>
          <div v-else class="edit-grid">
            <label class="sf-field"><span>Topic</span><input v-model="edits[d.id].topic" class="sf-input" /></label>
            <label class="sf-field"><span>Question</span><textarea v-model="edits[d.id].question" class="sf-textarea" rows="3"></textarea></label>
            <label class="sf-field"><span>Follow-up (optional)</span><input v-model="edits[d.id].follow_up" class="sf-input" /></label>
            <label class="sf-field">
              <span>Points a strong answer covers, one per line (optional)</span>
              <textarea v-model="edits[d.id].points" class="sf-textarea" rows="3"></textarea>
            </label>
          </div>
          <p v-if="d.similar_to" class="note">Similar to {{ d.similar_to }}.</p>
          <details class="why">
            <summary>Why this section, and what it says</summary>
            <p v-if="d.why && d.why.length" class="why-list">Picked because it {{ d.why.join('; ') }}.</p>
            <blockquote>{{ d.excerpt }}</blockquote>
          </details>
          <div class="draft-actions">
            <template v-if="!edits[d.id]">
              <button class="sf-btn small danger" :disabled="busy[d.id]" @click="reject(d)">Reject</button>
              <button class="sf-btn small" :disabled="busy[d.id]" @click="startEdit(d)">Edit</button>
              <button class="sf-btn small primary" :disabled="busy[d.id]" @click="accept(d)">Accept</button>
            </template>
            <template v-else>
              <button class="sf-btn small" :disabled="busy[d.id]" @click="cancelEdit(d)">Cancel</button>
              <button class="sf-btn small primary" :disabled="busy[d.id] || !edits[d.id].question.trim()" @click="accept(d, true)">Accept edited</button>
            </template>
          </div>
        </article>
      </section>

      <section v-if="topics.length" class="review" aria-label="Topics found, no questions written">
        <div class="review-head">
          <h4>Topics found, no questions written ({{ topics.length }})</h4>
        </div>
        <p class="sf-muted small">
          These sections scored well under your settings but got no usable question from the model. Draft again, or write
          your own from one of them.
        </p>
        <article v-for="(t, i) in topics" :key="`${t.source.file}-${t.source.where}-${i}`" class="draft">
          <div class="draft-meta">
            <span class="topic-name">{{ t.topic }}</span>
            <span class="src">From {{ t.source.file }}, {{ t.source.where }}</span>
          </div>
          <p v-if="t.why && t.why.length" class="why-list">Picked because it {{ t.why.join('; ') }}.</p>
          <blockquote>{{ t.excerpt }}</blockquote>
          <div class="draft-actions">
            <button class="sf-btn small" @click="emit('write-own', t)">Write my own question from this</button>
          </div>
        </article>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api, fmtDate, clock } from './api.js'

// Box build (VITE_SF_BOX=1, replaced at build time): the page is served by the class server, not a laptop
const BOX = import.meta.env.VITE_SF_BOX === '1'
const props = defineProps({ course: { type: String, required: true }, exam: { type: String, required: true } })
const emit = defineEmits(['uploaded', 'accepted', 'write-own'])

// ---- constants: accepted file types and the fallback drafting options ----
const ACCEPT = '.docx,.pptx,.xlsx,.pdf,.csv,.md,.txt,.doc,.ppt,.xls'
// used only while the running gateway predates these routes; the gateway's own copy wins once it answers
const FALLBACK_OPTIONS = {
  identify: { headings: 'Headings', bold_terms: 'Bold or key terms', objectives: 'Lines that read like learning objectives', slide_titles: 'Slide titles', tables: 'Tables' },
  types: { define: 'Define a term', explain: 'Explain a concept', compare: 'Compare two ideas', apply: 'Apply it to a scenario', process: 'Walk through a process' },
  levels: { intro: 'Foundational', core: 'Core', stretch: 'Stretch' },
  mixes: {
    easier: { label: 'Mostly foundational', split: { intro: 0.6, core: 0.3, stretch: 0.1 } },
    balanced: { label: 'Balanced', split: { intro: 0.3, core: 0.5, stretch: 0.2 } },
    harder: { label: 'Mostly stretch', split: { intro: 0.1, core: 0.4, stretch: 0.5 } }
  },
  max_count: 20
}
const FALLBACK_SETTINGS = {
  skip_materials: [], identify: ['headings', 'bold_terms', 'objectives', 'slide_titles'], focus: [], avoid: [], count: 5,
  types: ['define', 'explain', 'compare', 'apply', 'process'], difficulty: 'balanced', follow_up: true, strong_points: true, skip_duplicates: true
}

// ---- state ----
const materials = ref([])
const uploading = ref(false)
const ready = ref(true)
const options = ref(FALLBACK_OPTIONS)
const settings = ref(JSON.parse(JSON.stringify(FALLBACK_SETTINGS)))
const focusText = ref('')
const avoidText = ref('')
const settingsOpen = ref(true)
const settingsNote = ref('')
const savingSettings = ref(false)
const viewing = ref({ name: '', text: '', truncated: false, loading: false, error: '' })
const busy = reactive({})
const edits = reactive({})
const drafts = ref([])
const topics = ref([])
const drafting = ref(false)
const elapsed = ref(0)
const message = ref('')
const messageKind = ref('ok')
const error = ref('')
let timer = null

// ---- helpers and derived values ----
const converted = (m) => !!(m.markdown && m.markdown.status === 'converted')
const convLabel = (m) => (m.markdown && m.markdown.label) || 'Stored, not converted yet.'
const size = (bytes) => (bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round((bytes || 0) / 1e3))} KB`)
const splitText = (split) => `${Math.round(split.intro * 100)}% foundational, ${Math.round(split.core * 100)}% core, ${Math.round(split.stretch * 100)}% stretch`
const missingRoute = (e) => /not found|HTTP 404|\(404\)/i.test((e && e.message) || '')
const terms = (text) => text.split(/[,;\n]/).map((s) => s.trim()).filter(Boolean)

const usable = computed(() => materials.value.filter((m) => converted(m) && !settings.value.skip_materials.includes(m.name)))
const perCall = computed(() => 3 - (settings.value.follow_up ? 1 : 0) - (settings.value.strong_points ? 1 : 0))
const anyBusy = computed(() => Object.values(busy).some(Boolean))
const canDraft = computed(() => ready.value && !drafting.value && usable.value.length > 0 && settings.value.types.length > 0 &&
  settings.value.count >= 1)
const draftHint = computed(() => {
  if (!ready.value) return 'Needs the updated gateway.'
  if (!materials.value.some(converted)) return 'Upload a file that converts to Markdown first.'
  if (!usable.value.length) return 'Tick at least one file under Materials to draw from.'
  if (!settings.value.types.length) return 'Choose at least one question type.'
  const calls = Math.ceil((settings.value.count || 1) / perCall.value)
  const again = drafts.value.length ? ` Drafting again replaces the ${drafts.value.length} not yet reviewed.` : ''
  return `${settings.value.count} question${settings.value.count === 1 ? '' : 's'} from ${usable.value.length} file${usable.value.length === 1 ? '' : 's'}, about ${calls} model call${calls === 1 ? '' : 's'}.${again}`
})

// ---- drafting settings and loading the panel ----
function currentSettings() {
  return { ...settings.value, focus: terms(focusText.value), avoid: terms(avoidText.value) }
}

// settings that came from the gateway are not "unsaved changes": keep the watcher quiet until Vue has flushed them
let quiet = true
watch([settings, focusText, avoidText], () => { if (!quiet) settingsNote.value = 'Unsaved changes' }, { deep: true })

async function applySettings(s) {
  quiet = true
  settings.value = { ...JSON.parse(JSON.stringify(FALLBACK_SETTINGS)), ...s }
  focusText.value = (s.focus || []).join(', ')
  avoidText.value = (s.avoid || []).join(', ')
  await nextTick()
  quiet = false
}

async function load() {
  error.value = ''
  materials.value = (await api.materials(props.course, props.exam)).materials
  try {
    const data = await api.draftSettings(props.course, props.exam)
    ready.value = true
    options.value = data.options
    await applySettings(data.settings)
    const stored = await api.drafts(props.course, props.exam)
    drafts.value = stored.drafts
    const last = stored.last_run
    topics.value = (last && last.topics) || []
    if (last && (last.written || (last.topics && last.topics.length))) {
      message.value = `Last drafted ${fmtDate(last.at)}. ${last.message}`
      messageKind.value = 'plain'
    }
    settingsOpen.value = !drafts.value.length
  } catch (e) {
    if (missingRoute(e)) ready.value = false
    else error.value = e.message
  }
  await nextTick()
  quiet = false
  settingsNote.value = ''
}

function toggleMaterial(name, on) {
  const skip = new Set(settings.value.skip_materials)
  if (on) skip.delete(name)
  else skip.add(name)
  settings.value.skip_materials = [...skip]
}

async function saveSettings() {
  savingSettings.value = true
  error.value = ''
  try {
    await applySettings((await api.saveDraftSettings(props.course, props.exam, currentSettings())).settings)
    settingsNote.value = `Settings saved ${clock()}`
  } catch (e) {
    error.value = e.message
  } finally {
    savingSettings.value = false
  }
}

// ---- course materials: upload, View Markdown, Convert again ----
async function upload(event) {
  const files = Array.from(event.target.files || [])
  if (!files.length) return
  uploading.value = true
  error.value = ''
  try {
    for (const file of files) await api.uploadMaterial(props.course, props.exam, file)
    materials.value = (await api.materials(props.course, props.exam)).materials
    emit('uploaded')
  } catch (e) {
    error.value = e.message
  } finally {
    uploading.value = false
    event.target.value = ''
  }
}

async function toggleView(m) {
  if (viewing.value.name === m.name) {
    viewing.value = { name: '', text: '', truncated: false, loading: false, error: '' }
    return
  }
  viewing.value = { name: m.name, text: '', truncated: false, loading: true, error: '' }
  try {
    const data = await api.materialMarkdown(props.course, props.exam, m.name)
    viewing.value = { name: m.name, text: data.text, truncated: data.truncated, loading: false, error: '' }
  } catch (e) {
    viewing.value = { name: m.name, text: '', truncated: false, loading: false, error: e.message }
  }
}

async function reconvert(m) {
  busy[m.name] = true
  error.value = ''
  try {
    materials.value = (await api.reconvertMaterial(props.course, props.exam, m.name)).materials
    if (viewing.value.name === m.name) viewing.value = { name: '', text: '', truncated: false, loading: false, error: '' }
  } catch (e) {
    error.value = e.message
  } finally {
    busy[m.name] = false
  }
}

// ---- drafting and reviewing drafts: nothing enters the bank until it is accepted ----
async function draft() {
  drafting.value = true
  error.value = ''
  message.value = ''
  elapsed.value = 0
  timer = setInterval(() => { elapsed.value += 1 }, 1000)
  try {
    const result = await api.draftQuestions(props.course, props.exam, currentSettings())
    await applySettings(result.settings)
    drafts.value = result.drafts
    topics.value = result.topics
    for (const key of Object.keys(edits)) delete edits[key]
    message.value = result.message
    messageKind.value = result.ok ? 'ok' : 'warn'
    settingsNote.value = 'Settings saved with this draft'
    if (result.drafts.length) settingsOpen.value = false
  } catch (e) {
    error.value = e.message
  } finally {
    clearInterval(timer)
    drafting.value = false
  }
}

function startEdit(d) {
  edits[d.id] = { topic: d.topic || '', question: d.question, follow_up: d.follow_up || '', points: (d.strong_points || []).join('\n') }
}

function cancelEdit(d) {
  delete edits[d.id]
}

async function accept(d, edited = false) {
  busy[d.id] = true
  error.value = ''
  try {
    const change = edited ? { topic: edits[d.id].topic, question: edits[d.id].question, follow_up: edits[d.id].follow_up, strong_points: edits[d.id].points } : null
    const result = await api.decideDraft(props.course, props.exam, d.id, 'accept', change)
    drafts.value = drafts.value.filter((x) => x.id !== d.id)
    delete edits[d.id]
    emit('accepted', { question: result.question, removedPlaceholder: result.removed_placeholder })
  } catch (e) {
    error.value = e.message
  } finally {
    busy[d.id] = false
  }
}

async function reject(d) {
  busy[d.id] = true
  error.value = ''
  try {
    await api.decideDraft(props.course, props.exam, d.id, 'reject')
    drafts.value = drafts.value.filter((x) => x.id !== d.id)
    delete edits[d.id]
  } catch (e) {
    error.value = e.message
  } finally {
    busy[d.id] = false
  }
}

async function rejectAll() {
  for (const d of [...drafts.value]) await reject(d)
}

// ---- lifecycle ----
onMounted(load)
onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.materials { display: grid; gap: var(--sf-space-md); min-width: 0; }
.pad { padding: var(--sf-space-lg); }
h3 { margin: 0; }
h4 { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); font-weight: 700; color: var(--sf-text); }
.section-head { display: flex; justify-content: space-between; align-items: center; gap: var(--sf-space-sm); flex-wrap: wrap; margin-bottom: var(--sf-space-md); padding-bottom: var(--sf-space-sm); border-bottom: var(--sf-rule) solid var(--sf-line); }
.small { font-size: var(--sf-fs-sm); margin: 0 0 var(--sf-space-md); max-width: 72ch; line-height: 1.55; }
.note { margin: var(--sf-space-sm) 0; padding: var(--sf-space-xs) var(--sf-space-sm); border-left: var(--sf-rule-heavy) solid var(--sf-note-line); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); font-weight: 600; max-width: 72ch; }
.error { margin: var(--sf-space-sm) 0 0; color: var(--sf-brick); font-weight: 600; }
/* upload */
.drop { display: grid; place-items: center; padding: var(--sf-space-lg); margin-bottom: var(--sf-space-sm); border: var(--sf-rule) dashed var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-field); color: var(--sf-text-2); font-weight: 600; cursor: pointer; transition: border-color var(--sf-dur-fast) var(--sf-ease-out), color var(--sf-dur-fast) var(--sf-ease-out); }
.drop input { display: none; }
.drop:hover { border-color: var(--sf-accent); color: var(--sf-accent-text); }
.drop:focus-within { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
/* files: ruled entries, each with its conversion line */
.files { list-style: none; margin: 0; padding: 0; display: grid; border-top: var(--sf-rule) solid var(--sf-line); }
.files li { display: grid; gap: var(--sf-space-2xs); padding: var(--sf-space-sm) var(--sf-space-2xs); border-bottom: var(--sf-rule) solid var(--sf-line); min-width: 0; }
.file-top { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 2px var(--sf-space-sm); min-width: 0; }
.file-name { font-weight: 650; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.file-meta { color: var(--sf-text-3); font-size: var(--sf-fs-label); white-space: nowrap; font-variant-numeric: tabular-nums; }
.conv { margin: 0; font-size: var(--sf-fs-sm); font-weight: 600; font-variant-numeric: tabular-nums; }
.conv.ok { color: var(--sf-ok); }
.conv.off { color: var(--sf-note); }
.conv-extra { margin: 0; color: var(--sf-text-3); font-size: var(--sf-fs-label); line-height: 1.5; max-width: 80ch; }
.file-actions { display: flex; gap: var(--sf-space-xs); flex-wrap: wrap; margin-top: var(--sf-space-2xs); }
.md-view { margin-top: var(--sf-space-xs); display: grid; gap: var(--sf-space-xs); }
.md-note { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-label); }
.md-view pre {
  margin: 0; max-height: 420px; overflow: auto; padding: var(--sf-space-sm) var(--sf-space-md);
  border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); background: var(--sf-field); color: var(--sf-text);
  font-family: ui-monospace, "Cascadia Mono", Consolas, "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 12.5px; line-height: 1.55;
  white-space: pre-wrap; overflow-wrap: anywhere;
}
/* settings */
.settings { margin: 0 0 var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); background: var(--sf-surface); }
.settings > summary { cursor: pointer; padding: var(--sf-space-sm) var(--sf-space-md); font-weight: 650; color: var(--sf-text); font-size: var(--sf-fs-ui); }
.settings > summary:hover { color: var(--sf-accent-text); }
.settings[open] > summary { border-bottom: var(--sf-rule) solid var(--sf-line); }
.settings > :not(summary) { margin-left: var(--sf-space-md); margin-right: var(--sf-space-md); }
fieldset { margin-top: var(--sf-space-md); margin-bottom: 0; padding: 0; border: 0; min-width: 0; }
legend { padding: 0; margin-bottom: var(--sf-space-xs); color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 650; letter-spacing: 0.01em; }
.checks { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs) var(--sf-space-lg); }
.checks.column { flex-direction: column; gap: var(--sf-space-xs); }
.check { display: inline-flex; align-items: flex-start; gap: var(--sf-space-xs); color: var(--sf-text); font-size: var(--sf-fs-ui); line-height: 1.4; cursor: pointer; min-width: 0; overflow-wrap: anywhere; }
.check input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: var(--sf-accent); cursor: pointer; }
.check.dim { color: var(--sf-text-3); cursor: not-allowed; }
.aside { color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sf-space-sm) var(--sf-space-md); margin-top: var(--sf-space-md); }
.count { max-width: 120px; }
.field-help { margin: var(--sf-space-2xs) var(--sf-space-md) 0; color: var(--sf-text-3); font-size: var(--sf-fs-label); }
.settings-actions { display: flex; justify-content: flex-end; align-items: center; gap: var(--sf-space-sm); flex-wrap: wrap; margin-top: var(--sf-space-md); padding: var(--sf-space-sm) 0 var(--sf-space-md); border-top: var(--sf-rule) solid var(--sf-line); }
.saved { margin-right: auto; color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 600; }
/* draft */
.draft-bar { display: flex; align-items: center; gap: var(--sf-space-sm) var(--sf-space-md); flex-wrap: wrap; }
.draft-hint { color: var(--sf-text-3); font-size: var(--sf-fs-sm); max-width: 60ch; }
.msg { margin: var(--sf-space-sm) 0 0; padding: var(--sf-space-xs) var(--sf-space-sm); border-left: var(--sf-rule-heavy) solid var(--sf-line-strong); font-size: var(--sf-fs-sm); font-weight: 600; max-width: 80ch; }
.msg.ok { border-left-color: var(--sf-ok); color: var(--sf-ok); }
.msg.warn { border-left-color: var(--sf-note-line); background: var(--sf-note-bg); color: var(--sf-note); }
.msg.plain { color: var(--sf-text-2); }
.review { margin-top: var(--sf-space-lg); }
.review-head { display: flex; justify-content: space-between; align-items: center; gap: var(--sf-space-sm); flex-wrap: wrap; padding-bottom: var(--sf-space-xs); border-bottom: var(--sf-rule) solid var(--sf-line-strong); }
.review > .small { margin-top: var(--sf-space-sm); }
.draft { display: grid; gap: var(--sf-space-xs); padding: var(--sf-space-md) 0; border-bottom: var(--sf-rule) solid var(--sf-line); min-width: 0; }
.draft-meta { display: flex; align-items: center; gap: var(--sf-space-xs); flex-wrap: wrap; }
.src { color: var(--sf-text-3); font-size: var(--sf-fs-label); overflow-wrap: anywhere; }
.topic-name { font-weight: 650; }
.draft-q { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-lead); line-height: 1.45; color: var(--sf-text); max-width: 72ch; }
.draft-line { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.5; max-width: 72ch; }
.draft-line ul { margin: var(--sf-space-2xs) 0 0; padding-left: var(--sf-space-lg); }
.lbl { display: inline-block; margin-right: var(--sf-space-2xs); color: var(--sf-text-3); font-size: var(--sf-fs-label); font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; }
.why summary { cursor: pointer; color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 600; }
.why summary:hover { color: var(--sf-accent-text); }
.why-list { margin: var(--sf-space-xs) 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
blockquote { margin: var(--sf-space-xs) 0 0; padding: var(--sf-space-xs) var(--sf-space-sm); border-left: var(--sf-rule-heavy) solid var(--sf-line); color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.55; max-width: 80ch; }
.edit-grid { display: grid; gap: var(--sf-space-sm); }
.draft-actions { display: flex; justify-content: flex-end; gap: var(--sf-space-xs); flex-wrap: wrap; }
@media (max-width: 600px) {
  .pad { padding: var(--sf-space-md); }
  .grid2 { grid-template-columns: minmax(0, 1fr); }
  .file-name { white-space: normal; }
}
</style>
