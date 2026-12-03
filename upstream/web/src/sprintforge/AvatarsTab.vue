<!--
  AvatarsTab.vue: the professor's Avatars tab, used by ProfessorView.vue.
  The card grid lists every avatar from api.avatars (GET /gw/catalog/avatars in Live), polled every 2.5 s while
  one is building. Ready pixel and sprite avatars animate in PixelAvatar.vue and SpriteAvatar.vue (compact).
  Custom pixel avatars also get Adjust the pixel character (style, hair, glasses, pants and colors, then Rebuild
  with api.buildAvatar) and What should change? (api.avatarFeedback: the local model turns plain English into
  rebuild settings). The hair and pants choices must match PIXEL_HAIR and PIXEL_CHOICES in controller/catalog.py.
  The 3-step wizard (Create an avatar, Create a pixel avatar): consent and name, a webcam snapshot or a photo
  upload, then a 30 s voice script recording and a stand-in voice (api.voices). Create runs api.createAvatar,
  api.uploadAvatarPart (the photo, then the voice) and api.buildAvatar. Nothing is captured before consent; the
  photo and voice go to the gateway.
  Demo mode: the wizard can be walked through, but every build action needs Live mode.
-->
<template>
  <section class="avatars">
    <div class="sf-card pad">
      <div class="head">
        <div>
          <h2>Avatars</h2>
          <p class="sf-muted small">Pick one in Setup. Presets come with the prototype; {{ boxBuild ? 'your own avatars are stored on the class server, where other professors can pick them too.' : 'your own avatars stay on this computer.' }}</p>
        </div>
        <div v-if="!wizard" class="create-actions">
          <button class="sf-btn primary" @click="openWizard('lipsync')">{{ boxBuild ? 'Create a drawn avatar' : 'Create an avatar' }}</button>
          <button class="sf-btn" @click="openWizard('pixel')">Create a pixel avatar</button>
        </div>
      </div>
      <p v-if="deleteError" class="error" role="alert">{{ deleteError }}</p>
      <div class="grid">
        <div v-for="a in avatars" :key="a.id" class="card">
          <div class="pic">
            <!-- sprite avatars preview their idle loop with blinks -->
            <!-- pixel avatars show their animated idle -->
            <PixelAvatar
              v-if="a.render === 'pixel' && a.status === 'ready'"
              :key="a.id + ':' + (a.pixel_version || 0)"
              :avatar-id="a.id"
              :version="a.pixel_version || 0"
              compact
              :fallback-src="a.image_url"
              :label="a.name"
            />
            <SpriteAvatar
              v-else-if="a.render === 'sprite' && a.status === 'ready'"
              :key="a.id + ':' + (a.sprite_version || 0)"
              :avatar-id="a.id"
              compact
              :fallback-src="a.image_url"
              :label="a.name"
            />
            <img v-else :src="a.image_url" :alt="a.name" />
          </div>
          <div class="info">
            <p class="name">{{ a.name }}</p>
            <p class="meta">
              <span class="sf-badge" :class="a.kind === 'preset' ? 'purple' : 'gold'">{{ a.kind === 'preset' ? 'Preset' : 'Custom' }}</span>
              <span v-if="a.render === 'sprite'" class="sf-badge sprite-tag">2D sprite</span>
              <span v-if="a.render === 'pixel'" class="sf-badge sprite-tag">Pixel</span>
              <span>{{ renderLabel(a) }}</span>
            </p>
            <p class="meta">Voice: {{ voiceName(a.voice) }}<span v-if="a.pitch && a.pitch !== 1">, deepened</span></p>
            <p v-if="a.voice_clone" class="meta dim">{{ a.voice_clone }}</p>
            <p v-if="a.status && a.status !== 'ready'" class="status" :class="a.status">{{ statusLabel(a) }}</p>
            <button v-if="a.kind === 'custom'" class="sf-btn danger" :disabled="!!deleting || a.status === 'building'" @click="deleteAvatar(a)">{{ deleting === a.id ? 'Deleting…' : 'Delete avatar' }}</button>
            <!-- a professor can fix a bad guess from the photo, then rebuild -->
            <details v-if="a.render === 'pixel' && a.kind === 'custom' && a.status !== 'building'" class="tune" @toggle="primeTune(a)">
              <summary>Adjust the pixel character</summary>
              <div v-if="tune[a.id]" class="tune-grid">
                <label>Style
                  <select v-model="tune[a.id].style" class="sf-select small-select">
                    <option v-for="s in styles" :key="s.id" :value="s.id">{{ s.label }}</option>
                  </select>
                </label>
                <label>Hair
                  <select v-model="tune[a.id].hair" class="sf-select small-select">
                    <option value="">From the photo{{ a.pixel && a.pixel.hair_guess ? ` (${a.pixel.hair_guess})` : '' }}</option>
                    <option v-for="h in hairStyles" :key="h.id" :value="h.id">{{ h.label }}</option>
                  </select>
                </label>
                <label>Glasses
                  <select v-model="tune[a.id].glasses" class="sf-select small-select">
                    <option value="">From the photo{{ a.pixel && a.pixel.glasses_detected != null ? (a.pixel.glasses_detected ? ' (glasses)' : ' (none)') : '' }}</option>
                    <option value="on">Glasses</option>
                    <option value="off">No glasses</option>
                  </select>
                </label>
                <label>Pants
                  <select v-model="tune[a.id].pants_type" class="sf-select small-select">
                    <option value="">From the photo</option>
                    <option v-for="p in pantsTypes" :key="p.id" :value="p.id">{{ p.label }}</option>
                  </select>
                </label>
                <label v-for="c in colorKeys" :key="c" class="color">{{ c }}
                  <input v-model="tune[a.id].colors[c]" type="color" />
                </label>
              </div>
              <button class="sf-btn small" :disabled="busy" @click="rebuild(a)">Rebuild</button>
            </details>
            <!-- plain-English feedback: the local model turns it into rebuild settings -->
            <div v-if="a.render === 'pixel' && a.kind === 'custom' && a.status !== 'building'" class="feedback">
              <label class="feedback-label" :for="`fb-${a.id}`">What should change?</label>
              <textarea :id="`fb-${a.id}`" v-model="feedbackText[a.id]" class="sf-input feedback-box" rows="2" maxlength="600"
                        placeholder="For example: make my skin a bit lighter, shorter hair, add glasses, navy shirt"></textarea>
              <button class="sf-btn small primary" :disabled="busy || !(feedbackText[a.id] || '').trim()" @click="sendFeedback(a)">
                Rebuild from my feedback
              </button>
              <p v-if="feedbackResult[a.id]" class="meta feedback-result">{{ feedbackResult[a.id] }}</p>
            </div>
          </div>
        </div>
      </div>
      <!-- errors from the card actions (Rebuild, Rebuild from my feedback); the wizard shows its own below -->
      <p v-if="error && !wizard" class="error" role="alert">{{ error }}</p>
    </div>

    <!-- Exam backgrounds: the room behind the examiner, picked in Setup like an avatar. Uploads stay on this computer. -->
    <div class="sf-card pad">
      <div class="head">
        <div>
          <h2>Exam backgrounds</h2>
          <p class="sf-muted small">The picture behind the examiner in the student view, like a video-call background. Pick one in Setup. Presets come with the prototype; {{ boxBuild ? 'uploads are stored on the class server, where other professors can pick them too.' : 'uploads stay on this computer.' }}</p>
        </div>
        <div class="create-actions">
          <label class="sf-btn primary upload-btn" :class="{ busy: bgBusy }">
            {{ bgBusy ? 'Uploading…' : 'Upload a background' }}
            <input type="file" accept="image/*,.heic,.heif" class="sr-only" :disabled="bgBusy" @change="uploadBackground" />
          </label>
        </div>
      </div>
      <p class="sf-muted small bg-tip">Landscape pictures work best (16:9, at least 1920 by 1080). Keep the middle calm: the examiner stands there. JPEG, PNG and iPhone photos are fine.</p>
      <p v-if="bgError" class="error" role="alert">{{ bgError }}</p>
      <div class="bg-grid">
        <div v-for="b in backgrounds" :key="b.id" class="bg-item">
          <img class="bg-img" :src="b.image_url" :alt="b.name" loading="lazy" />
          <div class="bg-info">
            <p class="name">{{ b.name }}</p>
            <p class="meta"><span class="sf-badge" :class="b.kind === 'preset' ? 'purple' : 'gold'">{{ b.kind === 'preset' ? 'Preset' : 'Uploaded' }}</span></p>
            <button v-if="b.kind === 'custom'" class="sf-btn danger small" :disabled="!!bgDeleting" @click="deleteBackground(b)">{{ bgDeleting === b.id ? 'Deleting…' : 'Delete' }}</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create an avatar. Consent comes first: nothing is captured before the person agrees. -->
    <div v-if="wizard" class="sf-card pad wizard">
      <div class="head">
        <div>
          <p class="sf-eyebrow">{{ kind === 'pixel' ? 'New pixel avatar' : 'New avatar' }}, step {{ step }} of 3</p>
          <h2>{{ stepTitles[step - 1] }}</h2>
        </div>
        <button class="sf-btn small" @click="closeWizard">Cancel</button>
      </div>

      <!-- Step 1: consent and name, before any camera or microphone use -->
      <div v-if="step === 1" class="step">
        <p v-if="boxBuild && kind === 'sprite'" class="note">This box creates a drawn character from your photo. It uses the stand-in voice you choose. Live photo avatars and voice cloning are separate features.</p>
        <p v-if="demoMode" class="note">Demo mode: you can walk through these steps, but building the avatar needs Live mode. Turn Live on to build it.</p>
        <p v-if="kind === 'pixel'" class="sf-muted small">
          A pixel avatar is a retro video game character drawn from templates. Your photo only sets its skin, hair
          and shirt colors and its hair style. It plays short preset moves, like a wave, a nod or thinking, and a
          small talking shake, and needs no video rendering while a session runs.
        </p>
        <fieldset v-if="kind === 'pixel'" class="style-pick">
          <legend>Style</legend>
          <label v-for="s in styles" :key="s.id" class="style-option" :class="{ on: pixelStyle === s.id }">
            <input v-model="pixelStyle" type="radio" name="pixel-style" :value="s.id" />
            <span class="style-name">{{ s.label }}</span>
            <span class="style-note">{{ s.note }}</span>
          </label>
        </fieldset>
        <label class="sf-field"><span>Avatar name students will see</span><input v-model="name" class="sf-input" maxlength="60" placeholder="e.g. Dr. Smith" /></label>
        <label class="consent">
          <input v-model="consent" type="checkbox" />
          <span>I am the person whose photo and voice will be captured next, and I consent to them being used to create {{ kind === 'pixel' ? 'a pixel-art character that takes its colors and hair style from my photo' : 'an avatar' }} {{ boxBuild ? 'on the class server, where other professors can pick this avatar,' : 'on this computer' }} for assessment sessions.</span>
        </label>
        <p class="fine">Consent wording is a placeholder until the team's instructor consent form is approved.</p>
        <div class="bar-actions">
          <button class="sf-btn primary" :disabled="!consent || !name.trim()" @click="step = 2">Next: photo</button>
        </div>
      </div>

      <!-- Step 2: photo -->
      <div v-else-if="step === 2" class="step">
        <p v-if="kind === 'pixel'" class="note">
          The photo is not traced. It is measured for skin, hair and shirt colors and a hair style, and those are
          applied to a hand-drawn pixel character. You can adjust every guess after the build. {{ boxBuild ? 'The photo is stored on the class server.' : 'The photo stays on this computer.' }}
        </p>
        <ul class="tips">
          <li>Face the camera with a neutral expression and your mouth closed.</li>
          <li>Even light on your face, plain background, head and shoulders in frame.</li>
        </ul>
        <div class="capture">
          <div class="viewer">
            <video v-show="camOn && !photoUrl" ref="camEl" autoplay muted playsinline></video>
            <img v-if="photoUrl" :src="photoUrl" alt="Captured photo" />
            <div v-if="!camOn && !photoUrl" class="viewer-empty">No photo yet</div>
            <div v-if="camOn && !photoUrl" class="guide" aria-hidden="true"></div>
          </div>
          <div class="capture-actions">
            <button v-if="!camOn && !photoUrl" class="sf-btn" @click="startCam">Use the webcam</button>
            <button v-if="camOn && !photoUrl" class="sf-btn primary" @click="snap">Take photo</button>
            <label v-if="!camOn && !photoUrl" class="sf-btn file">
              Upload a photo
              <input type="file" accept="image/*" @change="pickPhoto" />
            </label>
            <button v-if="photoUrl" class="sf-btn" @click="retake">Retake</button>
          </div>
        </div>
        <div class="bar-actions">
          <button class="sf-btn" @click="stopCam(); step = 1">Back</button>
          <button class="sf-btn primary" :disabled="!photoBlob" @click="step = 3">Next: voice</button>
        </div>
      </div>

      <!-- Step 3: voice, then create -->
      <div v-else class="step">
        <p class="sf-muted small">Read the script at a normal pace. A voice sample needs at least {{ minSeconds }} seconds.</p>
        <p v-if="kind === 'pixel'" class="sf-muted small">The pixel character talks with whichever voice it speaks with, so it works with the stand-in voice too.</p>
        <blockquote class="script">{{ script }}</blockquote>
        <div class="rec">
          <button v-if="!recording" class="sf-btn" :class="{ primary: !voiceBlob }" @click="startRec">{{ voiceBlob ? 'Record again' : 'Start recording' }}</button>
          <button v-else class="sf-btn primary" @click="stopRec">Stop ({{ seconds }} s)</button>
          <span v-if="recording" class="live-dot">Recording</span>
          <audio v-if="voiceUrl && !recording" :src="voiceUrl" controls></audio>
        </div>
        <p v-if="voiceBlob && !recording && !skipVoice" :class="seconds < minSeconds ? 'error' : 'sf-muted'" role="status">
          {{ seconds < minSeconds ? `This sample is ${seconds} seconds. Record at least ${minSeconds} seconds, or skip the voice sample.` : `Voice sample ready (${seconds} seconds). You can create the avatar now.` }}
        </p>
        <p class="note">
          Voice cloning is a placeholder. The recording is saved {{ boxBuild ? 'on the class server' : 'on this computer' }} for when it is added; until then
          the avatar speaks with the stand-in voice you pick here.
        </p>
        <label class="sf-field stand-in">
          <span>Stand-in voice</span>
          <select v-model="standIn" class="sf-select">
            <option v-for="v in voices" :key="v" :value="v">{{ voiceName(v) }}</option>
          </select>
        </label>
        <label class="skip"><input v-model="skipVoice" type="checkbox" /> Skip the recording for now</label>
        <div class="bar-actions">
          <button class="sf-btn" :disabled="busy || recording" @click="step = 2">Back</button>
          <button class="sf-btn primary" :disabled="busy || recording || (!skipVoice && (!voiceBlob || seconds < minSeconds))" @click="create">{{ busy ? 'Creating' : kind === 'pixel' ? 'Create pixel avatar' : 'Create avatar' }}</button>
        </div>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, voiceName } from './api.js'
