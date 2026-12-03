// Demo mode's interviewer API: every method of the live api object in api.js, with the same names,
// arguments and response shapes, answered in the browser. Reads come from the captured fixtures
// (demoStore.js); edits go to the in-browser demo store; the student exam runs the scripted
// interview from fixtures/demo-script.json and speaks it with the pre-generated clips (demoVoice.js).
// Anything that truly needs the local services throws a DemoModeError with plain wording, which the
// component's own error line shows.
//
// The interview logic mirrors controller/interview.py (the session record, the student-facing state,
// the phrase rules, the move rule map and the Markdown export) so Sessions, Live and the transcript
// read a demo session exactly like a live one. Demo code never imports api.js.
import {
  clone, demoUrl, examKey, exportInfo, fixture, getState, manifest, manifestNow, markdownFixture, mutate, optionalFixture
} from './demoStore.js'
import * as voice from './demoVoice.js'

export class DemoModeError extends Error {
  constructor(message) {
    super(message)
    this.name = 'DemoModeError'
    this.demo = true
  }
}

export const DEMO_SPOKEN_NOTE = 'Demo mode: spoken answers are not transcribed. Turn Live on for speech recognition.'
export const DEMO_SPOKEN_ANSWER = '(spoken answer, not transcribed in demo mode)'
export const DEMO_DRAFT_LABEL = 'Demo: these drafts were written earlier by the local model.'
const DEMO_SESSION_NOTE = "Demo session, run in the browser: the examiner's lines were scripted, and no speech recognition or decision model ran."
const ROUTER_NOTE = 'Routing decisions choose the next step of the conversation. They are not grades; the professor grades.'
const TRANSITIONS = ['Thanks. Next question.', 'Okay, thank you. Here\'s the next one.', 'Got it. Moving on.']
const GENERIC_FOLLOW_UP = 'Can you say a bit more about that, with an example?'
const DEFAULT_OPENING = "Hi, thanks for joining. Let's begin."
const DEFAULT_CLOSING = "That's all of my questions. Thank you."
const PLACEHOLDER = 'Replace this with your first question.'
const SCRIPT_LABEL = 'answered (demo script)'
const MAX_DEMO_SESSIONS = 40
const DEFAULT_CONFIG = {
  course_id: 'sample-sad', exam_id: 'oral-midterm', mode: 'oral_exam', questions: 5, follow_up_policy: null, max_follow_ups: null,
  avatar_id: 'shadow', question_order: 'in_order', time_limit_seconds: null
}
const PRIORITY_RANK = { high: 0, normal: 1, low: 2 }
const SLUG = /^[a-z0-9][a-z0-9-]{0,47}$/
const BANK_ID = /^[a-z0-9][a-z0-9-]{0,63}$/
// used only when a fixture is missing; the captured copies win (catalog.py MODES, question_drafts.py)
const FALLBACK_MODES = [
  { id: 'oral_exam', label: 'Oral exam', ready: true },
  { id: 'interview', label: 'Interview', ready: true },
  { id: 'quiz', label: 'Quiz', ready: false },
  { id: 'interactive_material', label: 'Interactive material', ready: false },
  { id: 'user_analysis', label: 'User analysis', ready: false }
]
const DRAFT_DEFAULTS = {
  skip_materials: [], identify: ['headings', 'bold_terms', 'objectives', 'slide_titles'], focus: [], avoid: [], count: 5,
  types: ['define', 'explain', 'compare', 'apply', 'process'], difficulty: 'balanced', follow_up: true, strong_points: true, skip_duplicates: true
}
const DRAFT_OPTIONS = {
  identify: { headings: 'Headings', bold_terms: 'Bold or key terms', objectives: 'Lines that read like learning objectives', slide_titles: 'Slide titles', tables: 'Tables' },
  types: { define: 'Define a term', explain: 'Explain a concept', compare: 'Compare two ideas', apply: 'Apply it to a scenario', process: 'Walk through a process' },
  levels: { intro: 'Foundational', core: 'Core', stretch: 'Stretch' },
  mixes: {
    easier: { label: 'Mostly foundational', split: { intro: 0.6, core: 0.3, stretch: 0.1 } },
    balanced: { label: 'Balanced', split: { intro: 0.3, core: 0.5, stretch: 0.2 } },
    harder: { label: 'Mostly stretch', split: { intro: 0.1, core: 0.4, stretch: 0.5 } }
  },
  max_count: 20,
  defaults: DRAFT_DEFAULTS
}
// interview.py QUICK_RULES: (pattern, label, longest reply in words the rule may fire on)
const QUICK_RULES = [
  [/\b(stop|end|quit|finish(ed)?|wrap)\b.*\b(exam|interview|session|this|here|it up|now)\b|\b(i'?m|i am) done\b|\bdone for (today|now)\b|\b(have|need) to (go|leave)\b|^\s*(stop|quit|end it|that'?s all)\W*$/, 'stop', 14],
  [/\b(repeat|say (that|it) again|come again|pardon|didn'?t (catch|hear|understand)|what was the question|rephrase|clarify|what do you mean|ask (that|it) (another|a different) way|one more time)\b/, 'clarify', 14],
  [/^\W*(i )?(really )?(do not|don'?t) know\b|\bno (idea|clue)\b|\bskip\b|\bpass\b|\bnext (question|one)\b|\bmove (on|to the next)\b|\bdrawing a blank\b|\bblanking\b|\b(don'?t|do not|can'?t) remember\b|\bhaven'?t (learned|covered|gotten to)\b/, 'skip', 14]
]

// ---------------------------------------------------------------- small helpers
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const now = () => new Date().toISOString().replace(/\.\d{3}Z$/, '+00:00')
const pad = (n) => String(n).padStart(2, '0')
const hex = (n) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join('')
const norm = (text) => String(text || '').replace(/\s+/g, ' ').trim().toLowerCase()
const wordsOf = (text) => String(text || '').trim().split(/\s+/).filter(Boolean)
const slugify = (text) => String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48) || 'item'
const sentences = (text) => {
  const parts = String(text || '').trim().split(/(?<=[.!?])\s+/).map((s) => s.trim()).filter(Boolean)
  return parts.length ? parts : [String(text || '').trim()]
}
function sessionStamp() {
  const d = new Date()
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}-${hex(4)}`
}
// question_drafts.clean_text: one line, no Markdown bold, no em or en dashes, no leading labels
function cleanText(value, limit = 400) {
  if (value == null || typeof value === 'object') return ''
  let text = String(value).replace(/\*\*/g, '').replace(/\u2014/g, ', ').replace(/\u2013/g, '-')
  text = text.replace(/\s+/g, ' ').trim().replace(/^"+|"+$/g, '').trim()
  text = text.replace(/^(question|follow[- ]?up|q\d*)\s*[:.)]\s*/i, '').replace(/^\d+[.)]\s+/, '')
  text = text.replace(/\s+([,.?!;:])/g, '$1').replace(/,,/g, ',')
  return text.length <= limit ? text : `${text.slice(0, limit).replace(/\s+\S*$/, '')}...`
}
function points(value) {
  const items = typeof value === 'string' ? value.split(/[;\n]/) : Array.isArray(value) ? value : []
  const out = []
  for (const item of items.slice(0, 8)) {
    const text = cleanText(item, 300).replace(/^[-* ]+/, '').replace(/\.+$/, '').trim()
    if (text && !out.some((p) => p.toLowerCase() === text.toLowerCase())) out.push(text)
  }
  return out
}
const isPlaceholder = (q) => String(q.text || '').trim() === PLACEHOLDER && !String(q.topic || '').trim()

// ---------------------------------------------------------------- catalog reads
async function modesList() {
  return (await optionalFixture('fixtures/modes.json', { modes: FALLBACK_MODES })).modes || FALLBACK_MODES
}

async function avatarsList() {
  return (await fixture('fixtures/avatars.json')).avatars || []
}

async function loadBank(id) {
  const stored = getState().banks[id]
  if (stored) return clone(stored)
  if (!BANK_ID.test(id || '')) throw new Error('bad bank id')
  return fixture(`fixtures/bank/${id}.json`)
}

function counts(bank) {
  const questions = (bank && bank.questions) || []
  return { questions: questions.length, visible_questions: questions.filter((q) => !q.hidden).length }
}

// the course list as the gateway returns it, with banks edited in demo counted again
async function coursesList() {
  const st = getState()
  const rows = st.courses ? clone(st.courses) : (await fixture('fixtures/courses.json')).courses || []
  for (const course of rows) {
    for (const exam of course.exams || []) {
      const stored = st.banks[exam.bank_id]
      if (stored) Object.assign(exam, counts(stored))
      if (exam.materials == null) exam.materials = 0
    }
  }
  return rows
}

async function findExam(courseId, examId) {
  const course = (await coursesList()).find((c) => c.id === courseId)
  const exam = course && (course.exams || []).find((e) => e.id === examId)
  if (!course || !exam) throw new Error('That course or exam does not exist.')
  return { course, exam }
}

async function currentConfig() {
  const stored = getState().config
  const base = stored ? clone(stored) : await optionalFixture('fixtures/config.json', DEFAULT_CONFIG)
  const config = { ...DEFAULT_CONFIG }
  for (const key of Object.keys(DEFAULT_CONFIG)) if (key in (base || {})) config[key] = base[key]
  return config
}

// ---------------------------------------------------------------- the demo script
let scriptPromise = null
function demoScript() {
  if (!scriptPromise) scriptPromise = optionalFixture('fixtures/demo-script.json', null)
  return scriptPromise.then(clone)
}

// lines as [key, { text, move, kind }], whether the script stores them as an object or a list
function scriptLines(script) {
  const lines = (script && script.lines) || {}
  if (Array.isArray(lines)) return lines.map((l, i) => [String(l.key || l.id || l.line || i), l]).filter(([, l]) => l && l.text)
  return Object.entries(lines).filter(([, l]) => l && typeof l === 'object' && l.text)
}

function guessKind(key) {
  const k = String(key).toLowerCase()
  if (/open|greet|hello|welcome|intro/.test(k)) return 'opening'
  if (/clos|goodbye|bye|outro|end/.test(k)) return 'closing'
  if (/follow/.test(k)) return 'follow_up'
  if (/trans|next|moving/.test(k)) return 'transition'
  if (/repeat/.test(k)) return 'repeat'
  if (/^q\d|question/.test(k)) return 'question'
  return null
}

// What the script offers for each kind of line, in its own order (flow first, then the lines).
function scriptKinds(script) {
  const lines = Object.fromEntries(scriptLines(script))
  const kinds = {}
  const add = (kind, key) => {
    if (!kind || !lines[key]) return
    kinds[kind] = kinds[kind] || []
    if (!kinds[kind].includes(key)) kinds[kind].push(key)
  }
  for (const step of Array.isArray(script && script.flow) ? script.flow : []) {
    if (typeof step === 'string') add((lines[step] && lines[step].kind) || guessKind(step), step)
    else if (step && typeof step === 'object') {
      const key = step.line || step.key || step.line_key || step.lineKey || step.id
      add(step.kind || step.type || (lines[key] && lines[key].kind) || guessKind(key), key)
    }
  }
  for (const [key, line] of Object.entries(lines)) add(line.kind || guessKind(key), key)
  return { lines, kinds }
}

function scriptFits(script, exam) {
  return Boolean(script && Array.isArray(script.questions) && script.questions.length &&
    (script.exam_id === exam.id || script.bank_id === exam.bank_id || (!script.exam_id && !script.bank_id)))
}

// interview.py question order: the bank's own order, or shuffled within each priority when the
// setup asks for random order
function ordered(questions, config) {
  if (!config || config.question_order !== 'random') return questions
  const groups = {}
  for (const q of questions) (groups[PRIORITY_RANK[q.priority || 'normal'] ?? 1] ||= []).push(q)
  return Object.keys(groups).sort().flatMap((rank) => groups[rank].sort(() => Math.random() - 0.5))
}

// The scripted questions as the bank has them now, in the bank's order (so Up and Down in Question
// banks reorder the demo exam as they do in Live): a question hidden or removed in demo is left out,
// and edited wording is used as written (it then has no clip and is spoken silently). The script's
// follow-up stands unless the bank now has its own written one. A random question order is not
// applied here: the scripted demo keeps a stable order so a rehearsed presentation runs the same way
// every time (the captured setup says random).
function scriptedQuestions(script, bank, config) {
  const byScript = new Map(script.questions.map((q, i) => [String(q.question_id || q.id || `q${i + 1}`), q]))
  const out = []
  for (const current of (bank && bank.questions) || []) {
    const id = String(current.id)
    const q = byScript.get(id)
    if (!q || current.hidden || !String(current.text || '').trim()) continue
    const written = String(current.follow_up || '').trim()
    out.push({ ...current, id, text: current.text, follow_up: written || q.follow_up || '' })
  }
  const limit = Number(config && config.questions) || out.length
  return out.slice(0, Math.max(1, limit))
}

// ---------------------------------------------------------------- voice
async function voiceKeyFor(avatar) {
  let m = null
  try {
    m = await manifest()
  } catch {
    return null
  }
  const direct = m.avatar_voice && m.avatar_voice[avatar.id]
  if (direct) return direct
  const voices = m.voices || {}
  const close = (a, b, fallback) => Math.abs(Number(a ?? fallback) - Number(b ?? fallback)) < 0.001
  const match = Object.entries(voices).find(([, v]) => v && v.voice === avatar.voice && close(v.speed, avatar.speed, 1) && close(v.pitch, avatar.pitch, 1))
  if (match) return match[0]
  const sameVoice = Object.entries(voices).find(([, v]) => v && v.voice === avatar.voice)
  return sameVoice ? sameVoice[0] : null
}

// the clips for one line: the whole text when the script has it, else the longest runs of its
// sentences that the script has, with anything left spoken silently
function clipsFor(text, byText) {
  const whole = byText.get(norm(text))
  if (whole) return [{ key: whole, text }]
  const parts = sentences(text)
  const out = []
  let i = 0
  while (i < parts.length) {
    let found = null
    for (let j = parts.length; j > i; j--) {
      const key = byText.get(norm(parts.slice(i, j).join(' ')))
      if (key) {
        found = { key, text: parts.slice(i, j).join(' '), next: j }
        break
      }
    }
    if (found) {
      out.push({ key: found.key, text: found.text })
      i = found.next
    } else {
      const last = out[out.length - 1]
      if (last && !last.key) last.text += ` ${parts[i]}`
      else out.push({ key: null, text: parts[i] })
      i += 1
    }
  }
  return out
}

// ---------------------------------------------------------------- the interview (interview.py)
// pixel_moves.rule_move: the deterministic move for each kind of line
function ruleMove(kind, routerLabel) {
  if (kind === 'opening') return 'wave'
  if (kind === 'closing') return routerLabel == null || routerLabel === 'stop' ? 'wave' : 'celebrate'
  if (kind === 'follow_up') return 'think'
  if (['rephrase', 'redirect', 'repeat'].includes(kind)) return 'tilt'
  if (kind === 'transition') return 'nod'
  return 'idle'
}

// The engine's per-session context, rebuilt from the session record and the script on each call.
// Any line whose wording matches a scripted line plays that line's clip (the transitions are the
// same for every exam); the script's own opening, closing and transitions are used only when the
// session runs the scripted exam.
async function context(session) {
  const script = await demoScript()
  const { lines, kinds } = scriptKinds(script)
  const byText = new Map(Object.entries(lines).map(([key, line]) => [norm(line.text), key]))
  const scripted = Boolean(session.demo && session.demo.scripted)
  return { script, lines, kinds: scripted ? kinds : {}, byText }
}

function say(session, ctx, kind, text, first, spoken) {
  const turn = { t: now(), speaker: 'avatar', kind, question_id: currentId(session), text }
  session.turns.push(turn)
  if (first && session.avatar && session.avatar.render === 'pixel') {
    // the move the script gives this same line, else the rule map (always for the closing, whose move
    // depends on how the session ended); recorded the way the live engine records a rule-map pick
    const key = ctx.byText.get(norm(text))
    const line = key ? ctx.lines[key] : null
    const lineKind = line ? line.kind || guessKind(key) : null
    const scripted = line && line.move && kind !== 'closing' && (!lineKind || lineKind === kind) ? line.move : null
    turn.move = scripted || ruleMove(kind, session._route_label)
    turn.move_source = 'rule'
  }
  spoken.push(text)
}

function currentId(session) {
  const ids = session.question_ids
  return session.cursor < ids.length ? ids[session.cursor] : null
}

function currentQuestion(session) {
  const id = currentId(session)
  return session.questions.find((q) => q.id === id) || null
}

// The bank's own opening and closing, as Live speaks them. Unedited, they are the script's lines and
// play their clips (matched by wording); edited in Question banks, they are said as written, silently,
// like an edited question. The script's line is used only when the bank has none.
function openingText(session, ctx) {
  const key = (ctx.kinds.opening || [])[0]
  return String(session.demo.opening || '').trim() || (key ? ctx.lines[key].text : DEFAULT_OPENING)
}

function closingText(session, ctx) {
  const key = (ctx.kinds.closing || [])[0]
  return String(session.demo.closing || '').trim() || (key ? ctx.lines[key].text : DEFAULT_CLOSING)
}

// the engine's TRANSITIONS rotation (the script carries its own copy); a scripted line with the same
// wording, plain or after the skip prefix, supplies the clip by its text
function transitionText(session, ctx) {
  const scripted = ctx.script && Array.isArray(ctx.script.transitions) ? ctx.script.transitions.filter((t) => typeof t === 'string' && t.trim()) : []
  const list = scripted.length ? scripted : TRANSITIONS
  const text = list[session.transition_index % list.length]
  session.transition_index += 1
  return text
}

function closeSession(session, ctx, reason, spoken) {
  say(session, ctx, 'closing', closingText(session, ctx), true, spoken)
  session.status = 'done'
  session.ended = { at: now(), reason }
  return 'close'
}

function nextQuestion(session, ctx, prefix, spoken) {
  session.cursor += 1
  session.follow_ups_used = session.rephrases_used = session.redirects_used = 0
  const question = currentQuestion(session)
  if (!question) return closeSession(session, ctx, 'All questions asked.', spoken)
  say(session, ctx, 'transition', `${prefix}${transitionText(session, ctx)}`.trim(), true, spoken)
  say(session, ctx, 'question', question.text, false, spoken)
  return 'next_question'
}

function route(reply) {
  const lowered = reply.toLowerCase()
  const count = wordsOf(lowered).length
  if (count === 0) return { label: 'clarify', rule: 'rule:empty' }
  for (const [pattern, label, longest] of QUICK_RULES) {
    if (count <= longest && pattern.test(lowered)) return { label, rule: `rule:${label}` }
  }
  return { label: SCRIPT_LABEL, rule: 'demo-script' }
}

// The scripted flow (demo-script.json "flow"): each scripted question that has a follow-up gets one,
// as Live does with this bank, then a transition and the next question, then the closing. An exam
// without a script gets one follow-up on question 1 only. The phrase rules still work (stop, repeat
// or rephrase, skip), as in Live.
function wantsFollowUp(session, question) {
  if (session.demo && session.demo.scripted) return Boolean(String(question.follow_up || '').trim())
  return session.cursor === 0
}

// interview.py can_follow: the Setup tab's follow-up policy and maximum hold in demo too. Follow-up
// questions set to None, or a maximum of 0, means no follow-up; the script has one per question, so
// a higher maximum still gives one.
function followUpAllowed(session) {
  const settings = session.settings || {}
  if (settings.follow_up_policy === 'none') return false
  const max = Number(settings.max_follow_ups ?? 1)
  const cap = Number.isFinite(max) ? Math.min(1, Math.max(0, max)) : 1
  return session.follow_ups_used < cap
}

function act(session, ctx, question, label, spoken) {
  if (label === 'stop') return closeSession(session, ctx, 'The student asked to stop.', spoken)
  if (label === 'clarify' && session.rephrases_used < 2) {
    session.rephrases_used += 1
    say(session, ctx, 'rephrase', `Sure. ${question.text}`, true, spoken)
    return 'rephrase'
  }
  if (label === SCRIPT_LABEL && wantsFollowUp(session, question) && followUpAllowed(session)) {
    session.follow_ups_used += 1
    say(session, ctx, 'follow_up', question.follow_up || GENERIC_FOLLOW_UP, true, spoken)
    return 'follow_up'
  }
  return nextQuestion(session, ctx, label === 'skip' ? "That's okay. " : '', spoken)
}

// interview.py _public: the student-facing state
function publicState(session, heard = null) {
  const spoken = []
  for (let i = session.turns.length - 1; i >= 0; i--) {
    if (session.turns[i].speaker !== 'avatar') break
    spoken.unshift(session.turns[i].text)
  }
  const run = session.turns.length - spoken.length
  const lead = spoken.length ? session.turns[run] : null
  const move = lead && lead.move ? { name: lead.move, seq: run } : null
  return {
    session_id: session.id, status: session.status, done: session.status !== 'active', utterance: spoken.join(' '), heard, move,
    question_number: Math.min(session.cursor + 1, session.question_ids.length), question_total: session.question_ids.length,
    mode: session.bank.mode, persona: session.settings.persona, mode_note: (session.mode || {}).note || null
  }
}

function loadSession(id) {
  const session = getState().sessions[id]
  if (!session) throw new Error('That demo session is gone. Start a new session.')
  return clone(session)
}

function saveSession(session) {
  session.updated = now()
  delete session._route_label
  mutate((st) => {
    st.sessions[session.id] = session
    const ids = Object.keys(st.sessions).sort()
    for (const old of ids.slice(0, Math.max(0, ids.length - MAX_DEMO_SESSIONS))) delete st.sessions[old]
  })
}

// queue what the avatar just said, clip by clip, in its voice
function speak(session, ctx, spoken) {
  const key = session.demo && session.demo.voice_key
  for (const text of spoken) for (const piece of clipsFor(text, ctx.byText)) voice.say(piece, key)
}

async function start(payload) {
  const data = payload || {}
  if (!data.consent) throw new Error('The student has to agree to text logging before the session starts.')
  const config = await currentConfig()
  const s = await setup()
  const bank = await loadBank(s.exam.bank_id)
  const avatars = await avatarsList()
  const avatar = avatars.find((a) => a.id === s.avatar.id) || s.avatar
  const script = await demoScript()
  let questions = scriptFits(script, s.exam) ? scriptedQuestions(script, bank, config) : []
  const scripted = questions.length > 0
  if (!scripted) questions = ordered((bank.questions || []).filter((q) => !q.hidden), config).slice(0, config.questions)
  if (!questions.length) throw new Error('This exam has no visible questions yet. Add or unhide some in Question banks.')
  const mode = s.mode
  const placeholderNote = mode.ready ? null : `${mode.label} is a placeholder and runs like an oral exam for now.`
  const session = {
    id: sessionStamp(), created: now(), updated: now(), status: 'active',
    student_label: String(data.student_label || 'Student').trim().slice(0, 60) || 'Student',
    consent: { text_logging: true, at: now(), audio_saved: false, video_saved: false },
    course: s.course, exam: s.exam,
    bank: { id: bank.id || s.exam.bank_id, title: s.exam.title, mode: mode.id, sample: Boolean(bank.sample) },
    mode: { ...mode, note: placeholderNote ? `${placeholderNote} ${DEMO_SESSION_NOTE}` : DEMO_SESSION_NOTE },
    avatar: { id: avatar.id, name: avatar.name, render: avatar.render || 'static' },
    settings: {
      questions: questions.length, question_order: config.question_order,
      follow_up_policy: config.follow_up_policy || bank.follow_up_policy || 'when_vague',
      max_follow_ups: config.max_follow_ups != null ? config.max_follow_ups : bank.max_follow_ups ?? 1,
      voice: avatar.voice || 'am_michael', persona: avatar.name, time_limit_seconds: config.time_limit_seconds
    },
    questions, question_ids: questions.map((q) => q.id), cursor: 0,
    follow_ups_used: 0, rephrases_used: 0, redirects_used: 0, transition_index: 0,
    backend_session: null, turns: [], decisions: [], professor_notes: '', router_note: ROUTER_NOTE,
    demo: {
      scripted, voice_key: await voiceKeyFor(avatar),
      opening: String(bank.opening || '').trim(),
      closing: String(bank.closing || '').trim()
    }
  }
  const ctx = await context(session)
  voice.preload(Object.keys(ctx.lines), session.demo.voice_key)
  const spoken = []
  say(session, ctx, 'opening', openingText(session, ctx), true, spoken)
  say(session, ctx, 'question', questions[0].text, false, spoken)
  saveSession(session)
  speak(session, ctx, spoken)
  return publicState(session)
}

async function answerWith(sessionId, text, { scriptedOnly = false } = {}) {
  const session = loadSession(sessionId)
  if (session.status !== 'active') return publicState(session)
  const ctx = await context(session)
  const question = currentQuestion(session)
  const reply = String(text || '').trim()
  session.turns.push({ t: now(), speaker: 'student', kind: 'answer', question_id: question.id, text: reply })
  const { label, rule } = scriptedOnly ? { label: SCRIPT_LABEL, rule: 'demo-script' } : route(reply)
  session._route_label = label === SCRIPT_LABEL ? 'answered' : label
  const spoken = []
  const action = act(session, ctx, question, label, spoken)
  session.decisions.push({ t: now(), question_id: question.id, rule, decision: null, label, action })
  saveSession(session)
  speak(session, ctx, spoken)
  return publicState(session, reply)
}

async function answerText(sessionId, text) {
  await sleep(450) // a beat for the waiting line ("Thanks. One moment.")
  return answerWith(sessionId, text)
}

// the recording stays in the page: it is not sent anywhere and not transcribed in demo mode
async function answerAudio(sessionId, blob) {
  void blob
  await sleep(700)
  const state = await answerWith(sessionId, DEMO_SPOKEN_ANSWER, { scriptedOnly: true })
  return { ...state, transcript: DEMO_SPOKEN_ANSWER, demo_note: DEMO_SPOKEN_NOTE, asr_seconds: 0 }
}

async function repeat(sessionId) {
  const session = loadSession(sessionId)
  const last = [...session.turns].reverse().find((t) => t.speaker === 'avatar' && ['question', 'follow_up', 'rephrase', 'redirect'].includes(t.kind))
  if (session.status === 'active' && last) {
    const ctx = await context(session)
    const spoken = []
    say(session, ctx, 'repeat', last.text, true, spoken)
    saveSession(session)
    speak(session, ctx, spoken)
  }
  return publicState(session)
}

async function end(sessionId) {
  const session = loadSession(sessionId)
  if (session.status === 'active') {
    const ctx = await context(session)
    const spoken = []
    closeSession(session, ctx, 'Ended from the screen.', spoken)
    saveSession(session)
    speak(session, ctx, spoken)
  }
  return publicState(session)
}

// ---------------------------------------------------------------- sessions
function listRow(session) {
  const course = session.course || { id: 'unfiled', title: 'Sessions from before courses existed' }
  const exam = session.exam || { id: session.bank.id, title: session.bank.title }
  return {
    id: session.id, created: session.created, updated: session.updated, status: session.status,
    student_label: session.student_label, bank_title: session.bank.title, mode: session.bank.mode,
    course_id: course.id, course_title: course.title, exam_id: exam.id, exam_title: exam.title,
    avatar_name: (session.avatar || {}).name || session.settings.persona || 'Interviewer',
    answers: session.turns.filter((t) => t.speaker === 'student').length,
    questions: session.question_ids.length, reached: Math.min(session.cursor + 1, session.question_ids.length), demo: true
  }
}

async function sessions() {
  const captured = (await optionalFixture('fixtures/sessions.json', { sessions: [] })).sessions || []
  const demo = Object.values(getState().sessions).map(listRow)
  const ids = new Set(demo.map((r) => r.id))
  const rows = [...demo, ...captured.filter((r) => !ids.has(r.id))]
  rows.sort((a, b) => (a.id < b.id ? 1 : a.id > b.id ? -1 : 0))
  return { sessions: rows }
}

const capturedSessions = new Map() // id -> captured session record, for the synchronous export link

async function session(id) {
  const st = getState()
  if (st.sessions[id]) return clone(st.sessions[id])
  const record = await fixture(`fixtures/session/${encodeURIComponent(id)}.json`)
  capturedSessions.set(id, record)
  if (Object.prototype.hasOwnProperty.call(st.notes, id)) record.professor_notes = st.notes[id]
  return record
}

async function saveNotes(id, notes) {
  const text = String(notes || '').slice(0, 20000)
  mutate((st) => {
    if (st.sessions[id]) {
      st.sessions[id].professor_notes = text
      st.sessions[id].updated = now()
    } else {
      st.notes[id] = text
    }
  })
  return { ok: true, session_id: id }
}

// interview.py export_markdown
function exportMarkdown(session) {
  const persona = session.settings.persona || 'Interviewer'
  const course = (session.course || {}).title || ''
  const lines = [`# ${session.bank.title}`, '', ...(course ? [`- Course: ${course}`] : []),
    `- Session: \`${session.id}\``, `- Student: ${session.student_label}`, `- Started: ${session.created}`,
    `- Status: ${session.status}`, `- Mode: ${String(session.bank.mode).replace(/_/g, ' ')}`, `- Avatar: ${persona}`,
    `- Consent: text logging agreed at ${session.consent.at}; no audio or video saved`, `- Note: ${ROUTER_NOTE}`,
    ...(session.demo ? [`- Demo: ${DEMO_SESSION_NOTE}`] : []), '', '## Transcript', '']
  for (const turn of session.turns) {
    const who = turn.speaker === 'avatar' ? persona : session.student_label
    lines.push(`**${who}** (${String(turn.kind).replace(/_/g, ' ')}): ${turn.text}`, '')
  }
  lines.push('## Routing log (not grades)', '')
  for (const item of session.decisions || []) {
    const d = item.decision
    const detail = item.rule || (d ? `model ${d.label || 'abstained'} at ${Number(d.confidence).toFixed(2)}` : 'default')
    lines.push(`- ${item.question_id}: ${item.label} -> ${item.action} (${detail})`)
  }
  const moved = session.turns.filter((t) => t.move)
  if (moved.length) {
    lines.push('', '## Avatar moves (presentation only, not grades)', '')
    for (const turn of moved) {
      const how = (turn.move_source || 'rule') + (turn.move_confidence != null ? ` at ${Number(turn.move_confidence).toFixed(2)}` : '')
      lines.push(`- ${String(turn.kind).replace(/_/g, ' ')}: ${turn.move} (${how}, ${turn.move_ms || 0} ms)`)
    }
  }
  lines.push('', '## Professor notes', '', session.professor_notes || '_None yet._', '')
  return lines.join('\n')
}

