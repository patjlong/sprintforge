// The WebRTC link to the avatar backend, for the SprintForge views.
// No STUN server: the avatar runs on this laptop, so an outside server only leaks the address.
// In demo mode (mode.js, chosen once per page load) the same surface comes from demo/demoLink.js,
// which plays pre-generated clips in the browser and never calls /offer, /is_speaking or /interrupt_talk.
// Each POST carries SF_HEADER (X-SprintForge: 1, from api.js), which the box edge requires (2026-10-13).
import { ref } from 'vue'
import { isDemo } from './mode.js'
import { SF_HEADER } from './api.js'
import { useDemoLink } from './demo/demoLink.js'

const DEMO = isDemo()

export function useAvatarLink() {
  return DEMO ? useDemoLink() : useLiveAvatarLink()
}

export function useLiveAvatarLink() {
  const sessionId = ref(null)
  const state = ref('idle') // idle | connecting | connected | failed | closed
  let pc = null
  let media = null
  let lossTimer = null

  // mediaEl: a <video> for lip-sync avatars, or an <audio> for animated-image avatars (only the voice
  // is needed). avatarId: the backend avatar folder to render, or null for the default.
  async function connect(mediaEl, avatarId = null, { timeout = 20000 } = {}) {
    const videoEl = mediaEl
    disconnect()
    state.value = 'connecting'
    pc = new RTCPeerConnection({ iceServers: [] })
    const peer = pc
    media = mediaEl
    pc.addTransceiver('video', { direction: 'recvonly' })
    pc.addTransceiver('audio', { direction: 'recvonly' })
    pc.ontrack = (event) => {
      if (videoEl && event.streams && event.streams[0]) videoEl.srcObject = event.streams[0]
    }
    pc.onconnectionstatechange = () => {
      if (!pc) return
      clearTimeout(lossTimer)
      if (pc.connectionState === 'connected') state.value = 'connected'
      if (pc.connectionState === 'failed') state.value = 'failed'
      if (pc.connectionState === 'disconnected') lossTimer = setTimeout(() => { if (pc === peer && peer.connectionState !== 'connected') state.value = 'failed' }, 3000)
    }
    try {
    const offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    const response = await fetch('/offer', {
      method: 'POST',
      headers: { ...SF_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ sdp: pc.localDescription.sdp, type: pc.localDescription.type, avatar_id: avatarId || undefined }),
      signal: AbortSignal.timeout(timeout)
    })
    if (!response.ok) {
      state.value = 'failed'
      throw new Error(`The avatar did not answer (HTTP ${response.status}). Is another session already open?`)
    }
    const answer = await response.json()
    await pc.setRemoteDescription(new RTCSessionDescription({ sdp: answer.sdp, type: answer.type }))
    sessionId.value = answer.sessionid
    const deadline = Date.now() + timeout
    while (pc === peer && Date.now() < deadline && state.value !== 'failed') {
      const stream = mediaEl?.srcObject
      const audio = stream?.getAudioTracks().some((track) => track.readyState === 'live' && !track.muted)
      const video = !avatarId || (mediaEl.videoWidth > 0 && stream?.getVideoTracks().some((track) => track.readyState === 'live'))
      if (state.value === 'connected' && audio && video && mediaEl.readyState >= 2) {
        await mediaEl.play()
        stream.getTracks().forEach((track) => { track.onended = () => { if (pc === peer) state.value = 'failed' } })
        return answer.sessionid
      }
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    throw new Error('No playable avatar media arrived. Check the connection and retry. Close this window and open SprintForge again.')
    } catch (error) {
      disconnect()
      state.value = 'failed'
      throw error
    }
  }

  function disconnect() {
    clearTimeout(lossTimer)
    if (pc) {
      pc.close()
      pc = null
    }
    state.value = sessionId.value ? 'closed' : 'idle'
    sessionId.value = null
    if (media) { media.srcObject?.getTracks().forEach((track) => track.stop()); media.srcObject = null }
  }

  async function isSpeaking() {
    if (!sessionId.value) return false
    const response = await fetch('/is_speaking', {
      method: 'POST',
      headers: { ...SF_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ sessionid: sessionId.value }),
      signal: AbortSignal.timeout(5000)
    })
    if (!response.ok) throw new Error('The connection to the examiner was lost. Reconnect before answering.')
    const body = await response.json()
    return Boolean(body.data)
  }

  function interrupt() {
    if (!sessionId.value) return
    fetch('/interrupt_talk', {
      method: 'POST',
      headers: { ...SF_HEADER, 'Content-Type': 'application/json' },
      body: JSON.stringify({ sessionid: sessionId.value })
    }).catch(() => {})
  }

  return { sessionId, state, connect, disconnect, isSpeaking, interrupt }
}
