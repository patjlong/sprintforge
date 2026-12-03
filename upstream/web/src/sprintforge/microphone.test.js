import test from 'node:test'
import assert from 'node:assert/strict'
import { createMicrophone } from './microphone.js'

function fixture() {
  let resolve
  let stopped = 0
  let requests = 0
  let recorded = 0
  const stream = { getTracks: () => [{ stop: () => { stopped += 1 } }] }
  const devices = { getUserMedia: () => { requests += 1; return new Promise((done) => { resolve = done }) } }
  class Recorder {
    constructor(value) { this.stream = value; this.state = 'inactive'; this.mimeType = 'audio/webm' }
    start() { this.state = 'recording'; recorded += 1 }
    stop() { this.state = 'inactive'; this.ondataavailable?.({ data: new Blob(['test audio']) }); queueMicrotask(() => this.onstop?.()) }
  }
  const mic = createMicrophone(devices, Recorder)
  return { mic, allow: () => resolve(stream), stats: () => ({ stopped, requests, recorded }) }
}

test('release while permission is pending stops a late stream and records nothing', async () => {
  const f = fixture()
  const pending = f.mic.start()
  assert.equal(await f.mic.finish(), null)
  f.allow()
  assert.equal(await pending, false)
  assert.deepEqual(f.stats(), { stopped: 1, requests: 1, recorded: 0 })
})
test('End or navigation cancels capture and discards an in-flight finish', async () => {
  const f = fixture()
  const pending = f.mic.start(); f.allow(); await pending
  const finishing = f.mic.finish()
  f.mic.cancel()
  assert.equal(await finishing, null)
  assert.ok(f.stats().stopped >= 1)
})
test('duplicate permission requests are rejected and a normal release returns audio', async () => {
  const f = fixture()
  const pending = f.mic.start()
  assert.equal(await f.mic.start(), false)
  f.allow(); assert.equal(await pending, true)
  const audio = await f.mic.finish()
  assert.equal(await audio.text(), 'test audio')
  assert.equal(f.stats().requests, 1)
  assert.equal(f.stats().stopped, 1)
})
test('blur during permission does not start a recorder', async () => {
  const f = fixture()
  const pending = f.mic.start(); f.mic.cancel(); f.allow()
  assert.equal(await pending, false)
  assert.equal(f.stats().recorded, 0)
})