const boxBuild = import.meta.env.VITE_SF_BOX === '1'
import { isDemo } from './mode.js'
import SpriteAvatar from './SpriteAvatar.vue'
import PixelAvatar from './PixelAvatar.vue'

const demoMode = isDemo() // demo mode answers in the browser; building an avatar needs Live mode

// ---- state: the avatar list, the pixel choices and the wizard ----
const avatars = ref([])
const deleting = ref('')
const deleteError = ref('')
const voices = ref(['am_michael'])
const wizard = ref(false)
const kind = ref('lipsync') // lipsync | pixel
const styles = [
  { id: 'gb', label: 'Pokemon style', note: 'A 64 pixel chibi with three-tone shading and colored outlines.' },
  { id: 'tiny', label: 'Terraria style', note: 'A small 32 by 48 pixel character with two-tone shading and dark outlines.' }
]
// must match PIXEL_HAIR and PIXEL_CHOICES["pants_type"] in controller/catalog.py
const hairStyles = [
  { id: 'short', label: 'Short' }, { id: 'short_curly', label: 'Short and curly' }, { id: 'medium', label: 'Medium' },
  { id: 'long', label: 'Long' }, { id: 'curly', label: 'Curly' }, { id: 'buzz', label: 'Buzz cut' },
  { id: 'bun', label: 'Bun' }, { id: 'bald', label: 'Bald' }
]
const pantsTypes = [{ id: 'jeans', label: 'Jeans' }, { id: 'khakis', label: 'Khakis' }, { id: 'slacks', label: 'Slacks' }]
const colorKeys = ['skin', 'hair', 'shirt']
const pixelStyle = ref('gb')
const tune = ref({}) // per pixel avatar: { style, hair, glasses, colors }
const stepTitles = computed(() =>
  kind.value === 'pixel'
    ? ['Consent, name and style', 'Photo for the colors and hair', 'Record the voice script']
    : ['Consent and name', 'Take or upload a photo', 'Record the voice script']
)
const step = ref(1)
const camEl = ref(null)
const camOn = ref(false)
const photoBlob = ref(null)
const photoUrl = ref('')
const recording = ref(false)
const seconds = ref(0)
const voiceBlob = ref(null)
const voiceUrl = ref('')
const standIn = ref('am_michael')
const skipVoice = ref(false)
const name = ref('')
const consent = ref(false)
const busy = ref(false)
const error = ref('')
const feedbackText = ref({}) // per pixel avatar: what the professor typed
const feedbackResult = ref({}) // per pixel avatar: what the model understood

