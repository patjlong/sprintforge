// uploads.test.js: the size check, the sender and the result sentence shared by every file upload (uploads.js),
// and where the professor pages use them.
//   node --test upstream/web/src/sprintforge/uploads.test.js
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { EMPTY_FILE, UPLOAD_LIMITS, questionListMessage, sendFile, sizeProblem } from './uploads.js'
import { UNREACHABLE } from './apiErrors.js'

const source = (name) => readFile(new URL(`./${name}`, import.meta.url), 'utf8')
const file = (size, type = 'text/csv') => ({ size, type, name: 'invented.csv' })

test('a file over its limit, or an empty one, is refused before anything is sent', async () => {
  assert.equal(sizeProblem('roster', file(5000000)), '') // exactly the limit is fine
  assert.equal(sizeProblem('roster', file(5000001)), 'That file is too large (5 MB limit).')
  assert.equal(sizeProblem('questionList', file(20000001)), 'That file is too large (20 MB limit).')
  assert.equal(sizeProblem('material', file(60000001)), 'That file is too large (60 MB limit).')
  assert.equal(sizeProblem('background', file(20000001)), 'That image is too large (20 MB limit).')
  assert.equal(sizeProblem('avatarPhoto', file(15000001)), 'That photo is too large (15 MB limit).')
  assert.equal(sizeProblem('avatarVoice', file(25000001)), 'That recording is too large (25 MB limit).')
  assert.equal(sizeProblem('avatarVoice', file(15000001)), '')
  assert.equal(sizeProblem('roster', file(0)), EMPTY_FILE)
  assert.equal(sizeProblem('roster', file(1)), '')
  let sent = 0
  const never = async () => { sent += 1; return { ok: true } }
  await assert.rejects(sendFile('/gw/catalog/roster/upload?course=x', file(5000001), 'text/csv', 'roster', never), { message: 'That file is too large (5 MB limit).' })
  await assert.rejects(sendFile('/gw/catalog/roster/upload?course=x', file(0), 'text/csv', 'roster', never), { message: 'That file is empty.' })
  assert.equal(sent, 0)
})

test('sendFile posts the file as the body with the X-SprintForge header', async () => {
  const calls = []
  const answer = { ok: true, status: 200 }
  const body = file(120, '')
  const got = await sendFile('/gw/catalog/materials/upload?course=a&exam=b', body, body.type, 'material', async (url, init) => { calls.push({ url, init }); return answer })
  assert.equal(got, answer)
  assert.equal(calls[0].url, '/gw/catalog/materials/upload?course=a&exam=b')
  assert.equal(calls[0].init.method, 'POST')
  assert.equal(calls[0].init.headers['X-SprintForge'], '1')
  assert.equal(calls[0].init.headers['Content-Type'], 'application/octet-stream') // a file with no type of its own
  assert.equal(calls[0].init.body, body)
})

test('an upload that gets no answer shows the plain sentence, never the browser\'s own error', async () => {
  const down = async () => { throw new TypeError('Failed to fetch') }
  await assert.rejects(sendFile('/gw/catalog/roster/upload?course=x', file(10), 'text/csv', 'roster', down), (error) => {
    assert.equal(error.message, UNREACHABLE)
    assert.doesNotMatch(error.message, /fetch|NetworkError|TypeError/)
    return true
  })
})

