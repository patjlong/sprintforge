// Local Kokoro WAV playback, without a WebRTC or talking-head backend.
export function createDirectSpeech(requestSpeech, revoke = (url) => URL.revokeObjectURL(url)) {
  let generation = 0
  let cancelPlayback = null

  function stop() {
    generation += 1
    if (cancelPlayback) cancelPlayback()
  }

  async function play(media, text, onStarted = () => {}) {
    stop()
    const token = generation
    if (!text.trim()) return true
    const url = await requestSpeech(text)
    if (token !== generation) {
      revoke(url)
      return false
    }
    return new Promise((resolve, reject) => {
      let settled = false
      const finish = (completed, error) => {
        if (settled) return
        settled = true
        media.onended = media.onerror = media.onplaying = null
        media.pause()
        media.removeAttribute('src')
        media.load()
        revoke(url)
        cancelPlayback = null
        if (error) reject(error)
        else resolve(completed)
      }
      cancelPlayback = () => finish(false)
      media.srcObject = null
      media.src = url
      media.onplaying = () => onStarted()
      media.onended = () => finish(true)
      media.onerror = () => finish(false, new Error('The examiner audio could not be played. Repeat the question to try again.'))
      try {
        Promise.resolve(media.play()).catch((error) => finish(false, error))
      } catch (error) {
        finish(false, error)
      }
    })
  }

  return { play, stop }
}
