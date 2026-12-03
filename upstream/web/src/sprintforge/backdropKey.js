// Keys a flat studio wall out of the live examiner's video, so an exam background shows around the person
// instead of a faded oval of his own wall (2026-11-11, owner: "the professor just a bad overlay over whatever
// background is chosen"). Professor Duke's loop is shot on one flat lavender wall that never moves (the idle
// loop warps only the person), so a colour key in the browser is enough: no GPU on the server, no extra model.
//
// How it works, per examiner video:
// 1. estimateKey: the wall colour is the median of the top rows and the upper side columns. If those pixels are
//    not one flat colour (a custom photo on a busy background, or a black frame while connecting), nothing is
//    keyed and the stage keeps its old soft oval.
// 2. protectMask (once, on a quarter-size frame): everything the wall cannot reach from the top and sides is the
//    person. That area, pulled in by 12 px so the head can still sway, is never keyed, so a white shirt with
//    lavender-grey shading does not get holes.
// 3. A WebGL shader keys every frame: a soft alpha from the distance to the wall colour in YCbCr, a one-pixel
//    choke so no light rim is left round the hair, and the wall colour taken back out of the edge pixels.
// The pure functions below run in node tests; createKeyer is the browser glue.

export const KEY_RANGE = [0.035, 0.09] // chroma-weighted distance: fully wall below, fully person above
const CHROMA_WEIGHT = 2.0 // Cb and Cr count double: the wall and a white shirt differ more in tint than in light
const LUMA_WEIGHT = 0.6
const FRAME_MS = 1000 / 30 - 2 // the stream is 25 fps
export const GRID = 4 // the protect mask is built on a frame this many times smaller
export const PROTECT_ERODE = 3 // cells (12 px at GRID 4): more than the idle loop moves the head
const SEED_ROWS = 0.75 // the wall is reached from the top and from the sides above the shoulders

/**
 * Whether this page may key the examiner's wall out. Two off switches, so a bad key on the real stream can be
 * turned off during a recording without a rollback:
 * - the page address: ?key=off turns it off for that browser tab, ?key=on forces it on (also after a hash,
 *   as in #/student?key=off);
 * - the station: SF_BACKDROP_KEY=0 in ~/sprintforge/env makes the server send background.key === false.
 * The address wins over the station. Anything else leaves the key on.
 */
export function keySwitch(location, background) {
  const read = (text) => {
    const at = String(text || '').indexOf('?')
    return at < 0 ? null : new URLSearchParams(String(text).slice(at + 1)).get('key')
  }
  const asked = location ? (read(location.search) ?? read(location.hash)) : null
  const value = String(asked ?? '').trim().toLowerCase()
  if (['off', '0', 'false', 'no'].includes(value)) return false
  if (['on', '1', 'true', 'yes'].includes(value)) return true
  return !(background && background.key === false)
}

export function ycc(r, g, b) {
  const y = 0.299 * r + 0.587 * g + 0.114 * b
  return [y, (b - y) * 0.564, (r - y) * 0.713]
}

export function keyDistance(rgb, key) {
  const a = ycc(rgb[0], rgb[1], rgb[2])
  const k = ycc(key[0], key[1], key[2])
  const cb = (a[1] - k[1]) * CHROMA_WEIGHT
  const cr = (a[2] - k[2]) * CHROMA_WEIGHT
  const y = (a[0] - k[0]) * LUMA_WEIGHT
  return Math.sqrt(cb * cb + cr * cr + y * y)
}

function smoothstep(lo, hi, x) {
  const t = Math.min(Math.max((x - lo) / (hi - lo), 0), 1)
  return t * t * (3 - 2 * t)
}

/** Opacity of one pixel (rgb 0..1) against the wall colour: 0 is wall, 1 is person. Same maths as the shader. */
export function keyAlpha(rgb, key, range = KEY_RANGE) {
  return smoothstep(range[0], range[1], keyDistance(rgb, key))
}

function median(values) {
  const sorted = Float64Array.from(values).sort()
  return sorted.length ? sorted[sorted.length >> 1] : 0
}

/**
 * The wall colour of an RGBA frame (Uint8ClampedArray, w x h), or flat: false when there is no flat wall.
 * Returns { color: [r, g, b] in 0..1, flat, spread }.
 */
