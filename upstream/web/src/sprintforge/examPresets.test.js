import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { PRESET_KEYS, applyPreset, examPreset, pickExam, presetMessage, presetSummary } from './examPresets.js'

const source = (name) => readFile(new URL(`./${name}`, import.meta.url), 'utf8')

// the Setup form as SetupTab.vue starts it, with a station that runs some other exam
const FORM = { course_id: 'demo-exams', exam_id: 'interview', mode: 'oral_exam', questions: 5, follow_up_policy: 'when_vague', max_follow_ups: 1, avatar_id: 'shadow', question_order: 'in_order', time_limit_seconds: 120, background_id: 'none', background_soft: false, identity_check: 'class_list', session_minutes: 30, attempts_allowed: 1, redos_allowed: 1, show_transcript_to_student: true, answer_style: 'hold', idle_close_minutes: 60, closes_at: null }
const PRESET = { mode: 'interview', questions: 4, follow_up_policy: null, max_follow_ups: null, question_order: 'in_order', time_limit_seconds: null, redos_allowed: 1, show_transcript_to_student: false, answer_style: 'hands_free', identity_check: 'off', session_minutes: 20, attempts_allowed: 1, avatar_id: 'prof_duke', background_id: 'faculty-office', background_soft: true }
const EXAM = { id: 'interview', title: 'Interview: 4 easy questions', mode: 'interview', visible_questions: 5, preset: PRESET }
const LISTS = {
  avatars: [{ id: 'shadow', kind: 'preset', status: 'ready' }, { id: 'prof_duke', kind: 'preset', status: 'ready' }, { id: 'half-built', kind: 'custom', status: 'building' }],
  backgrounds: [{ id: 'faculty-office' }, { id: 'exam-room' }],
  modes: [{ id: 'oral_exam', label: 'Oral exam', ready: true }, { id: 'interview', label: 'Interview', ready: true }, { id: 'index_cards', label: 'Index cards', ready: true }, { id: 'quiz', label: 'Quiz', ready: false }],
}

test('PRESET_KEYS: every setting of the saved setup except which course and exam it is', () => {
  assert.deepEqual([...PRESET_KEYS].sort(), Object.keys(FORM).filter((k) => k !== 'course_id' && k !== 'exam_id').sort())
  assert.equal(new Set(PRESET_KEYS).size, PRESET_KEYS.length)
})

test('examPreset: only the known settings, and null for an exam without any', () => {
  assert.equal(examPreset({ id: 'plain', title: 'Invented midterm' }), null)
  assert.equal(examPreset(null), null)
  assert.equal(examPreset({ preset: 'hands_free' }), null)
  assert.equal(examPreset({ preset: [] }), null)
  assert.equal(examPreset({ preset: {} }), null)
  // a preset never moves the station to another course or exam, and never carries a field the form does not have
  assert.deepEqual(examPreset({ preset: { answer_style: 'hands_free', course_id: 'other', exam_id: 'other', owner: 7, anything: 1 } }), { answer_style: 'hands_free' })
  assert.deepEqual(examPreset(EXAM), PRESET)
})

test('applyPreset: fills every setting, keeps the chosen course and exam, and does not touch the form it was given', () => {
  const before = JSON.stringify(FORM)
  const result = applyPreset(FORM, EXAM, LISTS)
  assert.equal(JSON.stringify(FORM), before)
  assert.deepEqual(result.config, { ...FORM, ...PRESET })
  assert.equal(result.config.course_id, 'demo-exams')
  assert.equal(result.config.exam_id, 'interview')
  assert.deepEqual(result.skipped, [])
  // mode, questions, follow-up policy, most follow-ups, time limit, transcript, answer style, check-in, session
  // minutes, examiner, background, soft focus: 12 of the 15 differ from the form above
  assert.equal(result.changed, 12)
  // the form keeps its keys in the same order, so "is the form different from what was saved" still compares well
  assert.deepEqual(Object.keys(result.config), Object.keys(FORM))
})

test('applyPreset: a second click changes nothing', () => {
  const once = applyPreset(FORM, EXAM, LISTS)
  const twice = applyPreset(once.config, EXAM, LISTS)
  assert.deepEqual(twice.config, once.config)
  assert.equal(twice.changed, 0)
})

