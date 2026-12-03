// Plays a pixel avatar's move library (pixel.json) on a canvas: stepped keyframes, whole native
// pixel offsets, no smoothing. Shared by PixelAvatar.vue and docs/sprites/pixel-preview.html, so
// the preview page runs exactly the logic the student view runs.
//
// States loop: idle, talk, listen, think. play(name) runs one move once, then the state loop
// resumes. With reduced motion there are no offsets, hops, squash or jitter: frames swap only.

export const STATE_MOVES = { idle: 'idle', talk: 'talk', listen: 'listen', think: 'think' }
export const HEADROOM = 6 // native pixels above the frame, so hops never clip the head

export function createPixelPlayer({ canvas, spec, sheet, scale = 6, reduced = false, onFrame = null }) {
  const w = spec.native.w
  const h = spec.native.h
  const band = spec.squash_band || [Math.round(h * 0.6), h - 6]
  let pixel = Math.max(1, Math.floor(scale))
  let reducedMotion = Boolean(reduced)
  let state = 'idle'
  let current = null // { name, keys, loop, blinks, index, elapsed }
  let queue = []
  let raf = 0
  let last = 0
  let alive = true
  let nextBlink = 0
  let blinkUntil = 0
  let drawnKey = ''

  function resize(nextScale) {
    pixel = Math.max(1, Math.floor(nextScale || pixel))
    canvas.width = w * pixel
    canvas.height = (h + HEADROOM) * pixel
    drawnKey = ''
  }

  function move(name) {
    return spec.moves && spec.moves[name]
  }

  function start(name, loop) {
    const m = move(name)
    if (!m || !m.keys || !m.keys.length) return false
    current = { name, keys: m.keys, loop: loop ?? Boolean(m.loop), blinks: Boolean(m.blinks), index: 0, elapsed: 0 }
    return true
  }

  function base() {
    const name = STATE_MOVES[state] || 'idle'
    if (!start(name, true)) start('idle', true)
  }

  function advance() {
    while (queue.length) {
      if (start(queue.shift(), false)) return
    }
    base()
  }

  function scheduleBlink(now) {
    const [lo, hi] = reducedMotion ? [4500, 8000] : [2500, 5500]
    nextBlink = now + lo + Math.random() * (hi - lo)
  }

  function keyMs(key) {
    return reducedMotion ? Math.max(160, key.ms * 1.5) : key.ms
  }

  function frameRect(name) {
    return spec.frames[name] || spec.frames[spec.neutral || 'neutral']
  }

  // one frame, drawn at native pixel steps; sy squashes (or stretches) only the rows in the squash
  // band so the head keeps its shape and the feet stay planted
  function drawFrame(ctx, name, dx, dy, sy) {
    const r = frameRect(name)
    const top = HEADROOM + dy
    if (!sy || sy === 1) {
      ctx.drawImage(sheet, r.x, r.y, r.w, r.h, dx * pixel, top * pixel, r.w * pixel, r.h * pixel)
      return
    }
    const [b0, b1] = band
    const length = b1 - b0
    const out = Math.max(1, Math.round(length * sy))
    const shift = length - out // rows the top part moves down by
    ctx.drawImage(sheet, r.x, r.y + b1, r.w, r.h - b1, dx * pixel, (top + b1) * pixel, r.w * pixel, (r.h - b1) * pixel)
    for (let i = 0; i < out; i++) {
      const src = b0 + Math.min(length - 1, Math.floor((i * length) / out))
      ctx.drawImage(sheet, r.x, r.y + src, r.w, 1, dx * pixel, (top + b0 + shift + i) * pixel, r.w * pixel, pixel)
    }
    ctx.drawImage(sheet, r.x, r.y, r.w, b0, dx * pixel, (top + shift) * pixel, r.w * pixel, b0 * pixel)
  }

  function render(now) {
    const key = current.keys[Math.min(current.index, current.keys.length - 1)]
    let frame = key.frame
    if (now < blinkUntil && frameRect(frame).blink) frame = frameRect(frame).blink
    const dx = reducedMotion ? 0 : key.dx || 0
    const dy = reducedMotion ? 0 : key.dy || 0
    const sy = reducedMotion ? 1 : key.sy || 1
    const token = `${frame}|${dx}|${dy}|${sy}|${pixel}`
    if (token === drawnKey) return
    drawnKey = token
    const ctx = canvas.getContext('2d')
    ctx.imageSmoothingEnabled = false
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    if (spec.shadow && spec.frames[spec.shadow]) drawFrame(ctx, spec.shadow, 0, 0, 1) // the ground shadow never hops
    drawFrame(ctx, frame, dx, dy, sy)
    canvas.dataset.frame = frame
    canvas.dataset.move = current.name
    if (onFrame) onFrame({ move: current.name, frame, dx, dy, sy })
  }

  function tick(now) {
    if (!alive) return
    raf = requestAnimationFrame(tick)
    const dt = Math.min(250, now - (last || now))
    last = now
    if (!current) advance()
    if (current.loop && current.blinks && now >= nextBlink && !queue.length) {
      scheduleBlink(now)
      blinkUntil = now + 130
    }
    current.elapsed += dt
    let key = current.keys[current.index]
    while (current.elapsed >= keyMs(key)) {
      current.elapsed -= keyMs(key)
      current.index += 1
      if (current.index >= current.keys.length) {
        if (current.loop && !queue.length) current.index = 0
        else {
          advance()
          current.elapsed = 0
        }
      }
      key = current.keys[current.index]
    }
    render(now)
  }

  resize(pixel)
  scheduleBlink(performance.now())
  base()
  raf = requestAnimationFrame(tick)

  return {
    // run one move once, then go back to the current state's loop
    play(name) {
      if (!move(name) || STATE_MOVES[name] === name && move(name).loop && name === STATE_MOVES[state]) return
      queue = [name]
      if (current && current.loop) advance() // interrupt a loop straight away; a one-shot finishes first
    },
    setState(next) {
      if (next === state) return
      state = next
      if (current && current.loop && !queue.length) base() // a one-shot in progress finishes, then this state
    },
    setReduced(value) {
      reducedMotion = Boolean(value)
      drawnKey = ''
    },
    resize,
    current: () => (current ? { move: current.name, index: current.index } : null),
    destroy() {
      alive = false
      cancelAnimationFrame(raf)
    }
  }
}

export function fitScale(boxWidth, boxHeight, spec) {
  // the largest whole-number scale that fits the box
  return Math.max(1, Math.floor(Math.min(boxWidth / spec.native.w, boxHeight / (spec.native.h + HEADROOM))))
}
