import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { FRAGMENT_SHADER, KEY_RANGE, estimateKey, keyAlpha, keySwitch, mediaSize, protectMask } from './backdropKey.js'

// Colours measured on config/avatars/prof_duke.jpg (2026-11-11)
const WALL = [195, 188, 205]
const SUIT = [64, 38, 98]
const SKIN = [190, 140, 110]
const SHIRT = [240, 240, 244]
const SHIRT_SHADE = [200, 195, 212] // grey-lavender folds of the white shirt: as close to the wall as it gets
const unit = (c) => c.map((v) => v / 255)

// A small portrait: wall all round, a head, a suit to the bottom edge, and shirt shading inside the suit.
function portrait(w = 60, h = 80, wall = WALL) {
  const data = new Uint8ClampedArray(w * h * 4)
  const put = (x, y, c) => { const i = (y * w + x) * 4; data[i] = c[0]; data[i + 1] = c[1]; data[i + 2] = c[2]; data[i + 3] = 255 }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let c = wall
      if ((x - 30) ** 2 + (y - 28) ** 2 < 12 ** 2) c = SKIN
      if (y >= 46 && x >= 8 && x < 52) c = SUIT
      if (y >= 50 && x >= 24 && x < 36) c = SHIRT
      if (y >= 56 && y < 70 && x >= 27 && x < 33) c = SHIRT_SHADE
      put(x, y, c)
    }
  }
  return { data, w, h }
}

test('the wall keys out and the person stays', () => {
  const key = unit(WALL)
  assert.equal(keyAlpha(unit(WALL), key), 0)
  assert.equal(keyAlpha(unit([193, 186, 203]), key), 0) // the wall's own gentle gradient
  for (const c of [SUIT, SKIN, SHIRT, [73, 58, 55] /* grey hair */]) assert.equal(keyAlpha(unit(c), key), 1, String(c))
  assert.ok(keyAlpha(unit(SHIRT_SHADE), key) < 0.5) // a pure colour key would punch a hole here: see protectMask
})

test('the shader uses the same thresholds as keyAlpha', () => {
  assert.match(FRAGMENT_SHADER, new RegExp(`smoothstep\\(${KEY_RANGE[0].toFixed(4)}, ${KEY_RANGE[1].toFixed(4)}`))
  assert.match(FRAGMENT_SHADER, /max\(a, texture2D\(u_protect/) // the person area is never keyed
  assert.match(FRAGMENT_SHADER, /gl_FragColor = vec4\(fg \* a, a\)/) // premultiplied, as the canvas expects
})

test('a flat wall is found; a busy, black or empty picture is left alone', () => {
  const { data, w, h } = portrait()
  const found = estimateKey(data, w, h)
  assert.equal(found.flat, true)
  found.color.forEach((v, i) => assert.ok(Math.abs(v * 255 - WALL[i]) < 1.5))

  const busy = new Uint8ClampedArray(data)
  let seed = 7
  for (let i = 0; i < busy.length; i += 4) { for (let k = 0; k < 3; k++) { seed = (seed * 1103515245 + 12345) & 0x7fffffff; busy[i + k] = seed % 256 } }
  assert.equal(estimateKey(busy, w, h).flat, false)

  const black = portrait(60, 80, [0, 0, 0])
  assert.equal(estimateKey(black.data, w, h).flat, false) // a connecting frame: never key black

  const empty = new Uint8ClampedArray(w * h * 4).map((_, i) => (i % 4 === 3 ? 255 : WALL[i % 4]))
  assert.equal(estimateKey(empty, w, h).flat, false) // no one in the picture
})

test('the person area is protected, so shirt shading keeps no holes', () => {
  const { data, w, h } = portrait()
  const mask = protectMask(data, w, h, unit(WALL), { erode: 2 })
  const at = (x, y) => mask[y * w + x]
  assert.equal(at(30, 62), 255) // shirt shading, enclosed by the suit: never keyed
  assert.equal(at(30, 28), 255) // middle of the face
  assert.equal(at(2, 2), 0) // the wall
  assert.equal(at(55, 40), 0) // wall beside the shoulders
  assert.ok(at(30, 17) < 255) // one cell inside the top of the head: left to the colour key (head sway margin)
  assert.equal(at(30, 79), 255) // the suit runs off the bottom edge and stays
})

test('ExamStage keys the live video and keeps the oval only as a fallback', async () => {
  const source = await readFile(new URL('./ExamStage.vue', import.meta.url), 'utf8')
  assert.match(source, /blended: Boolean\(background\) && !cutout && !keyed/)
  assert.match(source, /createKeyer\(video/)
  assert.match(source, /video\.sf-key-source, img\.sf-key-source \{ opacity: 0; \}/)
  // the live video and the examiner's still pictures; never the cut-out avatars' own images
  assert.match(source, /const KEYABLE = 'video, img\.still, img\.preview-still'/)
})

test('a picture is measured only once it has one', () => {
  assert.deepEqual(mediaSize(null), [0, 0])
  assert.deepEqual(mediaSize({ tagName: 'VIDEO', readyState: 1, videoWidth: 720, videoHeight: 960 }), [0, 0])
  assert.deepEqual(mediaSize({ tagName: 'VIDEO', readyState: 4, videoWidth: 720, videoHeight: 960 }), [720, 960])
  assert.deepEqual(mediaSize({ tagName: 'IMG', complete: false, naturalWidth: 720, naturalHeight: 960 }), [0, 0])
  assert.deepEqual(mediaSize({ tagName: 'IMG', complete: true, naturalWidth: 720, naturalHeight: 960 }), [720, 960])
})

test('switch 1: ?key=off on the page address turns the key off for that tab, ?key=on forces it', () => {
  const bg = { id: 'room', image_url: '/x', key: true }
  assert.equal(keySwitch({ search: '', hash: '' }, bg), true)
  assert.equal(keySwitch({ search: '?key=off', hash: '' }, bg), false)
  assert.equal(keySwitch({ search: '?exam=a&key=OFF', hash: '' }, bg), false)
  assert.equal(keySwitch({ search: '', hash: '#/student?key=off' }, bg), false)
  assert.equal(keySwitch({ search: '?key=on', hash: '' }, { ...bg, key: false }), true) // the tab overrides the station
  assert.equal(keySwitch({ search: '?key=maybe', hash: '' }, bg), true)
  assert.equal(keySwitch(null, bg), true)
})

test('switch 2: SF_BACKDROP_KEY=0 on the station reaches the page as background.key false', async () => {
  assert.equal(keySwitch({ search: '', hash: '' }, { id: 'room', key: false }), false)
  assert.equal(keySwitch({ search: '', hash: '' }, { id: 'room' }), true) // an older server without the flag
  const source = await readFile(new URL('./ExamStage.vue', import.meta.url), 'utf8')
  // when off, nothing is keyed and the stage keeps the old oval (blended) exactly as before
  assert.match(source, /const wanted = Boolean\(props\.background\) && !props\.cutout && allowed && video/)
  assert.match(source, /keySwitch\(typeof window === 'undefined' \? null : window\.location, props\.background\)/)
})