test('applyPreset: an examiner, background or mode this machine cannot offer is left as it was, and said', () => {
  const laptop = { avatars: [{ id: 'shadow', kind: 'preset', status: 'ready' }], backgrounds: [], modes: [{ id: 'oral_exam', label: 'Oral exam', ready: true }] }
  const result = applyPreset(FORM, EXAM, laptop)
  assert.equal(result.config.avatar_id, 'shadow')
  assert.equal(result.config.background_id, 'none')
  assert.equal(result.config.mode, 'oral_exam')
  assert.equal(result.config.answer_style, 'hands_free') // the rest still applies
  assert.deepEqual(result.skipped, ['the mode (interview cannot be chosen here)', 'the examiner (prof_duke is not offered on this machine)', 'the background (faculty-office is not on this machine)'])
  // a custom avatar that is still being built cannot be picked in the form either
  const building = applyPreset(FORM, { ...EXAM, preset: { avatar_id: 'half-built' } }, LISTS)
  assert.equal(building.config.avatar_id, 'shadow')
  assert.equal(building.skipped.length, 1)
  // a mode that is only a placeholder is not chosen by a preset
  assert.equal(applyPreset(FORM, { ...EXAM, preset: { mode: 'quiz' } }, LISTS).config.mode, 'oral_exam')
  // the plain stage is always there
  assert.equal(applyPreset({ ...FORM, background_id: 'exam-room' }, { ...EXAM, preset: { background_id: 'none' } }, laptop).config.background_id, 'none')
})

test('applyPreset: never asks for more questions than the exam has, or more cards than the table holds', () => {
  assert.equal(applyPreset(FORM, { ...EXAM, visible_questions: 3 }, LISTS).config.questions, 3)
  assert.equal(applyPreset(FORM, { ...EXAM, visible_questions: 5 }, LISTS).config.questions, 4)
  const cards = { id: 'cards', mode: 'index_cards', visible_questions: 40, preset: { mode: 'index_cards', questions: 30 } }
  assert.equal(applyPreset(FORM, cards, LISTS).config.questions, 25)
  assert.equal(applyPreset(FORM, { ...cards, preset: { mode: 'index_cards', questions: 3 } }, LISTS).config.questions, 3)
  // an exam with nothing to ask yet keeps the preset's number; Save setup and the student page say what is wrong
  assert.equal(applyPreset(FORM, { ...EXAM, visible_questions: 0 }, LISTS).config.questions, 4)
})

test('applyPreset: an exam without a preset leaves the form as it is', () => {
  const result = applyPreset(FORM, { id: 'plain', visible_questions: 5 }, LISTS)
  assert.deepEqual(result, { config: FORM, changed: 0, skipped: [] })
  assert.notEqual(result.config, FORM) // a copy, never the same object
})

test('presetMessage: says what happened and that nothing is saved yet', () => {
  assert.equal(presetMessage({ changed: 12, skipped: [] }), "Filled in this exam's settings (12 changed). Press Save setup to give this exam to students.")
  assert.equal(presetMessage({ changed: 0, skipped: [] }), "The form already has this exam's settings. Press Save setup if they are not saved yet.")
  assert.equal(presetMessage({ changed: 3, skipped: ['the examiner (prof_duke is not offered on this machine)'] }),
    "Filled in this exam's settings (3 changed). Press Save setup to give this exam to students. Left as it was: the examiner (prof_duke is not offered on this machine).")
})

test('presetSummary: the notable settings in the words of the Setup form', () => {
  assert.equal(presetSummary(EXAM, LISTS.modes),
    'Interview, 4 questions, hands-free, follow-ups from the question bank, questions in order, no time limit per answer, 20 minute session, 1 redo per question, transcript hidden from the student, no student check-in')
  const timed = { preset: { mode: 'index_cards', questions: 3, answer_style: 'hold', follow_up_policy: 'one_per_question', question_order: 'random', time_limit_seconds: 30, session_minutes: null, redos_allowed: 0, show_transcript_to_student: true, identity_check: 'class_list', attempts_allowed: 2 } }
  assert.equal(presetSummary(timed, LISTS.modes),
    'Index cards, 3 cards to answer, hold to talk, one follow-up per question, random order, 30 seconds per answer, no session time limit, no redos, transcript shown to the student, class list check-in, 2 attempts per student')
  assert.equal(presetSummary({ preset: { follow_up_policy: 'none', questions: 1 } }, []), '1 question, no follow-ups')
  assert.equal(presetSummary({ preset: { follow_up_policy: 'when_vague' } }, []), 'follow-ups only when an answer is vague')
  assert.equal(presetSummary({ id: 'plain' }, LISTS.modes), '')
})