const exportLinks = new Map() // id -> { stamp, url }
function blobLink(id, session) {
  const stamp = `${session.updated}|${session.professor_notes || ''}`
  const known = exportLinks.get(id)
  if (known && known.stamp === stamp) return known.url
  if (known) URL.revokeObjectURL(known.url)
  const url = URL.createObjectURL(new Blob([exportMarkdown(session)], { type: 'text/markdown;charset=utf-8' }))
  exportLinks.set(id, { stamp, url })
  return url
}

// a Blob link for demo sessions (and for captured ones whose notes changed in demo), else the captured file
function exportUrl(id) {
  const st = getState()
  if (st.sessions[id]) return blobLink(id, st.sessions[id])
  if (Object.prototype.hasOwnProperty.call(st.notes, id) && capturedSessions.has(id)) {
    return blobLink(id, { ...capturedSessions.get(id), professor_notes: st.notes[id] })
  }
  if (!manifestNow()) manifest().catch(() => {})
  return demoUrl(exportInfo(id).path)
}

// ---------------------------------------------------------------- setup, banks, courses
async function setup() {
  const config = await currentConfig()
  let course
  let exam
  try {
    ({ course, exam } = await findExam(config.course_id, config.exam_id))
  } catch {
    return fixture('fixtures/setup.json') // the captured setup, if the saved one points nowhere
  }
  const [bank, modes, avatars, script] = await Promise.all([loadBank(exam.bank_id), modesList(), avatarsList(), demoScript()])
  const avatar = avatars.find((a) => a.id === config.avatar_id)
  if (!avatar) return fixture('fixtures/setup.json')
  const visible = (bank.questions || []).filter((q) => !q.hidden)
  const mode = modes.find((m) => m.id === config.mode) || modes[0]
  const examRow = { id: exam.id, title: exam.title, bank_id: exam.bank_id }
  const scripted = scriptFits(script, examRow) ? scriptedQuestions(script, bank, config) : []
  return {
    course: { id: course.id, title: course.title, code: course.code || '' },
    exam: examRow,
    mode,
    questions: scripted.length ? scripted.length : Math.min(config.questions, visible.length),
    sample: Boolean(bank.sample), question_order: config.question_order, time_limit_seconds: config.time_limit_seconds,
    avatar: {
      id: avatar.id, name: avatar.name, render: avatar.render || 'static', backend_avatar_id: avatar.backend_avatar_id ?? null,
      image_url: avatar.image_url, status: avatar.status || 'ready',
      // a synthetic persona's disclosure flags (box contract section 8, 2026-10-13), for the student caption
      ...(avatar.synthetic !== undefined && { synthetic: avatar.synthetic }),
      ...(avatar.disclosure !== undefined && { disclosure: avatar.disclosure })
    }
  }
}

