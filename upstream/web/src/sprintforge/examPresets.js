// examPresets.js: the settings an exam was written for. No imports, so node can test it (examPresets.test.js)
// without Vue or a browser. Used by SetupTab.vue.
//
// The station has ONE saved setup (POST /gw/interview/config, controller/interview.py): settings are not stored
// per exam. An exam in the course list may carry a "preset" (config/courses.json; today only the exams of the
// "Demo exams (easy questions)" course have one). "Use these settings" on the Setup tab copies that preset into
// the Setup form. Nothing is saved until the professor presses Save setup, and the gateway checks every value
// then, exactly as if it had been chosen by hand. A professor cannot write a preset from the app.

// every setting of the saved setup except which course and exam it is (interview.py DEFAULT_CONFIG);
// controller/tests/test_exam_presets.py keeps this list and that one in step
export const PRESET_KEYS = [
  'mode', 'questions', 'follow_up_policy', 'max_follow_ups', 'question_order', 'time_limit_seconds',
  'redos_allowed', 'show_transcript_to_student', 'answer_style', 'identity_check', 'session_minutes',
  'attempts_allowed', 'avatar_id', 'background_id', 'background_soft', 'idle_close_minutes', 'closes_at',
]

// The exam's preset with only the known settings, or null when the exam has none.
export function examPreset(exam) {
  const raw = exam && exam.preset
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const preset = {}
  for (const key of PRESET_KEYS) if (Object.prototype.hasOwnProperty.call(raw, key)) preset[key] = raw[key]
  return Object.keys(preset).length ? preset : null
}

// The Setup form with the exam's preset filled in. config is not changed; the answer is
// { config, changed, skipped }: the new form values, how many settings now differ from before, and the settings
// that were left as they were because this machine cannot offer what the preset names (in words, for the page).
// lists: { avatars, backgrounds, modes } as the Setup tab loaded them.
export function applyPreset(config, exam, lists) {
  const preset = examPreset(exam)
  const next = { ...config }
  const skipped = []
  if (!preset) return { config: next, changed: 0, skipped }
  const { avatars = [], backgrounds = [], modes = [] } = lists || {}
  for (const [key, value] of Object.entries(preset)) {
    if (key === 'avatar_id') {
      // the same avatars the examiner picker shows: every preset avatar this machine offers, and ready custom ones
      const avatar = avatars.find((a) => a.id === value && (a.status === 'ready' || a.kind === 'preset'))
      if (!avatar) { skipped.push(`the examiner (${value} is not offered on this machine)`); continue }
    } else if (key === 'background_id') {
      if (value !== 'none' && !backgrounds.some((b) => b.id === value)) { skipped.push(`the background (${value} is not on this machine)`); continue }
    } else if (key === 'mode') {
      const mode = modes.find((m) => m.id === value)
      if (!mode || !mode.ready) { skipped.push(`the mode (${value} cannot be chosen here)`); continue }
    } else if (key === 'questions') {
      // never more than the exam can ask (for Index cards: than the table holds)
      const visible = Number(exam.visible_questions) || 0
      const most = (preset.mode || next.mode) === 'index_cards' ? Math.min(25, visible) : visible
      next.questions = most > 0 ? Math.max(1, Math.min(Number(value) || 1, most)) : value
      continue
    }
    next[key] = value
  }
  const changed = PRESET_KEYS.filter((key) => next[key] !== config[key]).length
  return { config: next, changed, skipped }
}

// What the page says after "Use these settings": what happened, and that nothing is saved yet.
export function presetMessage(result) {
  const left = result.skipped.length ? ` Left as it was: ${result.skipped.join('; ')}.` : ''
  if (!result.changed) return `The form already has this exam's settings. Press Save setup if they are not saved yet.${left}`
  return `Filled in this exam's settings (${result.changed} changed). Press Save setup to give this exam to students.${left}`
}

// One line that says what the preset sets, in the words the Setup form uses. modes: api.modes rows.
export function presetSummary(exam, modes) {
  const preset = examPreset(exam)
  if (!preset) return ''
  const parts = []
  const has = (key) => Object.prototype.hasOwnProperty.call(preset, key)
  if (has('mode')) parts.push(((modes || []).find((m) => m.id === preset.mode) || { label: String(preset.mode).replace(/_/g, ' ') }).label)
  if (has('questions')) parts.push(preset.mode === 'index_cards' ? `${preset.questions} cards to answer` : `${preset.questions} question${preset.questions === 1 ? '' : 's'}`)
  if (has('answer_style')) parts.push(preset.answer_style === 'hands_free' ? 'hands-free' : 'hold to talk')
  if (has('follow_up_policy')) {
    parts.push({ none: 'no follow-ups', when_vague: 'follow-ups only when an answer is vague', one_per_question: 'one follow-up per question' }[preset.follow_up_policy]
      || 'follow-ups from the question bank')
  }
  if (has('question_order')) parts.push(preset.question_order === 'random' ? 'random order' : 'questions in order')
  if (has('time_limit_seconds')) parts.push(preset.time_limit_seconds ? `${preset.time_limit_seconds} seconds per answer` : 'no time limit per answer')
  if (has('session_minutes')) parts.push(preset.session_minutes ? `${preset.session_minutes} minute session` : 'no session time limit')
  if (has('redos_allowed')) parts.push(preset.redos_allowed ? `${preset.redos_allowed} redo${preset.redos_allowed === 1 ? '' : 's'} per question` : 'no redos')
  if (has('show_transcript_to_student')) parts.push(preset.show_transcript_to_student ? 'transcript shown to the student' : 'transcript hidden from the student')
  if (has('idle_close_minutes')) parts.push(preset.idle_close_minutes ? `closes an unfinished attempt after ${preset.idle_close_minutes} minutes without activity` : 'unfinished attempts stay open')
  if (has('closes_at') && preset.closes_at) parts.push(`closes on ${new Date(preset.closes_at).toLocaleString()}`)
  if (has('identity_check')) {
    parts.push(preset.identity_check === 'class_list'
      ? `class list check-in${has('attempts_allowed') ? `, ${preset.attempts_allowed} attempt${preset.attempts_allowed === 1 ? '' : 's'} per student` : ''}`
      : 'no student check-in')
  }
  return parts.join(', ')
}

// Choosing an exam in the Exam list. An exam that carries settings gets them filled in at once (the same as Use
// these settings), so an exam named "hands-free" is hands-free without a second click; any other exam only sets
// the mode it was written for. Nothing is saved. The answer is applyPreset's, plus filled: whether settings were
// filled in.
export function pickExam(config, exam, lists) {
  if (!examPreset(exam)) {
    return { config: { ...config, mode: exam && exam.mode ? exam.mode : config.mode }, changed: 0, skipped: [], filled: false }
  }
  return { ...applyPreset(config, exam, lists), filled: true }
}
