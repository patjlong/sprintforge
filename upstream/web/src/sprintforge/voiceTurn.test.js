import test from 'node:test'
import assert from 'node:assert/strict'
import { createSpeechGate, createVoiceTurn, VOICE_DEFAULTS } from './voiceTurn.js'

// feed the gate a level every 50 ms: [level, how many ms]
function run(gate, steps, start = 0) {
  let t = start
  const events = []
  for (const [level, ms] of steps) {
    for (let i = 0; i < ms; i += 50) {
      const event = gate.push(level, t)
      if (event === 'start' || event === 'end') events.push([event, t])
      t += 50
    }
  }
  return events
}

test('speech starts the turn and a 2 second pause ends it', () => {
  assert.equal(VOICE_DEFAULTS.endSilenceMs, 2000)
  const events = run(createSpeechGate(), [[0.002, 500], [0.1, 2000], [0.002, 2500]])
  assert.equal(events.length, 2)
  assert.equal(events[0][0], 'start')
  assert.equal(events[1][0], 'end')
  assert.ok(events[1][1] - 2450 >= 2000, 'ends only after 2 seconds of quiet after the last loud moment')
})

test('the default pause does not end the answer a moment early', () => {
  const events = run(createSpeechGate(), [[0.002, 500], [0.1, 2000], [0.002, 1900]])
  assert.deepEqual(events.map(([event]) => event), ['start'])
})

test('a short thinking pause does not end the answer', () => {
  const events = run(createSpeechGate(), [[0.002, 500], [0.1, 1000], [0.002, 1500], [0.1, 1000], [0.002, 1000]])
  assert.deepEqual(events.map(([event]) => event), ['start'])
})

test('a click or cough shorter than the start time is ignored', () => {
  const events = run(createSpeechGate(), [[0.002, 500], [0.2, 100], [0.002, 5000]])
  assert.deepEqual(events, [])
})

test('a noisy room raises the bar: steady fan noise is not speech, talking over it is', () => {
  const gate = createSpeechGate()
  assert.deepEqual(run(gate, [[0.02, 3000]]), [])
  assert.ok(gate.threshold() > 0.05)
  const events = run(gate, [[0.2, 500]], 3000)
  assert.equal(events[0][0], 'start')
})

test('the pause length is configurable', () => {
  const events = run(createSpeechGate({ endSilenceMs: 2000 }), [[0.002, 500], [0.1, 1000], [0.002, 2500]])
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
})

// speech as the gate hears it: loud, with a short dip between words every half second
const words = (level, ms, gap = 0.004) => Array.from({ length: Math.ceil(ms / 500) }, () => [[level, 400], [gap, 100]]).flat()

test('a student who starts talking the moment the microphone opens is heard', () => {
  // the old running-mean floor learned the speech itself (0.2) as the room and never started the turn. A perfectly
  // steady level from the first moment is steady room noise (next tests), so the speech here has its gaps between words.
  const events = run(createSpeechGate(), [...words(0.2, 3000), [0.004, 3000]])
  assert.equal(events[0]?.[0], 'start')
  assert.ok(events[0][1] <= VOICE_DEFAULTS.calibrateMs + VOICE_DEFAULTS.startMs + 100, `started at ${events[0][1]} ms`)
  assert.equal(events[1]?.[0], 'end')
})

test('steady loud room noise from the first moment never starts a turn, and speech over it starts and ends one', () => {
  // council finding (2026-11-24): with the floor capped at floorCap, a room whose noise survives the browser's
  // suppression at 0.10 RMS crossed the capped threshold, started a turn and held it open until maxMs
  assert.deepEqual(run(createSpeechGate(), [[0.1, 8000]]), [])
  const gate = createSpeechGate()
  run(gate, [[0.1, 2000]])
  assert.ok(gate.threshold() >= 0.25, `threshold ${gate.threshold()}`)
  const events = run(gate, [...words(0.4, 2000, 0.1), [0.1, 3000]], 2000)
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
})

test('a student who talks at once in a loud room is heard, and the room between words ends the turn', () => {
  const events = run(createSpeechGate(), [...words(0.4, 2500, 0.1), [0.1, 3000]])
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
  assert.ok(events[0][1] <= VOICE_DEFAULTS.calibrateMs + VOICE_DEFAULTS.startMs + 100, `started at ${events[0][1]} ms`)
})