async function saveConfig(data) {
  const config = await currentConfig()
  const input = data || {}
  if ('course_id' in input || 'exam_id' in input) {
    const courseId = String(input.course_id ?? config.course_id)
    const examId = String(input.exam_id ?? config.exam_id)
    await findExam(courseId, examId)
    config.course_id = courseId
    config.exam_id = examId
  }
  const modes = await modesList()
  if (modes.some((m) => m.id === input.mode)) config.mode = input.mode
  if ('questions' in input) {
    const n = parseInt(input.questions, 10)
    if (Number.isNaN(n)) throw new Error('Questions per session must be a number.')
    config.questions = Math.max(1, Math.min(60, n))
  }
  if ([null, 'none', 'when_vague', 'one_per_question'].includes(input.follow_up_policy ?? null)) {
    config.follow_up_policy = 'follow_up_policy' in input ? input.follow_up_policy ?? null : config.follow_up_policy
  }
  if ('max_follow_ups' in input) config.max_follow_ups = input.max_follow_ups == null ? null : Math.max(0, Math.min(2, parseInt(input.max_follow_ups, 10) || 0))
  if ('avatar_id' in input) {
    if (!(await avatarsList()).some((a) => a.id === String(input.avatar_id))) throw new Error('That avatar does not exist.')
    config.avatar_id = String(input.avatar_id)
  }
  if (['in_order', 'random'].includes(input.question_order)) config.question_order = input.question_order
  if ('time_limit_seconds' in input) {
    const value = input.time_limit_seconds
    config.time_limit_seconds = value == null || value === '' || value === 0 ? null : Math.max(15, Math.min(1800, parseInt(value, 10) || 15))
  }
  mutate((st) => {
    st.config = config
  })
  return clone(config)
}