// ---- card action: What should change? (plain-English feedback, rebuilt by the gateway) ----
async function sendFeedback(a) {
  busy.value = true
  error.value = ''
  try {
    const r = await api.avatarFeedback(a.id, feedbackText.value[a.id] || '')
    const skipped = r.cannot_do && r.cannot_do.length ? ` Not possible yet: ${r.cannot_do.join(', ')}.` : ''
    feedbackResult.value = { ...feedbackResult.value, [a.id]: (r.rebuilding ? `${r.summary} Rebuilding now.` : r.summary) + skipped }
    if (r.rebuilding) {
      feedbackText.value = { ...feedbackText.value, [a.id]: '' }
      delete tune.value[a.id]
    }
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
// ---- wizard constants: the voice script, and the camera, recorder, timer and poll handles ----
const minSeconds = 5
const script =
  "Hello, and welcome to your oral exam. I'll ask you a few questions about the course, one at a time. " +
  "Take your time, think out loud, and answer as fully as you can. If you'd like me to repeat or rephrase a question, just ask. " +
  "There are no trick questions here. I'm interested in how you reason, not only in the final answer. " +
  'A clear example often says more than a long definition. When you are ready, we will begin with the first question.'
let camStream = null
let recorder = null
let chunks = []
let timer = null
let poll = null

// ---- card labels and the Adjust the pixel character rebuild ----
const renderLabel = (a) =>
  a.render === 'pixel'
    ? a.kind === 'preset' ? 'Pixel art, animated' : 'Pixel art from a photo'
    : a.render === 'sprite'
      ? a.kind === 'preset' ? 'Drawn sprite, animated' : 'Sprite drawn from a photo'
      : a.render === 'lipsync' ? 'Lip-sync from a photo' : a.render === 'puppet' ? 'Talking animation, jaw moves with the voice' : 'Animated image'
const statusLabel = (a) => ({ draft: 'Not built yet', building: a.render === 'pixel' ? 'Drawing the pixel character, this takes under a minute' : a.render === 'sprite' ? 'Drawing the sprite, this takes under a minute' : 'Building the avatar, this takes a minute', failed: `Build failed: ${a.error || 'unknown error'}` }[a.status] || a.status)

function primeTune(a) {
  if (tune.value[a.id]) return
  const p = a.pixel || {}
  const opts = a.pixel_options || {}
  const colors = { skin: '#e8b48c', hair: '#56382a', shirt: '#3c60a8', ...(p.colors || {}), ...(opts.colors || {}) }
  tune.value = {
    ...tune.value,
    // an empty choice means "follow the photo"; only choices the professor made are saved as overrides
    [a.id]: { style: opts.style || p.style || 'gb', hair: opts.hair || '', glasses: opts.glasses || '', pants_type: opts.pants_type || '', colors, initial: { ...colors } }
  }
}

async function rebuild(a) {
  const t = tune.value[a.id]
  if (!t) return
  busy.value = true
  error.value = ''
  try {
    // a color goes in as an override only when the professor actually changed that picker; the
    // placeholder defaults shown before a first successful build must never be saved as choices
    const colors = {}
    for (const key of colorKeys) if (t.colors[key] && t.colors[key].toLowerCase() !== (t.initial[key] || '').toLowerCase()) colors[key] = t.colors[key]
    const keep = (a.pixel_options && a.pixel_options.colors) || {}
    for (const key of colorKeys) if (!(key in colors) && keep[key] && t.colors[key] === t.initial[key] && a.status === 'ready') colors[key] = keep[key]
    await api.buildAvatar(a.id, { style: t.style, hair: t.hair || 'auto', glasses: t.glasses || 'auto', pants_type: t.pants_type || 'auto', colors })
    delete tune.value[a.id]
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function deleteAvatar(avatar) {
  if (!window.confirm(`Delete “${avatar.name}” and its saved photo, voice sample, and generated avatar files?`)) return
  deleting.value = avatar.id
  deleteError.value = ''
  try {
    await api.deleteAvatar(avatar.id)
    delete tune.value[avatar.id]
    delete feedbackText.value[avatar.id]
    delete feedbackResult.value[avatar.id]
    await load()
  } catch (e) { deleteError.value = e.message }
  finally { deleting.value = '' }
}

// ---- exam backgrounds
const backgrounds = ref([])
const bgBusy = ref(false)
const bgError = ref('')
const bgDeleting = ref('')

async function loadBackgrounds() {
  try { backgrounds.value = (await api.backgrounds()).backgrounds } catch (e) { bgError.value = e.message }
}

async function uploadBackground(event) {
  const file = event.target.files && event.target.files[0]
  event.target.value = '' // the same file can be picked again later
  if (!file) return
  bgBusy.value = true
  bgError.value = ''
  try {
    const name = file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim() || 'My background'
    await api.uploadBackground(name, file)
    await loadBackgrounds()
  } catch (e) { bgError.value = e.message }
  finally { bgBusy.value = false }
}

async function deleteBackground(b) {
  if (!window.confirm(`Delete the background “${b.name}”? An exam using it switches to the plain stage.`)) return
  bgDeleting.value = b.id
  bgError.value = ''
  try {
    await api.deleteBackground(b.id)
    await loadBackgrounds()
  } catch (e) { bgError.value = e.message }
  finally { bgDeleting.value = '' }
}

// ---- loading the list (polled every 2.5 s while any avatar is building) ----
async function load() {
  avatars.value = (await api.avatars()).avatars
  if (avatars.value.some((a) => a.status === 'building')) schedulePoll()
}

function schedulePoll() {
  clearTimeout(poll)
  poll = setTimeout(load, 2500)
}

// ---- the wizard: open, photo (webcam or upload), voice recording, create, close ----
function openWizard(which = 'lipsync') {
  kind.value = which === 'pixel' ? 'pixel' : boxBuild ? 'sprite' : 'lipsync'
  pixelStyle.value = 'gb'
  wizard.value = true
  step.value = 1
  error.value = ''
  api.voices().then((v) => (voices.value = v.voices)).catch(() => {})
}

function stopCam() {
  if (camStream) camStream.getTracks().forEach((t) => t.stop())
  camStream = null
  camOn.value = false
}

async function startCam() {
  error.value = ''
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } } })
    camOn.value = true
    await new Promise((r) => setTimeout(r, 50))
    camEl.value.srcObject = camStream
  } catch {
    error.value = 'The webcam is not available. Allow camera access, or upload a photo instead.'
  }
}