export function estimateKey(data, w, h) {
  const rows = Math.max(1, Math.round(h * 0.06))
  const cols = Math.max(1, Math.round(w * 0.04))
  const r = [], g = [], b = []
  const take = (x, y) => { const i = (y * w + x) * 4; r.push(data[i] / 255); g.push(data[i + 1] / 255); b.push(data[i + 2] / 255) }
  for (let y = 0; y < rows; y++) for (let x = 0; x < w; x++) take(x, y)
  for (let y = rows; y < Math.round(h * 0.7); y++) {
    for (let x = 0; x < cols; x++) take(x, y)
    for (let x = w - cols; x < w; x++) take(x, y)
  }
  const color = [median(r), median(g), median(b)]
  let near = 0
  const devs = []
  for (let i = 0; i < r.length; i++) {
    const d = Math.max(Math.abs(r[i] - color[0]), Math.abs(g[i] - color[1]), Math.abs(b[i] - color[2]))
    devs.push(d)
    if (d <= 0.06) near++
  }
  const spread = devs.length ? Float64Array.from(devs).sort()[Math.floor(devs.length * 0.9)] : 1
  const luma = ycc(color[0], color[1], color[2])[0]
  let person = 0
  for (let i = 0; i < w * h; i++) {
    const p = [data[i * 4] / 255, data[i * 4 + 1] / 255, data[i * 4 + 2] / 255]
    if (keyAlpha(p, color) > 0.5) person++
  }
  const flat = r.length > 0 && near / r.length >= 0.85 && spread <= 0.08 &&
    luma >= 0.15 && luma <= 0.97 && person / (w * h) >= 0.15 && person / (w * h) <= 0.9
  return { color, flat, spread }
}

/**
 * Where the shader must never key (0..255 per pixel of the small w x h frame): the person, found as everything
 * the wall cannot reach from the top edge and the upper side edges, pulled in by `erode` cells and softened.
 */
export function protectMask(data, w, h, key, { erode = PROTECT_ERODE, seedRows = SEED_ROWS } = {}) {
  const n = w * h
  const wall = new Uint8Array(n) // 1: wall reachable from the edge
  const open = new Uint8Array(n)
  for (let i = 0; i < n; i++) {
    open[i] = keyAlpha([data[i * 4] / 255, data[i * 4 + 1] / 255, data[i * 4 + 2] / 255], key) < 0.5 ? 1 : 0
  }
  const stack = []
  const seed = (x, y) => { const i = y * w + x; if (open[i] && !wall[i]) { wall[i] = 1; stack.push(i) } }
  for (let x = 0; x < w; x++) seed(x, 0)
  for (let y = 0; y < Math.round(h * seedRows); y++) { seed(0, y); seed(w - 1, y) }
  while (stack.length) {
    const i = stack.pop()
    const x = i % w, y = (i - x) / w
    if (x > 0) seed(x - 1, y)
    if (x < w - 1) seed(x + 1, y)
    if (y > 0) seed(x, y - 1)
    if (y < h - 1) seed(x, y + 1)
  }
  // person = not wall; erode with a square window (separable minimum), edges count as person
  let person = new Uint8Array(n)
  for (let i = 0; i < n; i++) person[i] = wall[i] ? 0 : 1
  const pass = (src, horizontal) => {
    const out = new Uint8Array(n)
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        let v = 1
        for (let d = -erode; d <= erode && v; d++) {
          const xx = horizontal ? x + d : x, yy = horizontal ? y : y + d
          if (xx < 0 || yy < 0 || xx >= w || yy >= h) continue
          v = src[yy * w + xx]
        }
        out[y * w + x] = v
      }
    }
    return out
  }
  if (erode > 0) person = pass(pass(person, true), false)
  // soften with one 3 x 3 box blur so the protected area has no stair-step edge
  const out = new Uint8Array(n)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let sum = 0, count = 0
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const xx = x + dx, yy = y + dy
          if (xx < 0 || yy < 0 || xx >= w || yy >= h) continue
          sum += person[yy * w + xx]; count++
        }
      }
      out[y * w + x] = Math.round((255 * sum) / count)
    }
  }
  return out
}