// interview.py save_bank, kept to the same fields and limits
async function saveBank(data) {
  const input = data || {}
  const id = String(input.id || '').trim().toLowerCase()
  if (!BANK_ID.test(id)) throw new Error('Bank id must be lowercase letters, digits and dashes.')
  const questions = []
  ;(input.questions || []).slice(0, 60).forEach((q, index) => {
    const text = String(q.text || '').trim().slice(0, 600)
    if (!text) return
    const row = {
      id: String(q.id || `q${index + 1}`).slice(0, 24), topic: String(q.topic || '').trim().slice(0, 80), text,
      probe_hints: (q.probe_hints || []).map((h) => String(h).trim().slice(0, 200)).filter(Boolean).slice(0, 6),
      hidden: Boolean(q.hidden), priority: q.priority in PRIORITY_RANK ? q.priority : 'normal'
    }
    const follow = cleanText(q.follow_up, 300)
    if (follow) row.follow_up = follow
    const strong = points(q.strong_points)
    if (strong.length) row.strong_points = strong.slice(0, 8)
    if (['materials', 'professor'].includes(q.origin)) row.origin = q.origin
    if (q.source && typeof q.source === 'object') {
      const source = {}
      for (const [key, limit] of [['file', 160], ['where', 200], ['draft_id', 24]]) {
        const value = String(q.source[key] ?? '').slice(0, limit)
        if (value.trim()) source[key] = value
      }
      if (Object.keys(source).length) row.source = source
    }
    if (q.type in DRAFT_OPTIONS.types) row.type = q.type
    if (q.difficulty in DRAFT_OPTIONS.levels) row.difficulty = q.difficulty
    questions.push(row)
  })
  if (!questions.length) throw new Error('A bank needs at least one question.')
  const modes = await modesList()
  const bank = {
    id, title: String(input.title || id).trim().slice(0, 120),
    mode: modes.some((m) => m.id === input.mode) ? input.mode : 'oral_exam',
    sample: Boolean(input.sample), notes: String(input.notes || '').trim().slice(0, 600),
    follow_up_policy: ['none', 'when_vague', 'one_per_question'].includes(input.follow_up_policy) ? input.follow_up_policy : 'when_vague',
    max_follow_ups: Math.max(0, Math.min(2, parseInt(input.max_follow_ups ?? 1, 10) || 0)),
    opening: String(input.opening || "Hi, thanks for joining. Let's begin.").trim().slice(0, 600),
    closing: String(input.closing || "That's all of my questions. Thank you.").trim().slice(0, 600),
    questions, updated: now()
  }
  mutate((st) => {
    st.banks[id] = bank
  })
  return clone(bank)
}

