// A permission request can finish after release, End, blur or navigation.
export function createMicrophone(devices = globalThis.navigator?.mediaDevices, Recorder = globalThis.MediaRecorder) {
  let generation = 0
  let held = false
  let pending = false
  let recorder = null
  let chunks = []
  const stopTracks = (stream) => stream?.getTracks().forEach((track) => track.stop())

  function cancel() {
    generation += 1
    held = false
    if (recorder) {
      stopTracks(recorder.stream)
      if (recorder.state !== 'inactive') recorder.stop()
      recorder = null
    }
    chunks = []
  }

  async function start() {
    if (pending || recorder) return false
    held = true
    pending = true
    const token = generation
    let stream = null
    try {
      stream = await devices.getUserMedia({ audio: true })
      if (!held || token !== generation) { stopTracks(stream); return false }
      chunks = []
      recorder = new Recorder(stream)
      recorder.ondataavailable = (event) => event.data.size && chunks.push(event.data)
      recorder.start()
      return true
    } catch (error) {
      stopTracks(stream)
      throw error
    } finally {
      pending = false
    }
  }

  async function finish() {
    held = false
    if (!recorder) { generation += 1; return null }
    const current = recorder
    const token = generation
    const stopped = new Promise((resolve) => { current.onstop = resolve })
    stopTracks(current.stream)
    if (current.state !== 'inactive') current.stop()
    await stopped
    if (token !== generation) return null
    const blob = new Blob(chunks, { type: current.mimeType || 'audio/webm' })
    recorder = null
    chunks = []
    return blob
  }
  return { start, finish, cancel }
}