export const FRAGMENT_SHADER = `
precision mediump float;
uniform sampler2D u_video;
uniform sampler2D u_protect;
uniform vec3 u_key;
uniform vec2 u_texel;
varying vec2 v_uv;
vec3 ycc(vec3 c) { float y = dot(c, vec3(0.299, 0.587, 0.114)); return vec3(y, (c.b - y) * 0.564, (c.r - y) * 0.713); }
float keyed(vec2 uv) {
  vec3 d = ycc(texture2D(u_video, uv).rgb) - ycc(u_key);
  vec3 w = vec3(d.x * ${LUMA_WEIGHT.toFixed(3)}, d.y * ${CHROMA_WEIGHT.toFixed(3)}, d.z * ${CHROMA_WEIGHT.toFixed(3)});
  return smoothstep(${KEY_RANGE[0].toFixed(4)}, ${KEY_RANGE[1].toFixed(4)}, length(w));
}
void main() {
  vec3 c = texture2D(u_video, v_uv).rgb;
  float a = keyed(v_uv);
  a = min(a, min(keyed(v_uv + vec2(u_texel.x, 0.0)), keyed(v_uv - vec2(u_texel.x, 0.0))));
  a = min(a, min(keyed(v_uv + vec2(0.0, u_texel.y)), keyed(v_uv - vec2(0.0, u_texel.y))));
  a = max(a, texture2D(u_protect, v_uv).r);
  float aa = max(a, 0.05);
  vec3 fg = clamp((c - (1.0 - aa) * u_key) / aa, 0.0, 1.0);
  fg = mix(fg, c, step(0.999, a));
  gl_FragColor = vec4(fg * a, a);
}`

const VERTEX_SHADER = `
attribute vec2 p;
varying vec2 v_uv;
void main() { v_uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5); gl_Position = vec4(p, 0.0, 1.0); }`

function compile(gl, type, source) {
  const shader = gl.createShader(type)
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) || 'shader did not compile')
  return shader
}

function texture(gl, unit) {
  const t = gl.createTexture()
  gl.activeTexture(gl.TEXTURE0 + unit)
  gl.bindTexture(gl.TEXTURE_2D, t)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
  return t
}

/** Pixel size of a <video> or <img> (0 x 0 until it has a picture). */
export function mediaSize(el) {
  if (!el) return [0, 0]
  if (el.tagName === 'IMG') return el.complete ? [el.naturalWidth || 0, el.naturalHeight || 0] : [0, 0]
  return el.readyState >= 2 ? [el.videoWidth || 0, el.videoHeight || 0] : [0, 0]
}

/**
 * Draws `video` (a <video>, or an <img> such as the examiner's still) keyed onto a canvas placed right after it
 * (same box, same CSS motion, copied every frame). A still is uploaded again only when its picture changes.
 * onReady() runs once the wall is found and the first keyed frame is drawn; onGiveUp() when there is no flat
 * wall or WebGL is missing, so the caller keeps its old look. Returns { stop() }.
 */