async function banks() {
  const rows = (await optionalFixture('fixtures/banks.json', { banks: [] })).banks || []
  const stored = getState().banks
  for (const row of rows) {
    const b = stored[row.id]
    if (b) Object.assign(row, { title: b.title, mode: b.mode, sample: Boolean(b.sample), questions: b.questions.length })
  }
  for (const [id, b] of Object.entries(stored)) {
    if (!rows.some((r) => r.id === id)) rows.push({ id, title: b.title, mode: b.mode, sample: Boolean(b.sample), questions: b.questions.length })
  }
  return { banks: rows }
}

async function editableCourses() {
  const st = getState()
  return st.courses ? clone(st.courses) : (await fixture('fixtures/courses.json')).courses || []
}

async function saveCourse(data) {
  const input = data || {}
  const list = await editableCourses()
  const id = String(input.id || slugify(input.title)).toLowerCase()
  if (!SLUG.test(id)) throw new Error('Course id must be lowercase letters, digits and dashes.')
  const title = String(input.title || '').trim().slice(0, 120) || id
  let course = list.find((c) => c.id === id)
  if (course) Object.assign(course, { title, code: String(input.code ?? course.code ?? '').trim().slice(0, 24) })
  else list.push((course = { id, title, code: String(input.code || '').trim().slice(0, 24), sample: false, exams: [] }))
  mutate((st) => {
    st.courses = list
  })
  return clone(course)
}

