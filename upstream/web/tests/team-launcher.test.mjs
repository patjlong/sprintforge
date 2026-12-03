import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import sfLauncher from '../vite-plugin-sf-launcher.js'

function removeFixture(root) {
  assert.equal(path.dirname(path.resolve(root)), path.resolve(os.tmpdir()))
  assert.ok(path.basename(root).startsWith('sprintforge teammate '))
  fs.rmSync(root, { recursive: true, force: true })
}

function call(plugin, method, route, overrides = {}) {
  return new Promise((resolve, reject) => {
    const req = {
      method, url: '/__sf/live/' + route,
      headers: { host: 'localhost:49876', 'x-sprintforge': 'launcher' },
      socket: { remoteAddress: '127.0.0.1', localPort: 49876 },
      resume() {},
      ...overrides,
    }
    const headers = {}
    const res = {
      statusCode: 0, headersSent: false,
      setHeader(name, value) { headers[name] = value },
      end(value) { resolve({ status: this.statusCode, body: value ? JSON.parse(value) : null, headers }) },
    }
    plugin.api.middleware(req, res, () => reject(new Error('Unexpected middleware fallthrough')))
  })
}

test('shared checkout reports unavailable before any service probing or launcher writes', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sprintforge teammate '))
  try {
    const plugin = sfLauncher({ root })
    const result = await call(plugin, 'GET', 'status')
    assert.equal(result.status, 200)
    assert.equal(result.body.available, false)
    assert.equal(result.body.setup_required, true)
    assert.match(result.body.error, /python tools\/team.py doctor/)
    assert.match(result.body.error, /Ubuntu USB/)
    assert.equal(fs.existsSync(path.join(root, 'runtime')), false)
    assert.match(plugin.api.ctx.messages.ownsPage, /Stop SprintForge/)
    assert.doesNotMatch(plugin.api.ctx.messages.ownsPage, /Pat Avatar/)
  } finally {
    removeFixture(root)
  }
})

test('start, stop and dry run refuse missing launcher without claiming a successful launch', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sprintforge teammate '))
  try {
    const plugin = sfLauncher({ root })
    for (const route of ['start', 'stop', 'start?dry=1', 'stop?dry=1']) {
      const result = await call(plugin, 'POST', route)
      assert.equal(result.status, 503)
      assert.equal(result.body.ok, false)
      assert.equal(result.body.available, false)
      assert.equal(result.body.started, undefined)
    }
    assert.equal(plugin.api.ctx.state.running, null)
    assert.equal(fs.existsSync(path.join(root, 'runtime')), false)
  } finally {
    removeFixture(root)
  }
})

test('legacy root launchers are never inferred as a compatible runtime pair', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sprintforge teammate '))
  try {
    fs.writeFileSync(path.join(root, 'Start-SprintForge.ps1'), 'throw "do not run"\n')
    fs.writeFileSync(path.join(root, 'Stop-SprintForge.ps1'), 'throw "do not run"\n')
    const result = await call(sfLauncher({ root }), 'POST', 'start')
    assert.equal(result.status, 503)
    assert.equal(fs.existsSync(path.join(root, 'runtime')), false)
  } finally {
    removeFixture(root)
  }
})

test('localhost and CSRF guards remain active even when runtime setup is absent', async () => {
  const plugin = sfLauncher({ root: os.tmpdir() })
  assert.equal((await call(plugin, 'POST', 'start', {
    socket: { remoteAddress: '192.0.2.1', localPort: 49876 },
  })).status, 403)
  assert.equal((await call(plugin, 'POST', 'start', {
    headers: { host: 'localhost:49876' },
  })).status, 403)
  assert.equal((await call(plugin, 'POST', 'start', {
    headers: { host: 'localhost:49876', 'x-sprintforge': 'launcher', origin: 'https://other.invalid' },
  })).status, 403)
})