test('every file upload in api.js goes through sendFile with its own limit', async () => {
  const api = await source('api.js')
  for (const [method, kind] of [['uploadMaterial', "'material'"], ['uploadBackground', "'background'"], ['uploadRoster', "'roster'"], ['uploadQuestionList', "'questionList'"],
    ['uploadAvatarPart', "part === 'voice' ? 'avatarVoice' : 'avatarPhoto'"]]) {
    const at = api.indexOf(`${method}: (`)
    assert.ok(at > 0, method)
    const body = api.slice(at, api.indexOf('.then(readJson)', at))
    assert.match(body, /sendFile\(/, method)
    assert.ok(body.includes(kind), `${method} names ${kind}`)
    assert.doesNotMatch(body, /\bfetch\(/, method)
  }
  assert.deepEqual(Object.keys(UPLOAD_LIMITS), ['roster', 'questionList', 'material', 'background', 'avatarPhoto', 'avatarVoice'])
})

test('the question list result names what was added, what was skipped and the lines that were not read', () => {
  assert.equal(questionListMessage({ added: 25, found: 25, duplicates: 0, over_limit: 0, skipped: [], skipped_total: 0 }, 'cards.docx'),
    'Added 25 of 25 questions from cards.docx.')
  assert.equal(questionListMessage({ added: 1, found: 1 }, 'one.txt'), 'Added 1 of 1 question from one.txt.')
  assert.equal(questionListMessage({ added: 8, found: 12, duplicates: 3, over_limit: 1, skipped: [] }, 'guide.pdf'),
    'Added 8 of 12 questions from guide.pdf (skipped: 3 already in the exam, 1 over the 60-question limit).')
  assert.equal(questionListMessage({ added: 1, found: 1, skipped: ['Why?'], skipped_total: 1 }, 'short.txt'),
    'Added 1 of 1 question from short.txt. 1 line was not read as a question: "Why?". A question needs at least three words, on a numbered or bulleted line or ending with a question mark.')
  const many = questionListMessage({ added: 2, found: 2, skipped: ['Why?', 'How so?', 'Syllabus', 'Week one', 'Week two'], skipped_total: 31 }, 'notes.md')
  assert.match(many, /^Added 2 of 2 questions from notes\.md\. 31 lines were not read as questions: "Why\?", "How so\?", "Syllabus", and 28 more\./)
  const long = questionListMessage({ added: 1, found: 1, skipped: ['x'.repeat(90)], skipped_total: 1 }, 'a.txt')
  assert.ok(long.includes(`"${'x'.repeat(57)}..."`))
  // an older gateway that sends no skipped_total: the list it did send is counted
  assert.match(questionListMessage({ added: 1, found: 1, skipped: ['Why?', 'How so?'] }, 'a.txt'), /2 lines were not read as questions/)
})

test('Setup shows that sentence after a question list upload', async () => {
  const setup = await source('SetupTab.vue')
  assert.match(setup, /cardsMessage\.value = questionListMessage\(result, file\.name\)/)
  assert.doesNotMatch(setup, /over the 60-question limit/) // the wording lives in uploads.js only
})

test('Question banks has Upload question list for every exam', async () => {
  const banks = await source('BanksTab.vue')
  assert.match(banks, /<input type="file" accept="\.docx,\.pptx,\.pdf,\.csv,\.md,\.txt" class="sr-only" :disabled="listBusy" @change="uploadList" \/>/)
  assert.match(banks, /\{\{ listBusy \? 'Uploading' : 'Upload question list' \}\}/)
  assert.match(banks, /api\.uploadQuestionList\(course, exam, file\)/)
  assert.match(banks, /listMessage\.value = questionListMessage\(result, file\.name\)/)
  assert.match(banks, /for \(const q of added\) bank\.value\.questions\.push\(forEditor\(q\)\)/) // a later Save questions keeps them
  assert.match(banks, /<p v-if="listError" class="error" role="alert">/)
  const upload = banks.slice(banks.indexOf('async function uploadList'), banks.indexOf('async function focusOwn'))
  assert.doesNotMatch(upload, /cardsMode|index_cards/) // not tied to Index cards mode
  // the two pickers offer the same file types, the ones the server reads (controller/question_list.py TYPES)
  const offered = (text) => text.match(/accept="(\.docx[^"]*)"/)[1]
  assert.equal(offered(banks), '.docx,.pptx,.pdf,.csv,.md,.txt')
  assert.equal(offered(await source('SetupTab.vue')), '.docx,.pptx,.pdf,.csv,.md,.txt')
})
