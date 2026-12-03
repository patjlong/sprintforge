// Replay synthetic microphone traces through the hands-free speech gate (sprint 4 package F7).
//
//   node tools/endpoint_replay.mjs            writes benchmarks/results/endpoint-replay.json
//   node tools/endpoint_replay.mjs --stdout   prints the same JSON instead
//
// The gate (createSpeechGate in upstream/web/src/sprintforge/voiceTurn.js) turns microphone levels into "start" and
// "end". This feeds it deterministic, invented level traces at the browser's 50 ms tick: speech, a thinking pause of
// 0.5, 1.0, 1.5, 2.5 or 3.5 s, then more speech, plus one trace where the student talks the moment the microphone
// opens. For each end-of-answer pause (endSilenceMs 1200, 1500, 2000, 3000, and the current defaults) it reports
// false cut-offs (the turn ended before the final speech began) and the time from the last speech to "end".
// Since 2026-11-24 also noisier rooms (a council finding on floorCap): a room at 0.02, steady noise at 0.05 and 0.10
// RMS with louder speech over it, steady 0.10 noise with nobody speaking, and talking at once over 0.10 noise. For
// those it also reports false starts (a start before any speech) and turns that never ended.
// Since the council repair round (2026-11-24): speech-like chatter that is not the student (kind 'chatter', gaps like
// speech but never counted as speech) at 0.06 and at 0.10, and a student who talks without a gap from the moment the
// microphone opens (kind 'talk') for 2 s then stops, or for 1.5 s then goes on in words with gaps.
// Since the council gate finding (2026-11-24): a student who talks without a gap for 6.5 s from the moment the
// microphone opens, at 0.1 and at 0.2, then goes on in words with gaps (the gate watched for a gap for 5 s only and
// never heard them), and steady 0.10 noise that stops for good after 8 s with nobody speaking.
//
// Laptop only: no browser, no microphone, no server. Synthetic levels are not a room, so these numbers compare
// settings with each other; they are not a measurement of real students. Two runs give identical JSON apart from
// "generated". This is the evidence a change to the default pause needs; it changes no default itself.
import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createSpeechGate, VOICE_DEFAULTS } from '../upstream/web/src/sprintforge/voiceTurn.js'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const OUT = join(ROOT, 'benchmarks', 'results', 'endpoint-replay.json')
const TICK_MS = 50
const ROOM = 0.004 // a quiet room, before the browser's noise suppression
const SPEECH = 0.1 // a speaking student
const TAIL_MS = 6000 // quiet after the last speech, longer than any pause tested

// a tiny fixed-seed generator, so every run sees the same levels
function random(seed) {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 2 ** 32
  }
}

// segments: [kind, ms] with kind 'room', 'speech', 'talk', 'chatter' or 'noise'. Speech dips to the room's level for
// 100 ms in every 500 ms, like the gaps between words; talk is speech with no gaps; chatter sounds like speech but is
// not the student, so it is never counted as speech; noise is at the voice level with no gaps and is never speech
// either. The room jitters a little around its level. room and voice: the two levels of this trace.
function trace(name, segments, seed, { room = ROOM, voice = SPEECH } = {}) {
  const next = random(seed)
  const levels = []
  const speech = [] // [startMs, endMs] of each speech segment
  let t = 0
  for (const [kind, ms] of segments) {
    if (kind === 'speech' || kind === 'talk') speech.push([t, t + ms])
    for (let i = 0; i < ms; i += TICK_MS) {
      const jitter = 0.8 + 0.4 * next()
      const gap = (kind === 'speech' || kind === 'chatter') && i % 500 >= 400
      levels.push(kind !== 'room' && !gap ? voice * jitter : room * jitter)
    }
    t += ms
  }
  return { name, levels, speech, ms: t, room, voice }
}