async function saveExam(data) {
  const input = data || {}
  const list = await editableCourses()
  const course = list.find((c) => c.id === String(input.course_id || ''))
  if (!course) throw new Error('That course does not exist.')
  const id = String(input.id || slugify(input.title)).toLowerCase()
  if (!SLUG.test(id)) throw new Error('Exam id must be lowercase letters, digits and dashes.')
  const modes = await modesList()
  const mode = modes.some((m) => m.id === input.mode) ? input.mode : 'oral_exam'
  const title = String(input.title || '').trim().slice(0, 120) || id
  course.exams = course.exams || []
  let exam = course.exams.find((e) => e.id === id)
  let newBank = null
  if (exam) Object.assign(exam, { title, mode })
  else {
    const bankId = `${course.id}--${id}`.slice(0, 64)
    if (!getState().banks[bankId]) {
      newBank = {
        id: bankId, title, mode, sample: false, notes: '', follow_up_policy: 'when_vague', max_follow_ups: 1,
        opening: "Hi, thanks for joining. I'll ask you a few questions. Take your time and answer out loud. Your professor does all of the grading.",
        closing: 'That was the last question. Thank you. Your professor will review this session.',
        questions: [{ id: 'q1', topic: '', text: PLACEHOLDER, probe_hints: [], hidden: false, priority: 'normal' }], updated: now()
      }
    }
    exam = { id, title, mode, bank_id: bankId, questions: 1, visible_questions: 1, materials: 0 }
    course.exams.push(exam)
  }
  mutate((st) => {
    st.courses = list
    if (newBank) st.banks[newBank.id] = newBank
  })
  return { id: exam.id, title: exam.title, mode: exam.mode, bank_id: exam.bank_id }
}

// the Exams tab's "Open to students" switch, kept in the browser like every other Demo edit
async function setExamOpen(courseId, examId, open) {
  const list = await editableCourses()
  const course = list.find((c) => c.id === String(courseId || ''))
  if (!course) throw new Error('not found')
  const exam = (course.exams || []).find((e) => e.id === String(examId || ''))
  if (!exam) throw new Error('That exam does not exist.')
  exam.open_to_students = open === true
  mutate((st) => {
    st.courses = list
  })
  return clone(exam)
}

// ---------------------------------------------------------------- materials and drafts
function normalizeDraftSettings(data, base) {
  const settings = clone({ ...DRAFT_DEFAULTS, ...(base || {}) })
  const input = data && typeof data === 'object' ? data : {}
  const terms = (value) => {
    const parts = typeof value === 'string' ? value.split(/[,;\n]/) : Array.isArray(value) ? value.map(String) : []
    const out = []
    for (const part of parts) {
      const term = part.replace(/\s+/g, ' ').trim().slice(0, 60)
      if (term && !out.some((t) => t.toLowerCase() === term.toLowerCase())) out.push(term)
    }
    return out.slice(0, 20)
  }
  if ('skip_materials' in input) settings.skip_materials = (Array.isArray(input.skip_materials) ? input.skip_materials : []).filter((n) => typeof n === 'string').map((n) => n.slice(0, 120)).slice(0, 200)
  if ('identify' in input) settings.identify = Object.keys(DRAFT_OPTIONS.identify).filter((k) => (input.identify || []).includes(k))
  for (const key of ['focus', 'avoid']) if (key in input) settings[key] = terms(input[key])
  if ('count' in input) {
    const n = parseInt(input.count, 10)
    if (!Number.isNaN(n)) settings.count = Math.max(1, Math.min(DRAFT_OPTIONS.max_count, n))
  }
  if ('types' in input) settings.types = Object.keys(DRAFT_OPTIONS.types).filter((k) => (input.types || []).includes(k))
  if (input.difficulty in DRAFT_OPTIONS.mixes) settings.difficulty = input.difficulty
  for (const flag of ['follow_up', 'strong_points', 'skip_duplicates']) if (flag in input) settings[flag] = Boolean(input[flag])
  return Object.fromEntries(Object.keys(DRAFT_DEFAULTS).map((k) => [k, settings[k]]))
}