// council repair round (2026-11-24), synthetic levels at the real 50 ms tick, laptop only
test('background chatter quieter than the old capped bar never starts a turn', () => {
  // speech-like chatter at 0.06 with 100 ms gaps to 0.02 and nobody at the microphone: the first dip gate started at
  // 400 ms and never ended; the capped gate before it never started
  const chatter = Array.from({ length: 20 }, () => [[0.06, 400], [0.02, 100]]).flat()
  assert.deepEqual(run(createSpeechGate(), chatter), [])
})

test('one dropout tick in steady loud noise is not a gap between words', () => {
  const steps = [[0.1, 600], [0.04, 50], [0.1, 8000]]
  assert.deepEqual(run(createSpeechGate(), steps), [])
})

test('a student who talks without a gap for the first seconds is still heard', () => {
  // 2 s of speech with no dip below half the calibration level, then quiet: the turn starts at the quiet and keeps
  // the recording from the moment the microphone opened, then ends after the pause
  let events = run(createSpeechGate(), [[0.1, 2000], [0.004, 3000]])
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
  // 1.5 s without a gap, then words with gaps: heard at the first gap, and the quiet after the words ends it
  events = run(createSpeechGate(), [[0.1, 1500], ...words(0.1, 2500), [0.004, 3000]])
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
  assert.ok(events[0][1] <= 2000, `started at ${events[0][1]} ms`) // the first gap between words is at 1900 ms
})

test('a steady room at 0.02 never starts a turn', () => {
  assert.equal(VOICE_DEFAULTS.floorCap, 0.03)
  assert.deepEqual(run(createSpeechGate(), [[0.02, 5000]]), [])
})

test('the calibration floor is the median, so one loud moment does not raise it', () => {
  const gate = createSpeechGate()
  run(gate, [[0.004, 100], [0.3, 50], [0.004, 100]]) // a click inside the first 250 ms
  run(gate, [[0.004, 50]], 250) // the first push after calibration sets the floor
  assert.ok(gate.threshold() < 0.02, `threshold ${gate.threshold()}`)
})

// council gate finding (2026-11-24), synthetic levels at the real 50 ms tick with a fixed-seed jitter, laptop only.
// The gate at d812fa6 (floor capped at floorCap) started on (a) but also on steady 0.10 noise; the dip gate that
// replaced it watched for a gap for 5 s only, so (a) was never heard and a hands-free answer could be lost at the
// time limit. All four must hold together.
function jittered(segments, seed) {
  let state = seed >>> 0
  const next = () => { state = (Math.imul(state, 1664525) + 1013904223) >>> 0; return state / 2 ** 32 }
  const levels = []
  for (const [kind, level, ms, gap] of segments) {
    for (let i = 0; i < ms; i += 50) {
      const jitter = 0.8 + 0.4 * next()
      if (kind === 'tick') levels.push(level)
      else levels.push((kind === 'words' && i % 500 >= 400 ? gap : level) * jitter)
    }
  }
  return levels
}
function replay(levels) {
  const gate = createSpeechGate()
  const events = []
  levels.forEach((level, index) => {
    const event = gate.push(level, index * 50)
    if (event === 'start' || event === 'end') events.push([event, index * 50])
  })
  return events
}

for (const level of [0.1, 0.2, 0.4]) {
  test(`(a) a student who talks at ${level} from the moment the microphone opens, first gap after six seconds, is heard`, () => {
    const events = replay(jittered([['talk', level, 6500], ['words', level, 2500, 0.004], ['room', 0.004, 4000]], 1))
    assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
    assert.ok(events[0][1] >= 6500 && events[0][1] <= 7000, `started at ${events[0][1]} ms, at the first gap`)
    assert.ok(events[1][1] >= 8800 + VOICE_DEFAULTS.endSilenceMs, `ended at ${events[1][1]} ms, after the last word`)
  })
}