function snap() {
  const video = camEl.value
  const canvas = document.createElement('canvas')
  canvas.width = video.videoWidth
  canvas.height = video.videoHeight
  canvas.getContext('2d').drawImage(video, 0, 0)
  canvas.toBlob((blob) => {
    photoBlob.value = blob
    photoUrl.value = URL.createObjectURL(blob)
    stopCam()
  }, 'image/jpeg', 0.92)
}

function pickPhoto(event) {
  const file = event.target.files && event.target.files[0]
  if (!file) return
  photoBlob.value = file
  photoUrl.value = URL.createObjectURL(file)
}

function retake() {
  if (photoUrl.value) URL.revokeObjectURL(photoUrl.value)
  photoBlob.value = null
  photoUrl.value = ''
}

async function startRec() {
  error.value = ''
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    chunks = []
    recorder = new MediaRecorder(stream)
    recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data)
    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop())
      voiceBlob.value = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' })
      if (voiceUrl.value) URL.revokeObjectURL(voiceUrl.value)
      voiceUrl.value = URL.createObjectURL(voiceBlob.value)
    }
    recorder.start()
    recording.value = true
    seconds.value = 0
    timer = setInterval(() => (seconds.value += 1), 1000)
  } catch {
    error.value = 'The microphone is not available. Allow microphone access, or skip the recording for now.'
  }
}