async function materials(course, exam) {
  const body = await optionalFixture(`fixtures/materials/${examKey(course, exam)}.json`, { materials: [] })
  return { materials: Array.isArray(body) ? body : body.materials || [] }
}

async function draftSettings(course, exam) {
  const key = examKey(course, exam)
  await findExam(course, exam)
  const captured = await optionalFixture(`fixtures/draft-settings/${key}.json`, null)
  const mats = (await materials(course, exam)).materials
  const files = mats.map((row) => ({ name: row.name, kind: row.kind, markdown: row.markdown || {} }))
  const stored = getState().draftSettings[key]
  const base = (captured && captured.settings) || DRAFT_DEFAULTS
  return {
    settings: normalizeDraftSettings(stored || {}, base),
    options: (captured && captured.options) || clone(DRAFT_OPTIONS),
    files: (captured && captured.files) || files,
    pdf_converter: captured ? Boolean(captured.pdf_converter) : false
  }
}

async function saveDraftSettings(course, exam, settings) {
  const current = (await draftSettings(course, exam)).settings
  const saved = normalizeDraftSettings(settings, current)
  mutate((st) => {
    st.draftSettings[examKey(course, exam)] = saved
  })
  return { settings: clone(saved) }
}

// the drafts waiting for review: the demo store's copy once anything changed, else the captured ones
async function drafts(course, exam) {
  const key = examKey(course, exam)
  const st = getState()
  if (st.drafts[key]) return clone(st.drafts[key])
  const captured = await optionalFixture(`fixtures/drafts/${key}.json`, { drafts: [], last_run: null })
  const decided = st.decisions[key] || {}
  return {
    drafts: (captured.drafts || []).filter((d) => (d.status || 'pending') === 'pending' && !decided[d.id]),
    last_run: captured.last_run || null
  }
}

async function draftQuestions(course, exam, settings) {
  const key = examKey(course, exam)
  await findExam(course, exam)
  const started = Date.now()
  const saved = (await saveDraftSettings(course, exam, settings || {})).settings
  const captured = await optionalFixture(`fixtures/demo-drafts/${key}.json`, null)
  const wait = Number((captured && captured.ms) || 2500)
  const elapsed = Date.now() - started
  if (elapsed < wait) await sleep(Math.min(4000, wait - elapsed)) // about as long as a short local model run feels
  const files = (await materials(course, exam)).materials.filter((m) => (m.markdown || {}).status === 'converted' && !saved.skip_materials.includes(m.name)).map((m) => m.name)
  const base = {
    drafts: [], topics: [], requested: saved.count, written: 0, duplicates: 0, dropped: 0, sections_scanned: 0, files, settings: saved,
    model: { ok: null, host: null, calls: 0, error: '' }
  }
  if (!captured) {
    return { ...base, ok: false, message: 'Demo: no drafts were captured for this exam. Turn Live on to draft with the local model.' }
  }
  const list = Array.isArray(captured) ? captured : captured.drafts || []
  const topics = (Array.isArray(captured) ? [] : captured.topics || (captured.last_run && captured.last_run.topics)) || []
  if (!list.length) {
    // the live answer for an exam with nothing to draft from (no converted materials), as captured
    return { ...base, ...(Array.isArray(captured) ? {} : captured), drafts: [], topics: clone(topics), settings: saved, ok: false,
      message: (!Array.isArray(captured) && captured.message) || 'Nothing to draft from in demo mode. Turn Live on to draft with the local model.' }
  }
  // Every captured draft comes back, as the contract asks, except ones already accepted in this demo
  // (when skipping duplicates), so accepting then drafting again does not offer the same question.
  const accepted = new Set(((getState().acceptedTexts || {})[key] || []).map(norm))
  const run = (getState().draftRuns || 0) + 1
  const fresh = []
  let duplicates = 0
  for (const draft of list) {
    if (saved.skip_duplicates && accepted.has(norm(draft.question))) {
      duplicates += 1
      continue
    }
    const copy = clone(draft)
    delete copy.in_bank_already
    fresh.push({
      ...copy, id: `${String(draft.id || 'd').slice(0, 12)}r${run}`, status: 'pending', created: now(),
      similar_to: draft.similar_to || draft.in_bank_already || null
    })
  }
  const detail = !Array.isArray(captured) && captured.message ? ` ${captured.message}` : ''
  let message = `${DEMO_DRAFT_LABEL}${detail}`
  if (!fresh.length) message = `${DEMO_DRAFT_LABEL} You already accepted every one of them in this demo.`
  else if (duplicates) message += ` ${duplicates} you already accepted ${duplicates === 1 ? 'is' : 'are'} not shown again.`
  const lastRun = { at: now(), written: fresh.length, requested: saved.count, topics, duplicates, skipped: [], message, files }
  mutate((st) => {
    st.draftRuns = run
    st.drafts[key] = { drafts: fresh, last_run: lastRun }
  })
  const model = (!Array.isArray(captured) && captured.model) || base.model
  return {
    ...base, ok: fresh.length > 0, drafts: clone(fresh), topics: clone(topics), written: fresh.length, duplicates, message,
    sections_scanned: (!Array.isArray(captured) && captured.sections_scanned) || 0, model: clone(model), demo: true, demo_label: DEMO_DRAFT_LABEL
  }
}

async function decideDraft(course, exam, id, action, edits) {
  if (!['accept', 'reject'].includes(action)) throw new Error('Choose accept or reject.')
  const key = examKey(course, exam)
  const { exam: examRow } = await findExam(course, exam)
  const current = await drafts(course, exam)
  const draft = current.drafts.find((d) => d.id === id)
  if (!draft) throw new Error('That draft is gone. Draft again to get new ones.')
  const remaining = current.drafts.filter((d) => d.id !== id)
  const record = (status, extra = {}) => {
    Object.assign(draft, { status, decided: now(), ...extra })
    mutate((st) => {
      st.drafts[key] = { drafts: remaining, last_run: current.last_run }
      st.decisions[key] = { ...(st.decisions[key] || {}), [id]: status }
      if (status === 'accepted') {
        st.acceptedTexts = st.acceptedTexts || {}
        st.acceptedTexts[key] = [...(st.acceptedTexts[key] || []), draft.question, extra.accepted_text].filter(Boolean)
      }
    })
  }
  if (action === 'reject') {
    record('rejected')
    return { draft: clone(draft) }
  }
  const change = edits && typeof edits === 'object' ? edits : {}
  const text = cleanText(change.question ?? draft.question, 600)
  if (wordsOf(text).length < 3) throw new Error('Write the question before accepting it.')
  const follow = cleanText(change.follow_up ?? draft.follow_up ?? '', 300)
  const strong = points(change.strong_points ?? draft.strong_points ?? [])
  const topic = cleanText(change.topic ?? draft.topic ?? '', 80)
  const edited = text !== draft.question || follow !== (draft.follow_up || '') || JSON.stringify(strong) !== JSON.stringify(draft.strong_points || []) || topic !== (draft.topic || '')
  const bank = await loadBank(examRow.bank_id)
  const kept = (bank.questions || []).filter((q) => !isPlaceholder(q))
  if (kept.length >= 60) throw new Error('This bank already has 60 questions, the most it can hold. Remove one first.')
  const source = draft.source || {}
  const question = {
    id: `m${hex(6)}`, topic, text, probe_hints: [], hidden: false, priority: 'normal', follow_up: follow, strong_points: strong,
    origin: 'materials', source: { file: source.file || '', where: source.where || '', draft_id: String(draft.id).slice(0, 24) },
    type: draft.type, difficulty: draft.difficulty
  }
  const saved = await saveBank({ ...bank, questions: [...kept, question] })
  record('accepted', { edited, question_id: question.id, accepted_text: text })
  return { draft: clone(draft), question: clone(question), bank: saved, removed_placeholder: kept.length < (bank.questions || []).length }
}

