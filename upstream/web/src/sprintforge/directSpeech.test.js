import test from 'node:test'
import assert from 'node:assert/strict'
import { createDirectSpeech } from './directSpeech.js'

function media() {
  return { srcObject: {}, play: async () => {}, pause() {}, removeAttribute() {}, load() {} }
}

test('speech completes on audio end and frees the URL', async () => {
  const freed = []
  const speech = createDirectSpeech(async () => 'blob:question', (url) => freed.push(url))
  const audio = media()
  let started = false
  const playing = speech.play(audio, 'Question?', () => { started = true })
  await Promise.resolve()
  audio.onplaying()
  assert.equal(started, true)
  audio.onended()
  assert.equal(await playing, true)
  assert.deepEqual(freed, ['blob:question'])
  assert.equal(audio.srcObject, null)
})

test('interrupt cancels pending synthesis without playing stale audio', async () => {
  let finishRequest
  const freed = []
  const speech = createDirectSpeech(() => new Promise((resolve) => { finishRequest = resolve }), (url) => freed.push(url))
  const audio = media()
  audio.play = () => { throw new Error('stale audio played') }
  const playing = speech.play(audio, 'Question?')
  speech.stop()
  finishRequest('blob:stale')
  assert.equal(await playing, false)
  assert.deepEqual(freed, ['blob:stale'])
})

test('interrupt during playback resolves without completing the turn', async () => {
  const speech = createDirectSpeech(async () => 'blob:question', () => {})
  const playing = speech.play(media(), 'Question?')
  await Promise.resolve()
  speech.stop()
  assert.equal(await playing, false)
})

test('blocked playback surfaces an error and releases the URL', async () => {
  const freed = []
  const speech = createDirectSpeech(async () => 'blob:question', (url) => freed.push(url))
  const audio = media()
  audio.play = async () => { throw new Error('autoplay blocked') }
  await assert.rejects(speech.play(audio, 'Question?'), /autoplay blocked/)
  assert.deepEqual(freed, ['blob:question'])
})