function stopRec() {
  clearInterval(timer)
  recording.value = false
  if (recorder && recorder.state !== 'inactive') recorder.stop()
}

async function create() {
  busy.value = true
  error.value = ''
  try {
    const avatar = await api.createAvatar({ name: name.value.trim(), voice: standIn.value, consent: consent.value, kind: kind.value, style: pixelStyle.value })
    await api.uploadAvatarPart(avatar.id, 'photo', photoBlob.value)
    if (voiceBlob.value && !skipVoice.value) await api.uploadAvatarPart(avatar.id, 'voice', voiceBlob.value)
    await api.buildAvatar(avatar.id)
    closeWizard()
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function closeWizard() {
  stopCam()
  stopRec()
  retake()
  if (voiceUrl.value) URL.revokeObjectURL(voiceUrl.value)
  voiceBlob.value = null
  voiceUrl.value = ''
  name.value = ''
  consent.value = false
  skipVoice.value = false
  // a camera, microphone or build error belongs to the wizard and closes with it
  error.value = ''
  wizard.value = false
}

onMounted(() => { load(); loadBackgrounds() })
onBeforeUnmount(() => {
  clearTimeout(poll)
  stopCam()
  stopRec()
})
</script>

<style scoped>
.avatars { display: grid; gap: var(--sf-space-lg); }
/* exam backgrounds: wide thumbnails in the same card language as the avatars */
.upload-btn { position: relative; cursor: pointer; }
.upload-btn.busy { opacity: 0.7; pointer-events: none; }
.bg-tip { margin: calc(-1 * var(--sf-space-sm)) 0 var(--sf-space-md); }
.bg-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: var(--sf-space-md); }
.bg-item { display: grid; gap: var(--sf-space-xs); padding: var(--sf-space-sm); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius); background: var(--sf-surface); min-width: 0; }
.bg-img { width: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; border-radius: var(--sf-radius-sm); background: var(--sf-stage); }
.bg-info { display: grid; gap: var(--sf-space-2xs); justify-items: start; }
.pad { padding: var(--sf-space-lg); }
.head { display: flex; justify-content: space-between; align-items: flex-end; gap: var(--sf-space-md); flex-wrap: wrap; margin-bottom: var(--sf-space-lg); }
.head > div { min-width: 0; }
h2 { margin: 0 0 var(--sf-space-2xs); }
.small { font-size: var(--sf-fs-sm); margin: 0; line-height: 1.55; }
/* the avatars are laid like a coursed wall: blocks share their hairline joints instead of floating as cards */
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 270px), 1fr));
  gap: 0;
  border-top: var(--sf-rule) solid var(--sf-line);
  border-left: var(--sf-rule) solid var(--sf-line);
}
.card {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  gap: var(--sf-space-sm);
  align-content: start;
  padding: var(--sf-space-md);
  border-right: var(--sf-rule) solid var(--sf-line);
  border-bottom: var(--sf-rule) solid var(--sf-line);
  background: var(--sf-surface);
  min-width: 0;
  --pic: 96px;
}
/* adjustments and feedback hang under the picture so they get the block's full width */
.info > .tune, .info > .feedback { margin-left: calc(-1 * (var(--pic) + var(--sf-space-sm))); }
/* a flat stone panel behind every avatar */
.pic { width: 96px; aspect-ratio: 3 / 4; border-radius: var(--sf-radius-sm); overflow: hidden; background: var(--sf-stage); border: var(--sf-rule) solid var(--sf-line); }
.create-actions { display: flex; gap: var(--sf-space-xs); flex-wrap: wrap; justify-content: flex-end; }
.sprite-tag { background: var(--sf-surface-2); color: var(--sf-text); border-color: var(--sf-line-strong); }
.pic img { width: 100%; height: 100%; aspect-ratio: 3 / 4; object-fit: cover; background: var(--sf-stage); display: block; }
.info { display: grid; gap: var(--sf-space-2xs); align-content: start; min-width: 0; }
.name { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); font-weight: 700; line-height: 1.25; overflow-wrap: anywhere; }
.meta { margin: 0; display: block; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.meta:has(.sf-badge) { display: flex; flex-wrap: wrap; gap: var(--sf-space-2xs) var(--sf-space-xs); align-items: center; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.dim { color: var(--sf-text-3); font-size: var(--sf-fs-label); }
.status { margin: var(--sf-space-2xs) 0 0; font-size: var(--sf-fs-sm); font-weight: 600; color: var(--sf-note); }
.status.failed { color: var(--sf-brick); }
/* adjustments and feedback sit under a hairline inside the block */
.tune { margin-top: var(--sf-space-xs); padding-top: var(--sf-space-xs); border-top: var(--sf-rule) solid var(--sf-line); font-size: var(--sf-fs-sm); color: var(--sf-text-2); }
.tune summary { cursor: pointer; font-weight: 600; }
.tune summary:hover { color: var(--sf-accent-text); }
.tune-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--sf-space-xs); margin: var(--sf-space-xs) 0; }
.tune-grid label { display: grid; gap: 3px; text-transform: capitalize; min-width: 0; }
.tune-grid .color input { width: 100%; height: 30px; padding: 2px; border: var(--sf-rule) solid var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-field); cursor: pointer; }
.small-select { min-height: 30px; padding: 2px var(--sf-space-xs); font-size: var(--sf-fs-sm); }
.feedback { display: grid; gap: var(--sf-space-xs); margin-top: var(--sf-space-xs); padding-top: var(--sf-space-sm); border-top: var(--sf-rule) solid var(--sf-line); }
.feedback-label { font-size: var(--sf-fs-sm); font-weight: 650; color: var(--sf-text); }
.feedback-box { width: 100%; min-height: 64px; resize: vertical; font-size: var(--sf-fs-sm); line-height: 1.5; }
.feedback .sf-btn { justify-self: start; }
.feedback-result { margin: 0; padding: var(--sf-space-xs) var(--sf-space-sm); background: var(--sf-surface-2); border-radius: var(--sf-radius-sm); }
/* the wizard */
.wizard { animation: sf-rise var(--sf-dur-slow) var(--sf-ease-out); }
.wizard .head { padding-bottom: var(--sf-space-md); border-bottom: var(--sf-rule) solid var(--sf-line); }
.wizard .step { display: grid; gap: var(--sf-space-md); }
.tips { margin: 0; padding-left: var(--sf-space-lg); color: var(--sf-text-2); }
.tips li { margin: var(--sf-space-2xs) 0; }
.capture { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--sf-space-md); align-items: start; }
.viewer { position: relative; aspect-ratio: 16 / 10; max-height: 360px; border-radius: var(--sf-radius); overflow: hidden; background: var(--sf-stage); border: var(--sf-rule) solid var(--sf-line-strong); display: grid; place-items: center; }
.viewer video, .viewer img { width: 100%; height: 100%; object-fit: contain; }
.viewer-empty { color: var(--sf-text-3); font-weight: 600; }
.guide { position: absolute; width: 34%; aspect-ratio: 3 / 4; border: 2px dashed var(--sf-gold); border-radius: 50%; }
.capture-actions { display: grid; gap: var(--sf-space-xs); }
.file { position: relative; }
.file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
/* the voice script is a passage to read aloud: serif, framed by two rules */
.script { margin: 0; padding: var(--sf-space-md) 0; border-top: var(--sf-rule) solid var(--sf-line-strong); border-bottom: var(--sf-rule) solid var(--sf-line-strong); font-family: var(--sf-font-display); font-size: var(--sf-fs-h3); line-height: 1.65; max-width: 68ch; }
.rec { display: flex; align-items: center; gap: var(--sf-space-sm); flex-wrap: wrap; }
.rec audio { max-width: 100%; }
.live-dot { color: var(--sf-brick); font-weight: 700; font-size: var(--sf-fs-sm); }
.live-dot::before { content: ""; display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 1px; background: var(--sf-brick); animation: blink 1s var(--sf-ease-in-out) infinite; }
@keyframes blink { 50% { opacity: 0.3; } }
.note { margin: 0; padding: var(--sf-space-xs) var(--sf-space-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); border-radius: var(--sf-radius-sm); line-height: 1.55; }
.stand-in { max-width: 320px; }
.skip { color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.skip input, .consent input { accent-color: var(--sf-accent); }
.consent { display: flex; gap: var(--sf-space-sm); align-items: flex-start; font-weight: 600; cursor: pointer; }
.consent input { width: 18px; height: 18px; margin-top: 3px; flex: none; }
.fine { margin: calc(-1 * var(--sf-space-xs)) 0 0 30px; color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.bar-actions { display: flex; justify-content: flex-end; gap: var(--sf-space-xs); flex-wrap: wrap; padding-top: var(--sf-space-md); border-top: var(--sf-rule) solid var(--sf-line); }
.error { margin: var(--sf-space-sm) 0 0; color: var(--sf-brick); font-weight: 600; }
.style-pick { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--sf-space-sm); margin: 0; padding: 0; border: 0; min-width: 0; }
.style-pick legend { margin-bottom: var(--sf-space-xs); font-weight: 650; }
.style-option { position: relative; display: grid; gap: var(--sf-space-2xs); padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line-strong); border-radius: var(--sf-radius); background: var(--sf-surface); cursor: pointer; transition: border-color var(--sf-dur-fast) var(--sf-ease-out), background-color var(--sf-dur-fast) var(--sf-ease-out); }
.style-option:hover { background: var(--sf-surface-2); }
.style-option.on { border-color: var(--sf-accent); background: var(--sf-select); box-shadow: inset 0 0 0 1px var(--sf-accent); }
.style-option:focus-within { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
.style-option input { position: absolute; opacity: 0; pointer-events: none; }
.style-name { font-weight: 700; }
.style-option.on .style-name { color: var(--sf-accent-text); }
.style-note { color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
@media (max-width: 800px) { .capture { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 600px) {
  .pad { padding: var(--sf-space-md); }
  .style-pick { grid-template-columns: minmax(0, 1fr); }
  .card { grid-template-columns: 80px minmax(0, 1fr); padding: var(--sf-space-sm); --pic: 80px; }
  .pic { width: 80px; }
  .create-actions { justify-content: flex-start; }
}
</style>