export function createKeyer(video, { onReady = () => {}, onGiveUp = () => {}, tries = 20 } = {}) {
  let stopped = false
  let raf = 0
  let timer = 0
  let canvas = null
  let gl = null
  let size = ''
  let pending = null // a new protect mask, uploaded with the next frame
  const giveUp = (why) => { if (!stopped) { stop(); onGiveUp(why) } }

  const still = video.tagName === 'IMG'
  let uploaded = '' // the still picture now in the texture
  let lastDraw = -1e9
  let resized = false

  function sample() {
    const [vw, vh] = mediaSize(video)
    const w = Math.max(8, Math.round(vw / GRID))
    const h = Math.max(8, Math.round(vh / GRID))
    const probe = document.createElement('canvas')
    probe.width = w
    probe.height = h
    const ctx = probe.getContext('2d', { willReadFrequently: true })
    ctx.drawImage(video, 0, 0, w, h)
    return { data: ctx.getImageData(0, 0, w, h).data, w, h }
  }

  function setup() {
    const { data, w, h } = sample()
    const key = estimateKey(data, w, h)
    if (!key.flat) return false
    const mask = protectMask(data, w, h, key.color)
    if (!canvas) {
      canvas = document.createElement('canvas')
      canvas.className = 'sf-key-canvas'
      canvas.setAttribute('aria-hidden', 'true')
      // no software WebGL: keying every frame on the CPU would starve a laptop without a graphics chip
      gl = canvas.getContext('webgl', { premultipliedAlpha: true, alpha: true, antialias: false, failIfMajorPerformanceCaveat: true })
      if (!gl) { canvas = null; throw new Error('WebGL is not available') }
      const program = gl.createProgram()
      gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX_SHADER))
      gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER))
      gl.linkProgram(program)
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error('shader did not link')
      gl.useProgram(program)
      const buffer = gl.createBuffer()
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW)
      const p = gl.getAttribLocation(program, 'p')
      gl.enableVertexAttribArray(p)
      gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0)
      gl.program = program
      gl.videoTex = texture(gl, 0)
      gl.protectTex = texture(gl, 1)
      gl.uniform1i(gl.getUniformLocation(program, 'u_video'), 0)
      gl.uniform1i(gl.getUniformLocation(program, 'u_protect'), 1)
      canvas.addEventListener('webglcontextlost', () => giveUp('webgl context lost'))
      video.insertAdjacentElement('afterend', canvas)
    }
    gl.uniform3f(gl.getUniformLocation(gl.program, 'u_key'), key.color[0], key.color[1], key.color[2])
    pending = { mask, w, h }
    uploaded = ''
    size = mediaSize(video).join('x')
    return true
  }

  function draw() {
    if (stopped) return
    raf = requestAnimationFrame(draw)
    const [vw, vh] = mediaSize(video)
    if (!vw || !vh) return
    if (`${vw}x${vh}` !== size || (still && uploaded && uploaded !== video.currentSrc)) { // a new stream size or picture: find the wall again
      let ok = false
      try { ok = setup() } catch (err) { ok = false }
      if (!ok) { giveUp('no flat wall behind the examiner'); return }
    }
    if (canvas.width !== vw || canvas.height !== vh) {
      canvas.width = vw
      canvas.height = vh
      gl.viewport(0, 0, canvas.width, canvas.height)
      gl.uniform2f(gl.getUniformLocation(gl.program, 'u_texel'), 1 / canvas.width, 1 / canvas.height)
      resized = true
    }
    // the video keeps its sway, breathing and drift animations while hidden; the canvas copies them
    const style = getComputedStyle(video)
    canvas.style.transform = style.transform
    canvas.style.rotate = style.rotate
    canvas.style.scale = style.scale
    canvas.style.translate = style.translate
    canvas.style.transformOrigin = style.transformOrigin
    // the GL work runs at the video's own rate (at most 30 times a second), and for a still only when it changes
    const now = performance.now()
    const changed = still ? uploaded !== video.currentSrc : now - lastDraw >= FRAME_MS
    if (!changed && !pending && !resized) return
    lastDraw = now
    resized = false
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, gl.videoTex)
    if (!still || uploaded !== video.currentSrc) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, video)
      uploaded = still ? video.currentSrc : ''
    }
    if (pending) {
      gl.activeTexture(gl.TEXTURE1)
      gl.bindTexture(gl.TEXTURE_2D, gl.protectTex)
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, pending.w, pending.h, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, pending.mask)
      gl.activeTexture(gl.TEXTURE0)
      pending = null
    }
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
    if (!video.classList.contains('sf-key-source')) {
      video.classList.add('sf-key-source')
      onReady()
    }
  }

  function attempt(left) {
    if (stopped) return
    try {
      if (mediaSize(video)[0] && setup()) { draw(); return }
    } catch (err) {
      giveUp(String(err && err.message || err))
      return
    }
    if (left <= 0) giveUp('no flat wall behind the examiner')
    else timer = setTimeout(() => attempt(left - 1), 500)
  }

  function stop() {
    stopped = true
    cancelAnimationFrame(raf)
    clearTimeout(timer)
    video.classList.remove('sf-key-source')
    if (canvas) {
      const lose = gl && gl.getExtension('WEBGL_lose_context')
      canvas.remove()
      if (lose) lose.loseContext()
    }
    canvas = null
    gl = null
  }

  attempt(tries)
  return { stop }
}
