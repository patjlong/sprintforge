import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

// The live transport has no Vue lifecycle dependencies. Supply refs and a peer with real async calls.
let serial = 0
async function fixture({ playable = true, playError = false, speakingStatus = 200 } = {}) {
  let stopped = 0
  const audio = { readyState: 'live', muted: false, stop: () => { stopped += 1 } }
  const video = { readyState: 'live', stop: () => { stopped += 1 } }
  const stream = { getTracks: () => [audio, video], getAudioTracks: () => [audio], getVideoTracks: () => [video] }
  const media = { readyState: playable ? 4 : 0, videoWidth: playable ? 640 : 0, play: async () => { if (playError) throw new Error('Playback blocked') } }
  let peer
  globalThis.RTCPeerConnection = class {
    constructor() { peer = this; this.connectionState = 'connecting' }
    addTransceiver() {}
    async createOffer() { return { sdp: 'offer', type: 'offer' } }
    async setLocalDescription(offer) { this.localDescription = offer }
    async setRemoteDescription() { this.ontrack({ streams: [stream] }); this.connectionState = 'connected'; this.onconnectionstatechange() }
    close() { this.connectionState = 'closed' }
  }
  globalThis.RTCSessionDescription = class { constructor(value) { Object.assign(this, value) } }
  globalThis.fetch = async (url, options) => {
    assert.equal(options.headers['X-SprintForge'], '1')
    const status = url === '/is_speaking' ? speakingStatus : 200
    return { ok: status === 200, status, json: async () => url === '/offer' ? { sdp: 'answer', type: 'answer', sessionid: 4 } : { data: false } }
  }
  let source = await readFile(new URL('./useAvatarLink.js', import.meta.url), 'utf8')
  source = source.replace(/^import .*$/gm, '')
  source = 'const ref = (value) => ({value}); const isDemo = () => false; const SF_HEADER = {"X-SprintForge":"1"};\n' + source
  const module = await import('data:text/javascript;base64,' + Buffer.from(source + `\n// ${serial++}`).toString('base64'))
  return { link: module.useLiveAvatarLink(), media, peer: () => peer, stopped: () => stopped }
}

test('SDP without playable media times out and closes its peer', async () => {
  const f = await fixture({ playable: false })
  await assert.rejects(f.link.connect(f.media, 'prof_duke', { timeout: 5 }), /No playable/)
  assert.equal(f.peer().connectionState, 'closed')
  assert.equal(f.link.sessionId.value, null)
  assert.equal(f.media.srcObject, null)
})
test('autoplay rejection closes the peer and offers a retry', async () => {
  const f = await fixture({ playError: true })
  await assert.rejects(f.link.connect(f.media, 'prof_duke'), /Playback blocked/)
  assert.equal(f.link.state.value, 'failed')
  assert.ok(f.stopped() >= 2)
})
test('received playable media connects and track loss fails the link', async () => {
  const f = await fixture()
  assert.equal(await f.link.connect(f.media, 'prof_duke'), 4)
  f.media.srcObject.getTracks()[0].onended()
  assert.equal(f.link.state.value, 'failed')
  f.link.disconnect()
})
test('speaking transport errors never count as silence', async () => {
  const f = await fixture({ speakingStatus: 503 })
  await f.link.connect(f.media)
  await assert.rejects(f.link.isSpeaking(), /connection to the examiner was lost/)
  f.link.disconnect()
})