test('(b) normal speech after a moment of quiet starts and ends a turn', () => {
  const events = replay(jittered([['room', 0.004, 600], ['words', 0.1, 2500, 0.004], ['room', 0.004, 4000]], 2))
  assert.deepEqual(events.map(([event]) => event), ['start', 'end'])
  assert.ok(events[0][1] <= 1000, `started at ${events[0][1]} ms`)
})

test('(c) steady loud room noise never starts a turn (commit c0037ce)', () => {
  assert.deepEqual(replay(jittered([['room', 0.1, 12000]], 3)), [])
  assert.deepEqual(replay(jittered([['tick', 0.1, 12000]], 3)), [])
})

test('(d) quiet chatter and a single dropout tick never start a turn (commit 4d2eae4)', () => {
  assert.deepEqual(replay(jittered([['words', 0.06, 12000, 0.02]], 4)), [])
  assert.deepEqual(replay(jittered([['room', 0.1, 600], ['tick', 0.04, 50], ['room', 0.1, 8000]], 5)), [])
  assert.deepEqual(replay(jittered([['room', 0.1, 7000], ['tick', 0.04, 50], ['room', 0.1, 4000]], 6)), [], 'a late dropout tick neither')
})

function fixture(levels) {
  let t = 0
  let tick = null
  let stopped = 0
  let resolvePermission
  const stream = { getTracks: () => [{ stop: () => { stopped += 1 } }] }
  const devices = { getUserMedia: () => new Promise((done) => { resolvePermission = done }) }
  class Recorder {
    constructor(value) { this.stream = value; this.state = 'inactive'; this.mimeType = 'audio/webm' }
    start() { this.state = 'recording' }
    stop() { this.state = 'inactive'; this.ondataavailable?.({ data: new Blob(['answer audio']) }); queueMicrotask(() => this.onstop?.()) }
  }
  let current = 0.002
  class AudioContextClass {
    createAnalyser() { return { fftSize: 0, getFloatTimeDomainData: (buffer) => buffer.fill(current) } }
    createMediaStreamSource() { return { connect() {} } }
    close() {}
  }
  const clock = { now: () => t, every: (fn) => { tick = fn; return 1 }, stop: () => { tick = null } }
  let spoke = 0
  const turn = createVoiceTurn({ devices, Recorder, AudioContextClass, clock, onSpeechStart: () => { spoke += 1 } })
  const advance = (level, ms) => { current = level; for (let i = 0; i < ms; i += 50) { tick?.(); t += 50 } }
  return { turn, allow: () => resolvePermission(stream), advance, stats: () => ({ stopped, spoke, ticking: Boolean(tick) }) }
}

test('a turn records, ends itself after the pause and closes the microphone', async () => {
  const f = fixture()
  const listening = f.turn.listen()
  f.allow()
  await new Promise((r) => setTimeout(r))
  f.advance(0.002, 500); f.advance(0.1, 1500); f.advance(0.002, 3200)
  const result = await listening
  assert.equal(result.spoke, true)
  assert.ok(result.blob.size > 0)
  assert.deepEqual(f.stats(), { stopped: 1, spoke: 1, ticking: false })
  assert.equal(f.turn.listening, false)
})

test('I am done ends the turn early with what was said', async () => {
  const f = fixture()
  const listening = f.turn.listen()
  f.allow()
  await new Promise((r) => setTimeout(r))
  f.advance(0.002, 500); f.advance(0.1, 600)
  f.turn.finishNow()
  const result = await listening
  assert.equal(result.spoke, true)
  assert.equal(f.stats().stopped, 1)
})

test('cancel while permission is pending records nothing and stops the late stream', async () => {
  const f = fixture()
  const listening = f.turn.listen()
  f.turn.cancel()
  f.allow()
  assert.equal(await listening, null)
  assert.equal(f.stats().stopped, 1)
})

test('cancel during a turn (the examiner speaks, End session) resolves null and closes the microphone', async () => {
  const f = fixture()
  const listening = f.turn.listen()
  f.allow()
  await new Promise((r) => setTimeout(r))
  f.advance(0.002, 500); f.advance(0.1, 500)
  f.turn.cancel()
  assert.equal(await listening, null)
  assert.deepEqual(f.stats(), { stopped: 1, spoke: 1, ticking: false })
})
