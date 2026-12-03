// Demo mode's stand-in for the WebRTC link (useAvatarLink.js): the same surface, no backend.
// connect() points the student view's media element at demoVoice's stream, so the <audio> element
// plays the pre-generated clips and the puppet and sprite avatars read the voice level from it,
// the same way they read the avatar backend's stream in Live mode.
import { ref } from 'vue'
import * as voice from './demoVoice.js'

let sessionSeed = 0

export function useDemoLink() {
  const sessionId = ref(null)
  const state = ref('idle') // idle | connecting | connected | failed | closed
  let element = null

  // mediaEl: the <audio> element (demo mode always shows lip-sync avatars as a still with voice bars).
  // avatarId is accepted for the same signature and ignored: there is no backend avatar to render.
  async function connect(mediaEl, avatarId = null) {
    void avatarId
    disconnect()
    state.value = 'connecting'
    voice.resume() // inside Begin's click, so the browser lets the voice play
    const stream = voice.stream()
    element = mediaEl || null
    if (element && stream) {
      try {
        element.srcObject = stream
        const playing = element.play && element.play()
        if (playing && playing.catch) playing.catch(() => {})
      } catch {
        /* the analysers still read the stream; only the element's playback failed */
      }
    }
    sessionSeed += 1
    sessionId.value = Date.now() % 1000000 + sessionSeed // a number, like the backend's session ids
    state.value = 'connected'
    return sessionId.value
  }

  function disconnect() {
    voice.stop()
    state.value = sessionId.value ? 'closed' : 'idle'
  }

  async function isSpeaking() {
    if (!sessionId.value) return false
    return voice.isSpeaking()
  }

  function interrupt() {
    if (!sessionId.value) return
    voice.stop()
  }

  return { sessionId, state, connect, disconnect, isSpeaking, interrupt }
}
