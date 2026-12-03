// uploads.js: what every file upload on the professor pages shares (2026-11-11). No Vue, so node --test can check
// it (uploads.test.js). api.js sends each uploaded file through sendFile().
//
// - UPLOAD_LIMITS: the size limit of each upload and the sentence a too-large file gets. The same numbers and
//   sentences as the server (controller/upload_limits.py; controller/tests/test_upload_limits.py compares the two
//   tables), so a file that is too large is refused here, at once, before anything is sent.
// - sendFile(): the size check, then the POST with the X-SprintForge header every POST carries. A request that
//   never gets an answer (no network, the server is gone) becomes the one plain sentence the rest of the page
//   uses, never the browser's own "Failed to fetch".
// - questionListMessage(): what the page says after a question list upload, including the lines of the file that
//   were not read as questions, so nothing is dropped without a word.
import { UNREACHABLE } from './apiErrors.js'
import { POST_HEADER } from './roleChoice.js'

// key: { bytes, message }. One entry per line, in the order of controller/upload_limits.py.
export const UPLOAD_LIMITS = {
  roster: { bytes: 5000000, message: 'That file is too large (5 MB limit).' },
  questionList: { bytes: 20000000, message: 'That file is too large (20 MB limit).' },
  material: { bytes: 60000000, message: 'That file is too large (60 MB limit).' },
  background: { bytes: 20000000, message: 'That image is too large (20 MB limit).' },
  avatarPhoto: { bytes: 15000000, message: 'That photo is too large (15 MB limit).' },
  avatarVoice: { bytes: 25000000, message: 'That recording is too large (25 MB limit).' }
}
export const EMPTY_FILE = 'That file is empty.'

// '' when the file may be sent, else the sentence to show. file: a File or Blob (anything with a size).
export function sizeProblem(kind, file) {
  const limit = UPLOAD_LIMITS[kind]
  const size = file && typeof file.size === 'number' ? file.size : -1
  if (size === 0) return EMPTY_FILE
  if (limit && size > limit.bytes) return limit.message
  return ''
}

// POST one file as the raw request body. Resolves with the fetch Response (api.js reads it); throws an Error with
// a plain sentence when the file is empty or too large (nothing is sent) or when no answer came.
export async function sendFile(url, file, contentType, kind, fetchImpl = globalThis.fetch) {
  const problem = sizeProblem(kind, file)
  if (problem) throw new Error(problem)
  try {
    return await fetchImpl(url, { method: 'POST', headers: { ...POST_HEADER, 'Content-Type': contentType || 'application/octet-stream' }, body: file })
  } catch {
    throw new Error(UNREACHABLE)
  }
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`

// result: the answer of POST /gw/catalog/question-list/upload ({added, found, duplicates, over_limit, skipped,
// skipped_total}). skipped holds the first lines of the file that were not read as questions.
export function questionListMessage(result, fileName) {
  const r = result || {}
  const extra = [r.duplicates ? `${r.duplicates} already in the exam` : '', r.over_limit ? `${r.over_limit} over the 60-question limit` : '']
    .filter(Boolean).join(', ')
  let text = `Added ${r.added || 0} of ${plural(r.found || 0, 'question')} from ${fileName}${extra ? ` (skipped: ${extra})` : ''}.`
  const lines = Array.isArray(r.skipped) ? r.skipped.filter((line) => typeof line === 'string' && line.trim()) : []
  const total = Math.max(Number(r.skipped_total) || 0, lines.length)
  if (total > 0) {
    const shown = lines.slice(0, 3).map((line) => `"${line.length > 60 ? `${line.slice(0, 57)}...` : line}"`).join(', ')
    const more = total - Math.min(3, lines.length)
    text += ` ${plural(total, 'line')} ${total === 1 ? 'was' : 'were'} not read as ${total === 1 ? 'a question' : 'questions'}`
    text += shown ? `: ${shown}${more > 0 ? `, and ${more} more` : ''}.` : '.'
    text += ' A question needs at least three words, on a numbered or bulleted line or ending with a question mark.'
  }
  return text
}