// ---------------------------------------------------------------- avatars and voice
const PIXEL_FILES = { json: 'pixel.json', sheet: 'sheet.png', preview: 'preview.png' }
const SPRITE_FILES = { json: 'sprite.json', sheet: 'sheet.png', preview: 'preview.png' }
const staticFile = (id, folder, files, file, version) =>
  `${demoUrl(`avatars/${encodeURIComponent(id)}/${folder}/${files[file] || files.json}`)}${version ? `?v=${encodeURIComponent(version)}` : ''}`

async function voicePreview(text, voiceName) {
  let m = null
  try {
    m = await manifest()
  } catch {
    m = null
  }
  const previews = (m && m.previews) || {}
  const byAvatar = Object.values((m && m.previews_by_avatar) || {}).filter((p) => p && p.url)
  const fix = (url) => (url.startsWith('/') || /^https?:/.test(url) ? url : demoUrl(url))
  const voiceOf = (p) => {
    const v = m && m.voices && p.voice_key ? m.voices[p.voice_key] : null
    return v && v.voice ? v.voice : null
  }
  // the exact clip for this line in the voice asked for. Two avatars can share a name and so the
  // same line (the lip-sync and the pixel Patrick Long), so the wording alone does not pick the clip.
  const exact = byAvatar.find((p) => norm(p.text) === norm(text) && (!voiceName || voiceOf(p) === voiceName))
  if (exact) return fix(exact.url)
  const avatars = await avatarsList().catch(() => [])
  // the avatar the Setup tab is previewing is named in its line ("Hi, I'm <name>.")
  const named = avatars.filter((a) => a.voice === voiceName && String(text || '').includes(a.name)).sort((a, b) => b.name.length - a.name.length)[0]
  const own = named && m && m.previews_by_avatar && m.previews_by_avatar[named.id]
  if (own && own.url) return fix(own.url)
  // wording only, for a clip whose voice the manifest does not record
  const loose = byAvatar.find((p) => norm(p.text) === norm(text) && !voiceOf(p))
  if (loose) return fix(loose.url)
  let key = named ? await voiceKeyFor(named) : null
  if (!key && m && m.voices) {
    const match = Object.entries(m.voices).find(([, v]) => v && v.voice === voiceName)
    key = match ? match[0] : null
  }
  const url = key && previews[key]
  if (!url) throw new DemoModeError('This voice has no recorded preview in demo mode. Turn Live on to hear it.')
  return fix(url)
}

const needsLive = (what) => async () => {
  throw new DemoModeError(what)
}

// ---------------------------------------------------------------- the api object
export const demoApi = {
  health: async () => ({ ...(await optionalFixture('fixtures/health.json', { ok: true })), demo: true }),
  voices: () => optionalFixture('fixtures/voices.json', { voices: [], current: null }),
  voicePreview,
  banks,
  bank: (id) => loadBank(id),
  saveBank,
  config: currentConfig,
  saveConfig,
  setup,
  consentDocument: async () => ({version: 'demo-only-2026-10-20', title: 'Scripted demonstration', text: 'This demonstration uses invented sample material. Typed answers stay in this browser. Speech is not transcribed, and no answer audio or student video is saved. The professor makes grading decisions.'}),
  checkStudent: async () => ({ok: true, checked: 'demo', resume: null}),
  backgrounds: async () => ({backgrounds: []}),
  roster: async () => ({students: []}),
  attempts: async () => ({used: 0, allowed: 1}),
  uploadRoster: needsLive('Class-list imports need Live mode.'),
  // Index cards run against the real exam engine: the demo store has no table of cards
  flipCard: needsLive('Index cards run in Live mode. Turn Live on to try the card table.'),
  uploadQuestionList: needsLive('Uploading a question list needs Live mode.'),
  fillBoard: needsLive('Drafting questions for the card table needs Live mode.'),
  acceptAllDrafts: needsLive('Accepting drafted questions needs Live mode.'),
  deleteRoster: needsLive('Class-list changes need Live mode.'),
  allowRetake: needsLive('Retakes need Live mode.'),
  uploadBackground: needsLive('Background uploads need Live mode.'),
  deleteBackground: needsLive('Background changes need Live mode.'),
  deleteAvatar: needsLive('Avatar changes need Live mode.'),
  deleteSession: needsLive('Deleting saved sessions needs Live mode.'),
  suggestAttainment: needsLive('Attainment suggestions need Live mode.'),
  reviewAttainment: needsLive('Saving an attainment review needs Live mode.'),
  modes: async () => ({ modes: await modesList() }),
  courses: async () => ({ courses: await coursesList() }),
  saveCourse,
  saveExam,
  setExamOpen,
  materials,
  uploadMaterial: needsLive('Uploading course materials needs Live mode. Turn Live on to upload and convert files.'),
  materialMarkdown: (course, exam, name) =>
    materials(course, exam).then((m) => markdownFixture(course, exam, name, Math.max(8, m.materials.length + 2))),
  reconvertMaterial: needsLive('Converting a file again needs Live mode. Turn Live on to convert it.'),
  draftSettings,
  saveDraftSettings,
  drafts,
  draftQuestions,
  decideDraft,
  avatars: async () => ({ avatars: await avatarsList() }),
  createAvatar: needsLive('Building an avatar needs Live mode. Turn Live on to build it.'),
  uploadAvatarPart: needsLive('Building an avatar needs Live mode. Turn Live on to build it.'),
  buildAvatar: needsLive('Rebuilding an avatar needs Live mode. Turn Live on to rebuild it.'),
  avatarFeedback: needsLive('Rebuilding from feedback needs Live mode, because the local model reads it. Turn Live on to use it.'),
  pixelUrl: (id, file, version) => staticFile(id, 'pixel', PIXEL_FILES, file, version),
  spriteUrl: (id, file, version) => staticFile(id, 'sprite', SPRITE_FILES, file, version),
  start,
  demoStart: start, // the in-browser Demo mode already sends nothing to a server
  answerText,
  answerAudio,
  repeat,
  end,
  endByProfessor: end,
  sessions,
  session,
  saveNotes,
  exportUrl,
  reportUrl: () => null // the exam report is built by the gateway from saved recordings: Live mode only
}