test('SetupTab.vue offers "Use these settings" for an exam with a preset, and it only fills the form', async () => {
  const page = await source('SetupTab.vue')
  assert.match(page, /import \{ applyPreset, pickExam, presetMessage, presetSummary \} from '\.\/examPresets\.js'/)
  assert.match(page, /<div v-if="presetLine" class="preset-note">/)
  assert.match(page, /<button class="sf-btn small primary" @click="usePreset">Use these settings<\/button>/)
  const action = page.slice(page.indexOf('function usePreset()'), page.indexOf('// another exam: its own note'))
  assert.ok(action.length > 100 && action.length < 600)
  assert.match(action, /config\.value = result\.config/)
  assert.doesNotMatch(action, /saveConfig|save\(\)/) // students get the settings only after Save setup
  assert.match(action, /presetNote\.value = presetMessage\(result\)/)
  // the note is cleared only when another course or exam is chosen: the watcher compares one string. Watching an
  // array fired on the button's own change to the form and wiped the note at once (seen in the browser).
  assert.match(page, /watch\(\(\) => `\$\{config\.value\.course_id\}\/\$\{config\.value\.exam_id\}`, \(\) => \{ presetNote\.value = '' \}\)/)
  assert.doesNotMatch(page, /watch\(\(\) => \[config\.value\.course_id, config\.value\.exam_id\]/)
  // the form's own defaults name exactly the settings a preset can carry, plus the course and the exam
  const defaults = page.match(/const config = ref\(\{([^}]*)\}\)/)[1]
  const keys = [...defaults.matchAll(/(\w+):/g)].map((m) => m[1])
  assert.deepEqual(keys.filter((k) => k !== 'course_id' && k !== 'exam_id').sort(), [...PRESET_KEYS].sort())
})

// The owner's report (2026-11-11): he chose "Interview: hands-free, ..." in Setup, saved, and the student page
// still had the hold button. Choosing the exam set only its mode; hands-free arrived only through the separate
// "Use these settings" button. Choosing an exam that carries settings now fills them in.
test('pickExam: choosing an exam that carries settings fills them in, hands-free included', () => {
  const result = pickExam(FORM, EXAM, LISTS)
  assert.equal(result.filled, true)
  assert.equal(result.config.answer_style, 'hands_free')
  assert.equal(result.config.mode, 'interview')
  assert.equal(result.config.session_minutes, 20)
  assert.deepEqual([result.config.course_id, result.config.exam_id], ['demo-exams', 'interview'])
  assert.equal(FORM.answer_style, 'hold') // the form it was given is not touched
  assert.match(presetMessage(result), /Press Save setup/)
})

test('pickExam: an exam without settings of its own only sets its mode, as before', () => {
  const plain = pickExam(FORM, { id: 'plain', mode: 'interview', visible_questions: 2 }, LISTS)
  assert.equal(plain.filled, false)
  assert.deepEqual(plain.config, { ...FORM, mode: 'interview' })
  assert.deepEqual(pickExam(FORM, null, LISTS).config, FORM)
})

test('SetupTab.vue fills in the settings an exam carries when the exam or the course is chosen, and saves nothing', async () => {
  const page = await source('SetupTab.vue')
  assert.match(page, /<select v-model="config\.exam_id" class="sf-select" @change="chooseExam">/)
  assert.match(page, /<select v-model="config\.course_id" class="sf-select" @change="chooseCourse">/)
  const action = page.slice(page.indexOf('async function chooseExam()'), page.indexOf('function chooseCourse()'))
  assert.ok(action.length > 100 && action.length < 700)
  assert.match(action, /pickExam\(config\.value, selectedExam\.value/)
  assert.doesNotMatch(action, /saveConfig|save\(\)/)
})

test('auto-close settings travel with a preset and are said in words', () => {
  assert.deepEqual(examPreset({ preset: { idle_close_minutes: 15, closes_at: '2026-12-01T17:00:00+00:00' } }),
    { idle_close_minutes: 15, closes_at: '2026-12-01T17:00:00+00:00' })
  assert.match(presetSummary({ preset: { idle_close_minutes: 15 } }, []), /closes an unfinished attempt after 15 minutes without activity/)
  assert.equal(presetSummary({ preset: { idle_close_minutes: 0 } }, []), 'unfinished attempts stay open')
  assert.match(presetSummary({ preset: { closes_at: '2026-12-01T17:00:00+00:00' } }, []), /^closes on /)
})
