<!--
  TranscriptView.vue: one session's turns as assessor and student bubbles. Used by LiveTab.vue and SessionsTab.vue;
  it makes no API calls. With Show routing decisions on, each answer shows how the next step was chosen (a phrase
  rule, or the local model's confidence with abstain, and whether it ran on the Mac mini or this laptop), and each
  pixel avatar move shows how it was picked. Routing decisions and moves are never grades. A recording in which
  speech recognition heard no speech is marked audio_check (quiet speech can be dropped by the filter): the turn shows
  the mark, and recordings handed back to the student that way (session.unheard) are listed after the turns. An
  answer the gateway saved after the exam closed (turn.late: the edge delivered it after End) says so on the turn.
-->
<template>
  <div class="transcript">
    <label class="route-toggle">
      <input v-model="showRouting" type="checkbox" />
      Show how the examiner chose the next step (routing only, never a judgment of the answer)
    </label>
    <p v-if="session.mode && session.mode.note" class="mode-note">{{ session.mode.note }}</p>
    <div v-for="(item, i) in items" :key="i" class="turn" :class="[item.student ? 'student' : 'avatar', { withdrawn: item.withdrawn }]">
      <p class="turn-who">{{ item.who }} · {{ item.kind }}</p>
      <p class="turn-text">{{ item.text }}</p>
      <AnswerPlayer v-if="item.recording" :key="session.id + item.recording.id" :session-id="session.id" :recording="item.recording" />
      <p v-else-if="item.student && item.inputKind !== 'text'" class="recording-unavailable">Recording unavailable for this older answer.</p>
      <p v-if="item.audioCheck" class="audio-check">Check: {{ item.audioCheck }}.</p>
      <details v-if="item.student" class="sf-disclosure answer-suggestion"><summary>Optional: suggested coverage of your expected points</summary><AttainmentReview :key="session.id + ':' + i" :session-id="session.id" :turn-index="i" :turn="session.turns[i]" :criteria="item.criteria" :finished="session.status !== 'active'" @updated="emit('session-updated', $event)" /></details>
      <p v-if="item.route && showRouting" class="turn-route">{{ item.route }}</p>
      <p v-if="item.move && showRouting" class="turn-move">{{ item.move }}</p>
    </div>
    <section v-if="(session.unheard || []).length" class="unheard">
      <h4>Recordings with no speech detected</h4>
      <p class="unheard-note">Speech recognition heard nothing in these recordings, so none was saved as an answer. Each is kept, for the question it was recorded for, in case it holds quiet speech.</p>
      <div v-for="kept in session.unheard || []" :key="kept.recording.id" class="turn student">
        <p class="turn-who">{{ session.student_label }} · question {{ kept.question_id }}</p>
        <p class="audio-check">Check: {{ kept.audio_check }}.</p>
        <AnswerPlayer :key="session.id + kept.recording.id" :session-id="session.id" :recording="kept.recording" />
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import AnswerPlayer from './AnswerPlayer.vue'
import AttainmentReview from './AttainmentReview.vue'

// Box build (VITE_SF_BOX=1, replaced at build time): the gateway names its own machine "laptop" there too
const BOX = import.meta.env.VITE_SF_BOX === '1'

const props = defineProps({ session: { type: Object, required: true } })
const emit = defineEmits(['session-updated'])
const showRouting = ref(false)

const ACTIONS = {
  follow_up: 'asked a follow-up',
  next_question: 'moved to the next question',
  rephrase: 'rephrased the question',
  redirect: 'redirected to the question',
  close: 'closed the session',
  voice_redo: 'went back so the student could answer again (hands-free redo)',
  redo_refused: 'kept the earlier answer: no redos left for that question',
  redo_nothing: 'invited the answer: nothing had been answered yet to redo'
}

// What kind of reply the examiner took an answer to be, to choose its next step. Routing only: the raw labels
// ("answered", "partial") read like a judgment of the answer, so they are never shown.
const LABELS = {
  answered: 'treated the reply as an answer attempt',
  partial: 'treated the reply as short, so a follow-up could help',
  clarify: 'treated the reply as a request to repeat or explain',
  skip: 'treated the reply as a skip',
  off_topic: 'treated the reply as unrelated to the question',
  stop: 'treated the reply as a request to end',
  time_up: 'time ran out'
}

function routeText(item) {
  const action = ACTIONS[item.action] || item.action
  const label = LABELS[item.label] || 'chose the next step'
  if (item.rule && item.rule.startsWith('rule')) return `Next step: ${label}, by a phrase rule. Then ${action}.`
  if (item.decision) {
    const d = item.decision
    const how = d.abstained
      ? `the model was unsure (${Math.round(d.confidence * 100)}%), so it took the safe default`
      : `model ${Math.round(d.confidence * 100)}% sure`
    const host = String(d.source || '').split('@')[1]
    const where = host === 'mini' ? ', decided on the Mac mini' : host === 'laptop' ? `, decided on this ${BOX ? 'box' : 'laptop'}` : ''
    return `Next step: ${label}, ${how}${where}. Then ${action}.`
  }
  return `Next step: ${label}. Then ${action}.`
}

// a pixel avatar's animation for the line: presentation only, shown quietly and never a grade
function moveText(turn) {
  const source = turn.move_source || 'rule'
  const host = source.startsWith('model@') ? source.slice(6) : ''
  const how = host === 'mini' ? 'picked on the Mac mini' : host ? `picked on the ${BOX && host === 'laptop' ? 'box' : host}` : 'by the fixed rule map'
  return `Avatar move: ${turn.move.replace('_', ' ')}, ${how}${turn.move_ms != null ? `, ${turn.move_ms} ms` : ''}. Presentation only, not a grade.`
}

const items = computed(() => {
  const s = props.session
  const decisions = s.decisions || []
  const avatarName = (s.avatar && s.avatar.name) || s.settings.persona || 'Examiner'
  let answerIndex = 0
  return (s.turns || []).map((turn, index) => {
    const student = turn.speaker === 'student'
    const question = (s.questions || []).find(q => q.id === turn.question_id) || {}
    const asked = s.turns.slice(0, index).reverse().find(t => t.speaker === 'avatar' && ['question', 'follow_up', 'rephrase', 'redirect'].includes(t.kind))
    const isFollowUp = asked?.kind === 'follow_up'
    const written = (question.follow_up_mode || (question.follow_up ? 'written' : 'generated')) === 'written'
    const decision = student ? decisions[answerIndex++] : null
    return {
      student,
      criteria: student ? (isFollowUp ? (written ? question.follow_up_strong_points || [] : []) : question.strong_points || []) : [],
      recording: student ? turn.recording : null,
      inputKind: turn.input_kind,
      audioCheck: student ? turn.audio_check || null : null,
      who: student ? s.student_label : avatarName,
      kind: turn.kind.replace('_', ' ') + (turn.redos ? ` · redone ${turn.redos} time${turn.redos === 1 ? '' : 's'}` : '') +
        (turn.withdrawn ? ' · withdrawn: the student asked to answer again' : '') + (turn.undone ? ' · taken back by a redo' : '') +
        (turn.late ? ' · arrived after the exam ended' : ''),
      withdrawn: Boolean(turn.withdrawn || turn.undone),
      text: turn.text || '(no words heard)',
      route: decision ? routeText(decision) : null,
      move: !student && turn.move ? moveText(turn) : null
    }
  })
})
</script>

<style scoped>
.transcript { display: grid; gap: var(--sf-space-sm); }
.route-toggle { display: flex; gap: var(--sf-space-xs); align-items: flex-start; color: var(--sf-text-2); font-size: var(--sf-fs-sm); margin-bottom: var(--sf-space-2xs); cursor: pointer; }
.route-toggle input { margin-top: 3px; flex: none; accent-color: var(--sf-accent); }
.mode-note { margin: 0; padding: var(--sf-space-xs) var(--sf-space-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); border-radius: var(--sf-radius-sm); }
/* the examiner's lines are set in the serif like printed questions; the student's answers in the sans */
.turn { max-width: 82%; padding: var(--sf-space-sm) var(--sf-space-md); border-radius: var(--sf-radius); border: var(--sf-rule) solid var(--sf-line); min-width: 0; }
.turn.avatar { background: var(--sf-turn-avatar); }
.turn.avatar .turn-text { font-family: var(--sf-font-display); font-size: var(--sf-fs-lead); line-height: 1.5; }
.turn.student { justify-self: end; background: var(--sf-surface-2); }
/* a hands-free redo: the answer the student took back, and what the examiner said after it, stay visible but faded */
.turn.withdrawn { opacity: 0.6; border-style: dashed; }
.turn-who { margin: 0 0 var(--sf-space-2xs); color: var(--sf-text-3); font-size: var(--sf-fs-label); font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }
.turn-text { margin: 0; line-height: 1.55; overflow-wrap: anywhere; }
.recording-unavailable { font-size: var(--sf-fs-sm); color: var(--sf-text-3); margin: 10px 0 0; }
.audio-check { margin: var(--sf-space-xs) 0 0; padding: var(--sf-space-2xs) var(--sf-space-xs); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); border-radius: var(--sf-radius-sm); }
.unheard { display: grid; gap: var(--sf-space-sm); margin-top: var(--sf-space-md); }
.unheard h4 { margin: 0; }
.unheard-note { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.turn-move { margin: var(--sf-space-2xs) 0 0; color: var(--sf-text-3); font-size: var(--sf-fs-label); }
.turn-route { margin: var(--sf-space-xs) 0 0; padding-top: var(--sf-space-xs); border-top: var(--sf-rule) dashed var(--sf-note-line); color: var(--sf-note); font-size: var(--sf-fs-sm); }
@media (max-width: 600px) { .turn { max-width: 94%; } }

.turn { max-width: 94%; padding: 20px; }
.turn.avatar { border-left: 4px solid var(--sf-purple); }
.turn.student { background: var(--sf-surface); border-top: 3px solid var(--sf-gold); }
.turn-text { font-size: 16px; line-height: 1.65; }
@media (max-width: 650px) { .turn { max-width: 100%; padding: 16px; } }
</style>