const PAUSES_MS = [500, 1000, 1500, 2500, 3500]
const TRACES = [
  ...PAUSES_MS.map((pause, index) => trace(`pause-${(pause / 1000).toFixed(1)}s`,
    [['room', 600], ['speech', 2500], ['room', pause], ['speech', 2000], ['room', TAIL_MS]], 101 + index)),
  trace('speech-at-mic-open', [['speech', 2500], ['room', 1000], ['speech', 1500], ['room', TAIL_MS]], 211),
  trace('room-0.02', [['room', 600], ['speech', 2500], ['room', 1000], ['speech', 2000], ['room', TAIL_MS]], 307,
    { room: 0.02, voice: 0.1 }),
  trace('steady-noise-0.05', [['room', 600], ['speech', 2500], ['room', 1000], ['speech', 2000], ['room', TAIL_MS]], 311,
    { room: 0.05, voice: 0.25 }),
  trace('steady-noise-0.10', [['room', 1500], ['speech', 2500], ['room', 1000], ['speech', 2000], ['room', TAIL_MS]], 313,
    { room: 0.1, voice: 0.4 }),
  trace('steady-noise-0.10-nobody-speaks', [['room', 10000]], 317, { room: 0.1, voice: 0.4 }),
  trace('speech-at-mic-open-noise-0.10', [['speech', 2500], ['room', 1000], ['speech', 1500], ['room', TAIL_MS]], 331,
    { room: 0.1, voice: 0.4 }),
  trace('chatter-0.06-nobody-at-the-mic', [['chatter', 10000]], 401, { room: 0.02, voice: 0.06 }),
  trace('chatter-0.10-nobody-at-the-mic', [['chatter', 10000]], 403, { room: 0.03, voice: 0.1 }),
  trace('talk-at-once-2s-no-gap-then-quiet', [['talk', 2000], ['room', TAIL_MS]], 409),
  trace('talk-at-once-1.5s-no-gap-then-words', [['talk', 1500], ['speech', 2500], ['room', TAIL_MS]], 419),
  trace('talk-at-once-6.5s-no-gap-then-words', [['talk', 6500], ['speech', 2500], ['room', TAIL_MS]], 421),
  trace('talk-at-once-0.2-6.5s-no-gap-then-words', [['talk', 6500], ['speech', 2500], ['room', TAIL_MS]], 423,
    { voice: 0.2 }),
  trace('steady-noise-0.10-stops-at-8s-nobody-speaks', [['noise', 8000], ['room', TAIL_MS]], 427)
]

const SETTINGS = [
  ...[1200, 1500, 2000, 3000].map((ms) => ({ name: `endSilenceMs-${ms}`, options: { endSilenceMs: ms } })),
  { name: 'current-defaults', options: {} }
]

function replay(setting, item) {
  const gate = createSpeechGate(setting.options)
  let start = null
  let end = null
  item.levels.forEach((level, index) => {
    if (end !== null) return
    const event = gate.push(level, index * TICK_MS)
    if (event === 'start' && start === null) start = index * TICK_MS
    if (event === 'end') end = index * TICK_MS
  })
  const firstSpeech = item.speech[0]
  const finalSpeech = item.speech[item.speech.length - 1]
  return {
    trace: item.name,
    start_ms: start,
    end_ms: end,
    missed_start: Boolean(firstSpeech) && start === null,
    false_start: start !== null && (!firstSpeech || start < firstSpeech[0]),
    never_ended: start !== null && end === null,
    false_cutoff: Boolean(finalSpeech) && end !== null && end < finalSpeech[0],
    last_speech_to_end_ms: finalSpeech && end !== null && end >= finalSpeech[1] ? end - finalSpeech[1] : null
  }
}

function gitRev() {
  try {
    return execFileSync('git', ['rev-parse', '--short', 'HEAD'], { cwd: ROOT, encoding: 'utf8' }).trim()
  } catch {
    return null
  }
}

const results = SETTINGS.map((setting) => {
  const runs = TRACES.map((item) => replay(setting, item))
  const waits = runs.map((run) => run.last_speech_to_end_ms).filter((ms) => ms !== null)
  return {
    setting: setting.name,
    options: { ...VOICE_DEFAULTS, ...setting.options },
    false_cutoffs: runs.filter((run) => run.false_cutoff).length,
    missed_starts: runs.filter((run) => run.missed_start).length,
    false_starts: runs.filter((run) => run.false_start).length,
    never_ended: runs.filter((run) => run.never_ended).length,
    max_last_speech_to_end_ms: waits.length ? Math.max(...waits) : null,
    runs
  }
})

const report = {
  tool: 'tools/endpoint_replay.mjs',
  evidence: 'laptop only, synthetic traces; not measured on the class server or with real students',
  generated: new Date().toISOString(),
  git_rev: gitRev(),
  node: process.version,
  tick_ms: TICK_MS,
  traces: TRACES.map((item) => ({ name: item.name, ms: item.ms, speech_ms: item.speech, room: item.room, voice: item.voice })),
  results
}

const text = JSON.stringify(report, null, 2) + '\n'
if (process.argv.includes('--stdout')) {
  process.stdout.write(text)
} else {
  mkdirSync(dirname(OUT), { recursive: true })
  writeFileSync(OUT, text)
  for (const row of results) {
    console.log(`${row.setting.padEnd(20)} false cut-offs ${row.false_cutoffs}/${TRACES.length}  missed starts ${row.missed_starts}  ` +
      `false starts ${row.false_starts}  never ended ${row.never_ended}  longest wait after the last speech ${row.max_last_speech_to_end_ms} ms`)
  }
  console.log(`wrote ${OUT}`)
}
