// Hands-free answers (exam setting answer_style "hands_free"). The student does not hold a button: once the
// examiner has finished speaking, the page opens the microphone, waits for the student to start talking, and
// ends the turn after a pause (2 seconds by default). The microphone is opened for the student's turn only and
// closed again before the examiner speaks, so the examiner's voice is not recorded as an answer.
//
// createSpeechGate: the pure part (levels in, "start"/"end" out), unit tested without a browser.
// createVoiceTurn: the browser part (getUserMedia, MediaRecorder, a Web Audio level meter). listen() resolves
// with { blob, spoke } when the turn ends by itself or with finishNow(), and with null after cancel().
// onRecording(true) once the recorder runs and onRecording(false) when it stops, so the page can offer I'm done (and
// send the recording at the time limit) even when the gate never heard speech: spoke is false then, the audio is not.

export const VOICE_DEFAULTS = {
  endSilenceMs: 2000, // quiet this long after speech ends the turn
  startMs: 150, // speech must last this long to count (a click or a cough is shorter)
  calibrateMs: 250, // the first moments set the room's noise floor (400 until 2026-11-11)
  floorCap: 0.03, // a calibration quieter than this is a quiet room (until 2026-11-24 the floor was capped here)
  // Louder than floorCap from the moment the microphone opens (2026-11-24): a student talking at once, or room noise.
  // The calibration level becomes the floor, uncapped, so steady noise never starts a turn (and so never holds one open
  // until maxMs), and a level ratio times louder is speech over that room. Speech also dips between words; steady noise
  // does not. When the calibration level is at least floorCap * ratio (as loud as a student at the microphone), a dip
  // below dipRatio of it lasting dipTicks ticks in a row, within dipWatchMs of the microphone opening, starts the turn
  // from the moment the microphone opened, with the dip as the room's floor. A single dropout tick is not a dip, and
  // quieter chatter (below floorCap * ratio, like the capped bar before 2026-11-24) is never taken for the student.
  // dipWatchMs was 5000 until the council gate finding (2026-11-24): a student who talked from the first moment with
  // no gap for six seconds was never heard. It now watches the whole turn (maxMs), so the first gap starts it however late.
  // Trade-off, synthetic traces only (tools/endpoint_replay.mjs): chatter at least that loud with gaps between its
  // words cannot be told from the student by level, so it still starts a turn that does not end before maxMs (the
  // capped bar did not start on that trace, but did on steady noise that loud), and loud noise that stops for good
  // starts a short turn whenever it stops. A student who talks at once and never dips below half that level, or who
  // talks at once between floorCap and floorCap * ratio, is not heard by the gate at all; the page still sends the
  // recording on I'm done or at the answer time limit (StudentView.vue). All of these need a check in the classroom.
  dipRatio: 0.5,
  dipTicks: 2,
  dipWatchMs: null, // null: the whole turn (maxMs, also when a caller overrides maxMs)
  minLevel: 0.012, // never trigger below this level, however quiet the room
  ratio: 3, // speech is this many times louder than the noise floor
  maxMs: 10 * 60 * 1000 // a turn never records longer than this
}

function median(values) {
  if (!values.length) return 0
  const sorted = [...values].sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2
}

export function createSpeechGate(options = {}) {
  const o = { ...VOICE_DEFAULTS, ...options }
  if (o.dipWatchMs == null) o.dipWatchMs = o.maxMs
  let first = null
  let floor = 0
  let calibration = [] // levels heard while calibrating; null once the floor is set from them
  let heard = null // the median level of the calibration time
  let watching = false // the calibration was as loud as a student at the microphone: a dip between words starts the turn
  let dips = [] // the levels of the dip ticks in a row so far
  let loudSince = null
  let speechAt = null
  let lastVoice = null
  let ended = false
  const threshold = () => Math.max(o.minLevel, floor * o.ratio)

  function push(level, t) {
    if (ended) return 'ended'
    if (first === null) first = t
    if (speechAt === null) {
      if (t - first < o.calibrateMs) { // learn the noise floor before listening for speech
        calibration.push(level)
        return 'waiting'
      }
      if (calibration) { // the median ignores a few loud moments
        heard = median(calibration)
        floor = heard // a quiet room (the usual case), or a loud one: its steady level is never speech by itself
        watching = heard >= o.floorCap * o.ratio
        calibration = null
      }
      if (watching && t - first < o.dipWatchMs) {
        if (level < heard * o.dipRatio) {
          dips.push(level)
          if (dips.length >= o.dipTicks) { // a gap between words: the student was talking from the start
            floor = Math.max(...dips) // what is left in the gap is the room
            watching = false
            speechAt = first
            lastVoice = t
            return 'start'
          }
        } else {
          dips = []
        }
      }
      if (level >= threshold()) {
        loudSince = loudSince ?? t
        if (t - loudSince >= o.startMs) {
          speechAt = loudSince
          lastVoice = t
          return 'start'
        }
        return 'waiting'
      }
      loudSince = null
      floor += (level - floor) * 0.05 // the floor follows slow changes in the room (a fan, traffic)
      return 'waiting'
    }
    if (level >= threshold() * 0.6) lastVoice = t // a little hysteresis: trailing words still count as speech
    if (t - lastVoice >= o.endSilenceMs || t - speechAt >= o.maxMs) {
      ended = true
      return 'end'
    }
    return 'speaking'
  }
  return { push, threshold, get speaking() { return speechAt !== null && !ended } }
}

