<!--
  LiveSwitch.vue: the Live switch in the header and its options panel (docs/demo-mode/CONTRACT.md, Contracts 1
  and 2). Used by SprintForgeShell.vue, which passes its last gateway health result as the health prop.
  Off is Demo mode, On is Live mode. The mode is fixed for the page's lifetime: switching calls setMode() in
  mode.js, which saves localStorage sprintforge-mode and reloads. Reset demo data clears the in-browser demo
  store (sprintforge-demo-state-v1) and reloads.
  It talks only to launcherClient.js, which calls /__sf/live/status, /start and /stop. The Vite page server
  (127.0.0.1:38111) answers those itself through vite-plugin-sf-launcher.js, which runs
  explicitly configured, compatible Windows runtime scripts hidden. The contributor checkout has
  no such scripts configured and displays contributor/Ubuntu setup directions.
  The panel shows four checks: Gateway (38100), Lip sync backend (38110), Decision model (Ollama, 11434) and
  Note search (38120), read every 2 s while the panel is open or a start or stop is running.
  Panel views: confirm (asks before any reload while a student exam runs, from examActive in mode.js), ready,
  switching, checking, starting, stopping, error, unavailable (the page was not served by this Vite, so it
  shows START_COMMAND to copy) and idle.
  History: new on 2026-09-30 for the Sprint 1 demo mode, then a fix pass the same night (the confirm view, the
  Ready state, a Stop way out of a start error, Switch to Live anyway). 2026-10-01: the 38120 row was renamed
  from Assist agent to Note search. 2026-10-13: on the Ubuntu box, controller/edge.py answers /__sf/live/* and
  systemd runs the services, so a start that reports already_running and a stop refused with stop_blocked both
  end in the idle view with "Services are managed on the box" instead of an error. Box builds (VITE_SF_BOX=1)
  also drop the Note search row (retrieval is off there) and show sfctl instead of the PowerShell command.
  2026-10-14: on the box, a managed start with the gateway up and the backend down ends in the error view with
  Switch to Live anyway (like the laptop path), and the box wording no longer mentions the PowerShell command.
-->
<template>
  <div ref="root" class="live" :class="{ 'is-live': isLive, 'is-open': open }">
    <div class="live-group">
      <!-- The Live switch. Off is Demo mode (sample data in this browser), On is Live mode (the local services).
           A real button, so Space and Enter work; role="switch" with aria-checked carries the state. -->
      <button
        ref="switchBtn"
        type="button"
        role="switch"
        class="live-switch"
        :aria-checked="isLive ? 'true' : 'false'"
        :aria-busy="busy ? 'true' : 'false'"
        :title="switchTitle"
        @click="onSwitch"
      >
        <svg class="bolt" viewBox="0 0 16 16" aria-hidden="true"><path d="M9.4 1.2 3.2 9.2h4.1l-.9 5.6 6.4-8.2H8.6l.8-5.4Z" /></svg>
        <span class="live-label">Live</span>
        <span class="toggle-state" aria-hidden="true">{{ chipText }}</span>
      </button>
      <button
        ref="menuBtn"
        type="button"
        class="live-more"
        aria-haspopup="dialog"
        :aria-expanded="open ? 'true' : 'false'"
        :aria-controls="open ? PANEL_ID : undefined"
        :title="isLive ? 'Live mode options' : 'Demo mode options'"
        @click="togglePanel"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6.2 8 10l4-3.8" /></svg>
        <span class="sr-only">{{ isLive ? 'Live mode options' : 'Demo mode options' }}</span>
      </button>
    </div>

    <div
      v-if="open"
      :id="PANEL_ID"
      ref="panel"
      class="live-panel"
      role="dialog"
      aria-modal="false"
      :aria-labelledby="TITLE_ID"
      tabindex="-1"
    >
      <h2 :id="TITLE_ID" class="panel-title">{{ title }}</h2>

      <!-- confirm: anything that reloads the page while a student exam is running asks first
           (Live off, Live on, Reset demo data) -->
      <template v-if="view === 'confirm'">
        <p class="panel-text">{{ confirmCopy.text }}</p>
        <div class="panel-actions">
          <button type="button" class="sf-btn small danger" @click="confirmGo">{{ confirmCopy.go }}</button>
          <button type="button" class="sf-btn small" data-autofocus @click="cancelConfirm">{{ confirmCopy.keep }}</button>
        </div>
      </template>

      <!-- ready: a start finished while the panel was closed or an exam was running, so the page waits
           for a click instead of reloading by itself -->
      <template v-else-if="view === 'ready'">
        <p class="panel-text" role="status">{{ isLive ? 'The gateway and lip sync backend are ready. Reload the page to use them.' : 'The gateway and lip sync backend are ready. Switching to Live reloads the page.' }}</p>
        <p v-if="examRunning" class="panel-text note">A student exam is in progress. Switching now stops it.</p>
        <div class="panel-actions">
          <button type="button" class="sf-btn small" :class="examRunning ? 'danger' : 'primary'" data-autofocus @click="goLive(0)">{{ isLive ? 'Reload' : 'Switch to Live' }}</button>
          <button type="button" class="sf-btn small" @click="closePanel()">Not now</button>
        </div>
      </template>

      <!-- switching: ready, the page is about to reload -->
      <template v-else-if="view === 'switching'">
        <p class="panel-text" role="status">{{ switchingText }}</p>
      </template>

      <!-- checking: the first status read is in flight -->
      <template v-else-if="view === 'checking'">
        <p class="panel-text" role="status">Checking the local services...</p>
        <div class="panel-actions">
          <button type="button" class="sf-btn small" data-autofocus @click="closePanel()">Close</button>
        </div>
      </template>

      <!-- starting -->
      <template v-else-if="view === 'starting'">
        <p class="panel-text">The voice, speech recognition and lip sync models are loading. Live switches on by itself when the gateway and lip sync backend are ready.</p>
        <ul class="checks">
          <li v-for="s in services" :key="s.key" :class="{ ok: s.ok }">
            <span class="box" aria-hidden="true"><svg v-if="s.ok" viewBox="0 0 16 16"><path d="M3.5 8.4 6.6 11.3 12.5 4.9" /></svg></span>
            <span class="check-name">{{ s.name }}</span>
            <span class="check-state">{{ s.ok ? 'Ready' : 'Waiting' }}</span>
          </li>
        </ul>
        <p class="panel-meta"><span role="status">{{ readyCount }} of {{ services.length }} ready.</span> <span aria-hidden="true">Elapsed {{ elapsedText }}</span></p>
        <p v-if="slowStart" class="panel-text note">Still waiting. The log shows the latest output.</p>
        <details v-if="logLines.length" class="log">
          <summary>Log</summary>
          <pre>{{ logLines.join('\n') }}</pre>
        </details>
        <div class="panel-actions">
          <button type="button" class="sf-btn small" data-autofocus @click="cancelStart">Cancel</button>
        </div>
      </template>

      <!-- stopping -->
      <template v-else-if="view === 'stopping'">
        <p class="panel-text">Stopping the gateway, lip sync backend{{ BOX ? '' : ' and note search' }}. The decision model (Ollama) is a separate app and is left as it is.</p>
        <ul class="checks">
          <li v-for="s in services" :key="s.key" :class="{ ok: s.ok }">
            <span class="box" aria-hidden="true"><svg v-if="s.ok" viewBox="0 0 16 16"><path d="M3.5 8.4 6.6 11.3 12.5 4.9" /></svg></span>
            <span class="check-name">{{ s.name }}</span>
            <span class="check-state">{{ s.ok ? 'Running' : 'Off' }}</span>
          </li>
        </ul>
        <p class="panel-meta" aria-hidden="true">Elapsed {{ elapsedText }}</p>
        <details v-if="logLines.length" class="log">
          <summary>Log</summary>
          <pre>{{ logLines.join('\n') }}</pre>
        </details>
        <div class="panel-actions">
          <button type="button" class="sf-btn small" data-autofocus @click="closePanel()">Close</button>
        </div>
      </template>

      <!-- error -->
      <template v-else-if="view === 'error'">
        <p class="panel-text error" role="alert">{{ errorMsg }}</p>
        <ul v-if="available" class="checks">
          <li v-for="s in services" :key="s.key" :class="{ ok: s.ok }">
            <span class="box" aria-hidden="true"><svg v-if="s.ok" viewBox="0 0 16 16"><path d="M3.5 8.4 6.6 11.3 12.5 4.9" /></svg></span>
            <span class="check-name">{{ s.name }}</span>
            <span class="check-state">{{ s.ok ? 'Ready' : 'Off' }}</span>
          </li>
        </ul>
        <details v-if="logLines.length" class="log" open>
          <summary>Log</summary>
          <pre>{{ logLines.join('\n') }}</pre>
        </details>
        <div class="panel-actions">
          <button v-if="errorKind === 'start'" type="button" class="sf-btn small primary" data-autofocus @click="startServices">Try again</button>
          <button v-else-if="errorKind === 'stop'" type="button" class="sf-btn small primary" data-autofocus @click="stopServices">Try again</button>
          <!-- a start refused because a session is still recorded, or a service that runs but does not
               answer: Stop clears it, so the panel always has a way out -->
          <button v-if="errorKind === 'start' && canStop" type="button" class="sf-btn small" :disabled="stopRunning" @click="stopServices">Stop live services</button>
          <button v-if="errorAllowsLive" type="button" class="sf-btn small" @click="requestLive(0)">Switch to Live anyway</button>
          <button v-if="isLive" type="button" class="sf-btn small" @click="requestDemo">Switch to Demo</button>
          <button type="button" class="sf-btn small" @click="closePanel()">Close</button>
        </div>
      </template>

      <!-- unavailable: the page was not served by our Vite, so it cannot start anything -->
      <template v-else-if="view === 'unavailable'">
        <p v-if="isLive && gatewayDownByHealth" class="panel-text">Live mode is on, but the local gateway is not answering.</p>
        <p v-else-if="isLive" class="panel-text">Live mode is on. This page cannot start or stop the local services by itself.</p>
        <p v-else class="panel-text">Live mode needs the local services (voice, speech recognition, lip sync, the decision model). This page cannot start them by itself.</p>
        <template v-if="!isLive || gatewayDownByHealth">
          <p class="panel-text">{{ START_WHERE }}</p>
          <div class="cmd">
            <code ref="cmdEl">{{ START_COMMAND }}</code>
            <button type="button" class="sf-btn small" data-autofocus @click="copyCommand">{{ copied ? 'Copied' : 'Copy' }}</button>
          </div>
          <p v-if="copyHint" class="panel-meta" role="status">{{ copyHint }}</p>
          <p v-if="BOX" class="panel-text">{{ isLive ? 'When it finishes, reload this page.' : 'When it finishes, switch to Live.' }}</p>
          <p v-else class="panel-text">The doctor checks tools; it does not start a live runtime. Read docs/team/WORKFLOW.md.</p>
        </template>
        <div class="panel-actions">
          <template v-if="isLive">
            <button v-if="gatewayDownByHealth" type="button" class="sf-btn small primary" data-autofocus @click="reloadPage">Reload</button>
            <button type="button" class="sf-btn small" :data-autofocus="gatewayDownByHealth ? undefined : ''" @click="requestDemo">Switch to Demo</button>
          </template>
          <template v-else>
            <button type="button" class="sf-btn small primary" @click="requestLive(0)">Switch to Live</button>
            <button type="button" class="sf-btn small" @click="closePanel()">{{ intent === 'turn-on' ? 'Cancel' : 'Close' }}</button>
          </template>
        </div>
      </template>

      <!-- idle: the launcher answered; offer what fits the mode and what is running -->
      <template v-else>
        <template v-if="isLive">
          <p v-if="!gatewayUp" class="panel-text">Live mode is on, but the local gateway is not answering. Start the live services, or switch to Demo to keep clicking through with sample data.</p>
          <p v-else-if="!ready" class="panel-text">Live mode is on. Some local services are not answering.</p>
          <p v-else class="panel-text">Live mode is on and using the local services.</p>
        </template>
        <template v-else>
          <p v-if="intent === 'menu'" class="panel-text">Demo mode shows sample data in this browser.</p>
          <p v-if="ready" class="panel-text">The local services are running. Demo mode is not using them.</p>
          <p v-else-if="anyRunning" class="panel-text">Some local services are running. Live mode needs the gateway and the lip sync backend.</p>
          <p v-else-if="sessionRecorded" class="panel-text">A live session is still recorded as running, but no service answers. Stop live services clears it, then Start live services works again.</p>
          <p v-else class="panel-text">Live mode needs the local services (voice, speech recognition, lip sync, the decision model). They are off.</p>
        </template>
        <ul class="checks">
          <li v-for="s in services" :key="s.key" :class="{ ok: s.ok }">
            <span class="box" aria-hidden="true"><svg v-if="s.ok" viewBox="0 0 16 16"><path d="M3.5 8.4 6.6 11.3 12.5 4.9" /></svg></span>
            <span class="check-name">{{ s.name }}</span>
            <span class="check-state">{{ s.ok ? 'Ready' : 'Off' }}</span>
          </li>
        </ul>
        <p v-if="notice" class="panel-text note" role="status">{{ notice }}</p>
        <div class="panel-actions">
          <template v-if="isLive">
            <button v-if="!gatewayUp" type="button" class="sf-btn small primary" data-autofocus :disabled="stopRunning" @click="startServices">Start live services</button>
            <button type="button" class="sf-btn small" :data-autofocus="gatewayUp ? '' : undefined" @click="requestDemo">Switch to Demo</button>
          </template>
          <template v-else>
            <button v-if="ready" type="button" class="sf-btn small primary" data-autofocus @click="requestLive(0)">Switch to Live</button>
            <button v-else type="button" class="sf-btn small primary" data-autofocus :disabled="stopRunning" @click="startServices">Start live services</button>
            <button
              v-if="canStop"
              type="button"
              class="sf-btn small"
              :disabled="startRunning"
              :title="startRunning ? 'Available once the start finishes.' : undefined"
              @click="stopServices"
            >Stop live services</button>
            <button type="button" class="sf-btn small" @click="closePanel()">{{ intent === 'turn-on' && !canStop ? 'Cancel' : 'Close' }}</button>
          </template>
        </div>
      </template>

      <!-- Demo mode always offers a reset of the in-browser demo store -->
      <div v-if="!isLive && view !== 'confirm' && view !== 'switching'" class="panel-extra">
        <button type="button" class="sf-btn small" @click="resetDemo">Reset demo data</button>
        <span class="panel-meta">Clears changes made in demo mode and reloads the page.</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, unref, watch } from 'vue'
import { getMode, setMode, examActive, resetDemoData } from './mode.js'
import { launcher } from './launcherClient.js'

const props = defineProps({
  // The shell's last gateway health result. Only used in Live mode when the launcher is unavailable,
  // to decide whether the gateway was down at load.
  health: { type: Object, default: null },
})

// Box build (VITE_SF_BOX=1, replaced at build time): the box edge answers the launcher calls (see History)
const BOX = import.meta.env.VITE_SF_BOX === '1'
const MANAGED_NOTICE = 'Services are managed on the box.'
const PANEL_ID = 'sf-live-panel'
const TITLE_ID = 'sf-live-title'
const START_COMMAND = BOX ? 'sfctl start' : 'python tools/team.py doctor'
const START_WHERE = BOX ? 'On the box console, run:' :
  'This contributor checkout does not configure a Windows live runtime. Use Demo for frontend work. Check your tools from PowerShell in the project folder:'
const POLL_MS = 2000
const STATUS_TIMEOUT_MS = 8000
const ACTION_TIMEOUT_MS = 15000
const SLOW_START_MS = 180000
const SERVICES = [
  { key: 'gateway', name: 'Gateway' },
  { key: 'backend', name: 'Lip sync backend' },
  { key: 'ollama', name: 'Decision model (Ollama)' },
  { key: 'retrieval', name: 'Note search' },
].filter((s) => !(BOX && s.key === 'retrieval'))

// The mode is fixed for the page's lifetime; switching saves the choice and reloads.
const isLive = getMode() === 'live'

const root = ref(null)
const switchBtn = ref(null)
const menuBtn = ref(null)
const panel = ref(null)
const cmdEl = ref(null)

const open = ref(false)
const intent = ref('menu')        // why the panel opened: 'turn-on' | 'menu' | 'auto' | 'confirm'
const phase = ref('idle')         // idle | checking | starting | ready | switching | stopping | confirm | error
const confirmKind = ref('demo')   // what the confirm view is about to do: 'demo' | 'live' | 'reset'
const status = ref(null)          // last launcher status
const errorMsg = ref('')
const errorKind = ref('')         // 'start' | 'stop' | 'other'
const errorAllowsLive = ref(false)
const notice = ref('')
const startedAt = ref(0)
const now = ref(Date.now())
const copied = ref(false)
const copyHint = ref('')

let returnFocus = null
let pollHandle = null
let polling = false
let pollAgain = false
let clockHandle = null
let switchHandle = null
let copiedHandle = null
let unmounted = false
let actionAccepted = false
let unavailableCount = 0
let graceCount = 0
let launcherKnown = 'unknown'     // 'pending' | 'available' | 'unavailable', Live mode load check only
let autoDone = false
let confirmReturn = 'idle'        // the phase a cancelled confirm goes back to ('ready' keeps the Ready chip)

const available = computed(() => !!status.value && status.value.available === true)
const gatewayUp = computed(() => available.value && !!status.value.gateway)
const ready = computed(() => available.value && !!status.value.gateway && !!status.value.backend)
const anyRunning = computed(() => available.value && !!(status.value.gateway || status.value.backend || status.value.retrieval))
// the launcher still holds a session record with a live process in it (a service that runs but does
// not answer); Stop clears it, so it counts as something to stop
const sessionRecorded = computed(() => available.value && !!status.value.session_active)
const canStop = computed(() => anyRunning.value || sessionRecorded.value)
const examRunning = computed(() => !!unref(examActive))
const confirmCopy = computed(() => ({
  demo: { text: 'A student exam is in progress. Switching to Demo reloads the page, so this exam stops here.', go: 'Switch to Demo', keep: 'Keep Live' },
  live: { text: 'A student exam is in progress. Switching to Live reloads the page, so this exam stops here.', go: 'Switch to Live', keep: 'Not now' },
  reset: { text: 'A student exam is in progress. Resetting demo data reloads the page, so this exam stops here and the demo sessions are cleared.', go: 'Reset demo data', keep: 'Keep the exam' },
}[confirmKind.value] || {}))
const startRunning = computed(() => available.value && !!status.value.starting)
const stopRunning = computed(() => available.value && !!status.value.stopping)
const gatewayDownByHealth = computed(() => !props.health || props.health.ok === false)
const services = computed(() => SERVICES.map((s) => ({ ...s, ok: available.value && !!status.value[s.key] })))
const readyCount = computed(() => services.value.filter((s) => s.ok).length)
const logLines = computed(() => {
  const tail = status.value && Array.isArray(status.value.log_tail) ? status.value.log_tail : []
  return tail.slice(-8).map((line) => String(line))
})
const busy = computed(() => ['checking', 'starting', 'switching', 'stopping'].includes(phase.value))
const elapsedText = computed(() => {
  const total = Math.max(0, Math.floor((now.value - startedAt.value) / 1000))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
})
const slowStart = computed(() => phase.value === 'starting' && now.value - startedAt.value > SLOW_START_MS)

const view = computed(() => {
  if (phase.value === 'confirm') return 'confirm'
  if (phase.value === 'ready') return 'ready'
  if (phase.value === 'switching') return 'switching'
  if (phase.value === 'starting') return 'starting'
  if (phase.value === 'stopping') return 'stopping'
  if (phase.value === 'error') return 'error'
  if (phase.value === 'checking' || !status.value) return 'checking'
  if (status.value.available === false) return 'unavailable'
  return 'idle'
})

const title = computed(() => {
  switch (view.value) {
    case 'confirm':
      if (confirmKind.value === 'live') return 'Switch to Live during the exam?'
      if (confirmKind.value === 'reset') return 'Reset demo data during the exam?'
      return 'Switch to Demo during the exam?'
    case 'ready': return 'Live services are ready'
    case 'switching': return 'Switching to Live'
    case 'starting': return 'Starting live services'
    case 'stopping': return 'Stopping live services'
    case 'error':
      if (errorKind.value === 'start') return 'Live services did not start'
      if (errorKind.value === 'stop') return 'Live services did not stop'
      return 'The switch did not work'
    case 'unavailable':
      if (isLive) return gatewayDownByHealth.value ? 'The local gateway is not answering' : 'Live mode'
      return intent.value === 'turn-on' ? 'Turn on Live mode' : 'Demo mode'
    default:
      if (isLive) return gatewayUp.value ? 'Live mode' : 'Live services are off'
      return intent.value === 'turn-on' ? 'Turn on Live mode' : 'Demo mode'
  }
})

const switchingText = computed(() => (isLive
  ? 'The gateway and lip sync backend are ready. Reloading in Live mode...'
  : 'The gateway and lip sync backend are ready. Switching to Live...'))

const chipText = computed(() => {
  if (isLive) return 'On'
  if (phase.value === 'ready' || (phase.value === 'confirm' && confirmReturn === 'ready')) return 'Ready'
  if (phase.value === 'starting' || phase.value === 'switching') return 'Starting'
  return 'Off'
})

const switchTitle = computed(() => {
  if (isLive) return 'Live mode: using the local services. Turn off for Demo mode.'
  if (phase.value === 'ready') return 'Live services are ready. Turn on to switch to Live mode.'
  return 'Demo mode: sample data in this browser. Turn on to use the local services.'
})

function messageOf(err) {
  if (!err) return 'Unknown error.'
  if (typeof err === 'string') return err
  return err.message || String(err)
}

function withTimeout(promise, ms) {
  let handle
  const timer = new Promise((resolve) => { handle = setTimeout(() => resolve(null), ms) })
  return Promise.race([Promise.resolve(promise), timer]).finally(() => clearTimeout(handle))
}

async function readStatus() {
  try {
    const s = await withTimeout(launcher.status(), STATUS_TIMEOUT_MS)
    return s && typeof s === 'object' ? s : null
  } catch {
    return { available: false }
  }
}

// ---- polling: every 2 s while the panel is open or a start or stop is running ----
function needPolling() {
  return !unmounted && (open.value || ['checking', 'starting', 'stopping'].includes(phase.value))
}
function schedulePoll(delay = POLL_MS) {
  clearTimeout(pollHandle)
  pollHandle = setTimeout(runPoll, delay)
}
async function runPoll() {
  pollHandle = null
  if (polling) { pollAgain = true; return }
  if (!needPolling()) return
  polling = true
  try {
    const s = await readStatus()
    if (!unmounted) applyStatus(s)
  } finally {
    polling = false
    if (pollAgain) { pollAgain = false; schedulePoll(0) }
    else if (needPolling() && !pollHandle) schedulePoll(POLL_MS)
  }
}

function exitFailed(s, action) {
  return !!s && s.last_action === action && (!!s.last_error || (s.last_exit != null && s.last_exit !== 0))
}

function applyStatus(s) {
  if (s === null) {
    // the read timed out: keep the last status; a first read falls back to the offer screen
    if (phase.value === 'checking') phase.value = 'idle'
    return
  }
  status.value = s
  unavailableCount = s.available === false ? unavailableCount + 1 : 0

  if (phase.value === 'checking') {
    if (!isLive && s.available && s.gateway && s.backend) { requestLive(250); return }
    phase.value = 'idle'
    return
  }
  if (phase.value === 'starting') {
    if (s.available && s.gateway && s.backend) { servicesReady(); return }
    if (s.available === false) {
      if (unavailableCount >= 3) fail('start', `The page server stopped answering, so the start could not be followed. Check the ${BOX ? 'sfctl' : 'PowerShell'} command instead.`)
      return
    }
    if (actionAccepted && !s.starting) {
      if (exitFailed(s, 'start')) {
        fail('start', s.last_error || `The start script exited with code ${s.last_exit}.`)
        return
      }
      // the script finished cleanly but the backend never answered (for example, no lip sync weights)
      if (s.last_action === 'start' && s.gateway && !s.backend && ++graceCount >= 3) {
        fail('start', 'The start finished, but the lip sync backend is not answering. Puppet, sprite and pixel avatars work without it; photo avatars do not.', { allowLive: true })
      }
    }
    return
  }
  if (phase.value === 'stopping') {
    if (s.available === false) {
      if (unavailableCount >= 3) fail('stop', 'The page server stopped answering, so the stop could not be followed.')
      return
    }
    const down = !s.gateway && !s.backend && !s.retrieval
    if (actionAccepted && !s.stopping) {
      if (exitFailed(s, 'stop')) {
        fail('stop', s.last_error || `The stop script exited with code ${s.last_exit}.`)
      } else if (down) {
        phase.value = 'idle'
        notice.value = 'Live services are stopped.'
        stopClock()
      } else if (++graceCount >= 3) {
        phase.value = 'idle'
        notice.value = 'The stop finished, but some services still answer.'
        stopClock()
      }
    }
  }
}

// ---- actions ----
function fail(kind, message, { allowLive = false } = {}) {
  phase.value = 'error'
  errorKind.value = kind
  errorMsg.value = message
  errorAllowsLive.value = allowLive
  stopClock()
  if (!open.value) openPanel(intent.value === 'confirm' ? 'menu' : intent.value)
}

function startClock() {
  startedAt.value = Date.now()
  now.value = startedAt.value
  clearInterval(clockHandle)
  clockHandle = setInterval(() => { now.value = Date.now() }, 1000)
}
function stopClock() {
  clearInterval(clockHandle)
  clockHandle = null
}

async function startServices() {
  notice.value = ''
  errorMsg.value = ''
  errorAllowsLive.value = false
  actionAccepted = false
  graceCount = 0
  unavailableCount = 0
  phase.value = 'starting'
  startClock()
  try {
    const r = await withTimeout(launcher.start({ dry: false }), ACTION_TIMEOUT_MS)
    if (phase.value !== 'starting') return
    if (r && r.ok === false) throw new Error(r.error || r.message || 'The launcher did not accept the start.')
    if (BOX && r && r.already_running) { await settleManaged(); return }
    actionAccepted = true
  } catch (err) {
    if (phase.value === 'starting') fail('start', messageOf(err))
    return
  }
  schedulePoll(0)
}

async function stopServices() {
  notice.value = ''
  errorMsg.value = ''
  errorAllowsLive.value = false
  actionAccepted = false
  graceCount = 0
  unavailableCount = 0
  phase.value = 'stopping'
  startClock()
  try {
    const r = await withTimeout(launcher.stop({ dry: false }), ACTION_TIMEOUT_MS)
    if (phase.value !== 'stopping') return
    if (r && r.managed) {
      // the box edge refused the stop: systemd runs the services there
      phase.value = 'idle'
      stopClock()
      notice.value = `${MANAGED_NOTICE} To stop them, run sfctl stop on the box console.`
      schedulePoll(0)
      return
    }
    if (r && r.ok === false) throw new Error(r.error || r.message || 'The launcher did not accept the stop.')
    actionAccepted = true
  } catch (err) {
    if (phase.value === 'stopping') fail('stop', messageOf(err))
    return
  }
  schedulePoll(0)
}

// The box edge reports the services as already running, so a start ends here: Live switches on when the
// gateway and lip sync backend answer, otherwise the idle view says what to do.
async function settleManaged() {
  const s = await readStatus()
  if (unmounted || phase.value !== 'starting') return
  if (s) status.value = s
  if (s && s.available && s.gateway && s.backend) { servicesReady(); return }
  if (s && s.available && s.gateway && !s.backend) {
    // like the laptop path: the gateway answers, so Live still works for the avatars that need no lip sync
    fail('start', `${MANAGED_NOTICE} The lip sync backend is not answering.`, { allowLive: true })
    return
  }
  phase.value = 'idle'
  stopClock()
  notice.value = `${MANAGED_NOTICE} The gateway or lip sync backend is not answering yet. Try again in a moment, or run sfctl status on the box console.`
  schedulePoll(0)
}

function cancelStart() {
  phase.value = 'idle'
  stopClock()
  notice.value = 'Stopped waiting. Anything that already started keeps running until you stop it.'
  schedulePoll(0)
}

// The services came up after Start live services. In Demo mode the page switches by itself only
// while the panel is still open (Pat is watching it) and no student exam is running; otherwise it
// waits with the switch chip on Ready, so the page never reloads under a running exam or half-made
// edits. In Live mode the page cannot work until it reloads (the gateway was down), so it reloads by
// itself unless an exam is running.
function servicesReady() {
  stopClock()
  if ((open.value || isLive) && !unref(examActive)) { goLive(800); return }
  phase.value = 'ready'
}

// Every way to Live goes through here: during a student exam it asks first, as Live off does.
function requestLive(delay = 0) {
  if (unref(examActive)) { askConfirm('live'); return }
  goLive(delay)
}

function askConfirm(kind) {
  confirmReturn = phase.value === 'ready' ? 'ready' : 'idle'
  confirmKind.value = kind
  phase.value = 'confirm'
  openPanel('confirm', { refocus: true })
}

function confirmGo() {
  if (confirmKind.value === 'live') goLive(0)
  else if (confirmKind.value === 'reset') doReset()
  else goDemo()
}

function goLive(delay = 0) {
  phase.value = 'switching'
  stopClock()
  clearTimeout(switchHandle)
  switchHandle = setTimeout(() => {
    try {
      setMode('live')
    } catch (err) {
      fail('other', messageOf(err))
    }
  }, delay)
}

function goDemo() {
  try {
    setMode('demo')
  } catch (err) {
    fail('other', messageOf(err))
  }
}

function requestDemo() {
  if (unref(examActive)) { askConfirm('demo'); return }
  goDemo()
}

function cancelConfirm() {
  phase.value = confirmReturn
  confirmReturn = 'idle'
  closePanel()
}

function resetDemo() {
  if (unref(examActive)) { askConfirm('reset'); return }
  doReset()
}

function doReset() {
  try {
    resetDemoData()
  } catch (err) {
    fail('other', messageOf(err))
  }
}

function reloadPage() {
  window.location.reload()
}

async function copyCommand() {
  copyHint.value = ''
  try {
    await navigator.clipboard.writeText(START_COMMAND)
    copied.value = true
    clearTimeout(copiedHandle)
    copiedHandle = setTimeout(() => { copied.value = false }, 2000)
  } catch {
    // no clipboard access: select the command so Ctrl+C copies it
    try {
      const range = document.createRange()
      range.selectNodeContents(cmdEl.value)
      const sel = window.getSelection()
      sel.removeAllRanges()
      sel.addRange(range)
      copyHint.value = 'Selected. Press Ctrl+C to copy.'
    } catch {
      copyHint.value = 'Copy the command by hand.'
    }
  }
}

// ---- the switch and the options button ----
function onSwitch() {
  if (phase.value === 'switching') return
  if (isLive) { requestDemo(); return }
  if (phase.value === 'ready') { requestLive(0); return }
  if (phase.value === 'starting' || phase.value === 'stopping') { openPanel('turn-on'); return }
  notice.value = ''
  phase.value = 'checking'
  openPanel('turn-on')
  schedulePoll(0)
}

function togglePanel() {
  if (open.value) { closePanel(); return }
  if (phase.value === 'confirm') { phase.value = confirmReturn; confirmReturn = 'idle' }
  openPanel('menu')
  schedulePoll(0)
}

// ---- the popover: focus moves in on open and back on close; Esc and an outside click close it ----
function focusIntoPanel() {
  const el = panel.value
  if (!el) return
  const target = el.querySelector('[data-autofocus]:not([disabled])') || el.querySelector('button:not([disabled]), summary, [href]')
  ;(target || el).focus()
}

async function openPanel(why, { refocus = false } = {}) {
  intent.value = why
  const wasOpen = open.value
  if (!wasOpen) {
    const active = document.activeElement
    returnFocus = active && root.value && root.value.contains(active) ? active : switchBtn.value
  }
  open.value = true
  await nextTick()
  if (!wasOpen || refocus) focusIntoPanel()
}

function closePanel({ restore = true } = {}) {
  if (!open.value) return
  open.value = false
  if (phase.value === 'confirm') { phase.value = confirmReturn; confirmReturn = 'idle' }
  if (phase.value === 'checking') phase.value = 'idle'
  if (phase.value === 'error') phase.value = 'idle'
  copyHint.value = ''
  if (restore) {
    const target = returnFocus && document.contains(returnFocus) ? returnFocus : switchBtn.value
    nextTick(() => target && target.focus())
  }
}

function onDocKeydown(event) {
  if (!open.value || event.key !== 'Escape') return
  event.stopPropagation()
  if (phase.value === 'confirm') { cancelConfirm(); return }
  closePanel()
}

function onDocPointerdown(event) {
  if (!open.value || !root.value) return
  if (!root.value.contains(event.target)) closePanel({ restore: false })
}

// When a state change removes the focused button, keep focus inside the panel instead of losing it.
watch(view, () => {
  nextTick(() => {
    if (!open.value || !panel.value) return
    const active = document.activeElement
    if (!active || active === document.body) focusIntoPanel()
  })
})

// Live mode, launcher unavailable: the shell's first health result decides whether the gateway was down.
function maybeAutoOpenFromHealth(h) {
  if (!isLive || autoDone || launcherKnown !== 'unavailable' || !h) return
  autoDone = true
  if (h.ok === false) openPanel('auto')
}
watch(() => props.health, maybeAutoOpenFromHealth)

onMounted(async () => {
  document.addEventListener('keydown', onDocKeydown)
  document.addEventListener('pointerdown', onDocPointerdown, true)
  if (!isLive) return
  // Live mode at load: if the gateway is down, open the panel with Start live services and Switch to Demo.
  launcherKnown = 'pending'
  const s = await readStatus()
  if (unmounted) return
  if (s && s.available) {
    launcherKnown = 'available'
    autoDone = true
    status.value = s
    if (!s.gateway) { openPanel('auto'); schedulePoll(POLL_MS) }
  } else {
    launcherKnown = 'unavailable'
    status.value = s || { available: false }
    maybeAutoOpenFromHealth(props.health)
  }
})

onBeforeUnmount(() => {
  unmounted = true
  document.removeEventListener('keydown', onDocKeydown)
  document.removeEventListener('pointerdown', onDocPointerdown, true)
  clearTimeout(pollHandle)
  clearTimeout(switchHandle)
  clearTimeout(copiedHandle)
  stopClock()
})
</script>

<style scoped>
/* The switch matches the header's theme toggle: same height, hairline, radius and On/Off chip. */
.live { position: relative; display: inline-flex; min-width: 0; }
.live-group { display: inline-flex; align-items: stretch; }
.live-switch,
.live-more {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  border: var(--sf-rule) solid var(--sf-band-line);
  background: transparent;
  color: var(--sf-band-text);
  font: inherit;
  font-size: var(--sf-fs-sm);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color var(--sf-dur-fast) var(--sf-ease-out), border-color var(--sf-dur-fast) var(--sf-ease-out);
}
.live-switch {
  gap: var(--sf-space-xs);
  padding: 0 var(--sf-space-sm);
  border-radius: var(--sf-radius) 0 0 var(--sf-radius);
}
.live-more {
  justify-content: center;
  width: 28px;
  padding: 0;
  border-left-width: 0;
  border-radius: 0 var(--sf-radius) var(--sf-radius) 0;
}
.live-switch:hover,
.live-more:hover,
.live-more[aria-expanded="true"] { background: var(--sf-band-hover); }
.live-switch:focus-visible,
.live-more:focus-visible { outline: 2px solid var(--sf-gold); outline-offset: 2px; position: relative; z-index: 1; }
.live-switch[aria-checked="true"] { background: var(--sf-band-hover); border-color: var(--sf-gold); }
.live-switch[aria-checked="true"] + .live-more { border-color: var(--sf-gold); }
.bolt { width: 14px; height: 14px; flex: none; }
.bolt path { fill: none; stroke: currentColor; stroke-width: 1.4; stroke-linejoin: round; }
.live-switch[aria-checked="true"] .bolt path { fill: var(--sf-gold); stroke: var(--sf-gold); }
.toggle-state {
  margin-left: 2px;
  padding: 0 6px;
  border: 1px solid currentColor;
  border-radius: 2px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.live-switch[aria-checked="true"] .toggle-state { background: var(--sf-gold); color: var(--sf-ink-on-gold); border-color: var(--sf-gold); }
.live-switch[aria-busy="true"] .toggle-state { border-style: dashed; }
.live-more svg { width: 14px; height: 14px; }
.live-more svg path { fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.live-more[aria-expanded="true"] svg { transform: rotate(180deg); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

/* The panel: a limestone block anchored under the switch. */
.live-panel {
  position: absolute;
  top: calc(100% + var(--sf-space-xs));
  right: 0;
  z-index: var(--sf-z-raised);
  width: 360px;
  max-width: calc(100vw - 2 * var(--sf-space-md));
  max-height: calc(100vh - 120px);
  overflow: auto;
  padding: var(--sf-space-md);
  background: var(--sf-surface);
  color: var(--sf-text);
  border: var(--sf-rule) solid var(--sf-line-strong);
  border-top: var(--sf-rule-heavy) solid var(--sf-gold);
  border-radius: var(--sf-radius);
  box-shadow: var(--sf-shadow);
  font-family: var(--sf-font);
  font-size: var(--sf-fs-ui);
  font-weight: 400;
  line-height: 1.45;
  text-align: left;
  white-space: normal;
  animation: sf-rise var(--sf-dur) var(--sf-ease-out);
}
.live-panel:focus { outline: none; }
.live-panel:focus-visible { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
.panel-title {
  margin: 0 0 var(--sf-space-xs);
  color: var(--sf-text);
  font-family: var(--sf-font-display);
  font-size: var(--sf-fs-h3);
  font-weight: 400;
  line-height: 1.25;
}
.panel-text { margin: 0 0 var(--sf-space-sm); color: var(--sf-text-2); }
.panel-text.note { color: var(--sf-note); font-weight: 600; }
.panel-text.error { color: var(--sf-brick); font-weight: 600; }
.panel-meta { margin: 0 0 var(--sf-space-sm); color: var(--sf-text-3); font-size: var(--sf-fs-sm); font-variant-numeric: tabular-nums; }
.checks { list-style: none; margin: 0 0 var(--sf-space-sm); padding: 0; border-top: var(--sf-rule) solid var(--sf-line); }
.checks li {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--sf-space-xs);
  padding: 6px 0;
  border-bottom: var(--sf-rule) solid var(--sf-line);
  color: var(--sf-text-2);
}
.box { display: inline-grid; place-items: center; width: 16px; height: 16px; border: var(--sf-rule) solid var(--sf-line-strong); border-radius: var(--sf-radius-sm); background: var(--sf-field); }
.box svg { width: 14px; height: 14px; }
.box svg path { fill: none; stroke: var(--sf-ok); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.checks li.ok .box { border-color: var(--sf-ok); }
.checks li.ok { color: var(--sf-text); }
.check-name { min-width: 0; overflow-wrap: anywhere; }
.check-state { color: var(--sf-text-3); font-size: var(--sf-fs-sm); font-weight: 600; }
.checks li.ok .check-state { color: var(--sf-ok); }
.log { margin: 0 0 var(--sf-space-sm); }
.log summary { cursor: pointer; color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 600; }
.log summary:hover { color: var(--sf-accent-text); }
.log pre {
  margin: var(--sf-space-xs) 0 0;
  max-height: 160px;
  overflow: auto;
  padding: var(--sf-space-xs);
  background: var(--sf-surface-2);
  border: var(--sf-rule) solid var(--sf-line);
  border-radius: var(--sf-radius-sm);
  color: var(--sf-text);
  font-family: Consolas, "Cascadia Mono", Menlo, monospace;
  font-size: 12px;
  line-height: 1.4;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.cmd { display: flex; align-items: center; gap: var(--sf-space-xs); margin: 0 0 var(--sf-space-sm); }
.cmd code {
  flex: 1 1 auto;
  min-width: 0;
  padding: 6px var(--sf-space-xs);
  background: var(--sf-surface-2);
  border: var(--sf-rule) solid var(--sf-line);
  border-radius: var(--sf-radius-sm);
  color: var(--sf-text);
  font-family: Consolas, "Cascadia Mono", Menlo, monospace;
  font-size: 12.5px;
  overflow-wrap: anywhere;
  user-select: all;
}
.panel-actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs); }
.panel-extra {
  display: grid;
  justify-items: start;
  gap: var(--sf-space-2xs);
  margin-top: var(--sf-space-md);
  padding-top: var(--sf-space-sm);
  border-top: var(--sf-rule) solid var(--sf-line);
}
.panel-extra .panel-meta { margin: 0; }

/* Two-row header: the panel anchors to the header's left edge, under the tabs and the switch, so it never leaves the screen. */
@media (max-width: 1080px) {
  .live { position: static; }
  .live-panel {
    left: var(--sf-space-xl);
    right: auto;
    width: min(380px, calc(100% - 2 * var(--sf-space-xl)));
    max-width: none;
    top: calc(100% + var(--sf-space-2xs));
  }
}
@media (max-width: 760px) {
  .live-panel { left: var(--sf-space-md); width: min(380px, calc(100% - 2 * var(--sf-space-md))); }
}
@media (max-width: 480px) {
  /* the label stays as the switch's accessible name; the bolt and the On/Off chip show */
  .live-switch { padding: 0 var(--sf-space-xs); gap: 6px; }
  .live-label { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
}
</style>