export function createVoiceTurn({
  devices = globalThis.navigator?.mediaDevices,
  Recorder = globalThis.MediaRecorder,
  AudioContextClass = globalThis.AudioContext || globalThis.webkitAudioContext,
  clock = { now: () => Date.now(), every: (fn, ms) => setInterval(fn, ms), stop: (id) => clearInterval(id) },
  options = {},
  onSpeechStart = () => {},
  onLevel = () => {},
  onRecording = () => {}
} = {}) {
  let generation = 0
  let active = null

  function release(run) {
    if (run.recording) { run.recording = false; onRecording(false) }
    if (run.timer !== undefined) clock.stop(run.timer)
    run.stream?.getTracks().forEach((track) => track.stop())
    try { run.context?.close() } catch { /* already closed */ }
  }

  async function listen() {
    if (active) return null
    const run = { token: ++generation, chunks: [], spoke: false, ending: false }
    active = run
    const done = new Promise((resolve) => { run.resolve = resolve })
    try {
      run.stream = await devices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
    } catch (error) {
      if (active === run) active = null
      throw error
    }
    if (run.token !== generation || active !== run) { release(run); return null } // cancelled while asking
    run.recorder = new Recorder(run.stream)
    run.recorder.ondataavailable = (event) => event.data.size && run.chunks.push(event.data)
    run.recorder.start()
    run.recording = true
    onRecording(true)
    if (AudioContextClass) {
      run.context = new AudioContextClass()
      const analyser = run.context.createAnalyser()
      analyser.fftSize = 1024
      run.context.createMediaStreamSource(run.stream).connect(analyser)
      const buffer = new Float32Array(analyser.fftSize)
      const gate = createSpeechGate(options)
      run.timer = clock.every(() => {
        if (run.ending) return
        analyser.getFloatTimeDomainData(buffer)
        let sum = 0
        for (const value of buffer) sum += value * value
        const level = Math.sqrt(sum / buffer.length)
        onLevel(level)
        const event = gate.push(level, clock.now())
        if (event === 'start') { run.spoke = true; onSpeechStart() }
        else if (event === 'end') finishNow()
      }, 50)
    } // without Web Audio the turn ends only with finishNow (the I'm done button or the time limit)
    return done
  }

  async function finishNow() {
    const run = active
    if (!run || run.ending) return
    if (!run.recorder) { cancel(); return } // still waiting for microphone permission: nothing was recorded
    run.ending = true
    if (run.timer !== undefined) clock.stop(run.timer)
    const stopped = new Promise((resolve) => { run.recorder.onstop = resolve })
    if (run.recorder.state !== 'inactive') run.recorder.stop()
    await stopped
    release(run)
    if (active === run) active = null
    if (run.token !== generation) { run.resolve(null); return }
    run.resolve({ blob: new Blob(run.chunks, { type: run.recorder.mimeType || 'audio/webm' }), spoke: run.spoke })
  }

  function cancel() {
    generation += 1
    const run = active
    active = null
    if (!run) return
    run.ending = true
    if (run.recorder && run.recorder.state !== 'inactive') { run.recorder.onstop = null; run.recorder.stop() }
    release(run)
    run.resolve(null)
  }

  return { listen, finishNow, cancel, get listening() { return Boolean(active) }, get recording() { return Boolean(active?.recording) } }
}
