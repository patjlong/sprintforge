<template>
  <section class="attainment" aria-label="Answer attainment review">
    <h3>Suggested coverage of your expected points (not a grade)</h3>
    <p class="fine">This is a suggestion only. Review the transcript and recording. You do all grading, outside SprintForge.</p>
    <p class="fine">How sure the examiner was when it chose each follow-up is shown in the transcript when you turn on the routing view. That number is not a confidence in this suggestion.</p>
    <p v-if="!criteria.length">No expected answer provided for this question or follow-up. Add the appropriate expected answer before starting a new exam.</p>
    <template v-else>
      <details><summary>Professor’s expected answer</summary><ul><li v-for="(point, i) in criteria" :key="i">{{ point }}</li></ul></details>
      <p v-if="current.attainment"><strong>{{ levels[current.attainment.level] || 'No criteria provided' }}</strong>: {{ current.attainment.explanation }}</p>
      <ul v-if="current.attainment?.points?.length" class="point-results">
        <li v-for="(point, i) in current.attainment.points" :key="i">
          <strong>{{ statuses[point.status] }}:</strong> {{ point.criterion }}
          <p>{{ point.reason }}</p><blockquote v-if="point.evidence">“{{ point.evidence }}”</blockquote>
        </li>
      </ul>
      <button class="sf-btn small suggestion-button" :disabled="busy || !finished" @click="generate">{{ busy ? 'Working…' : current.attainment ? 'Regenerate suggestion' : 'Generate suggestion' }}</button>
      <p v-if="!finished" class="fine">Finish the exam before generating suggestions.</p>
    </template>
    <p v-if="error" role="alert">{{ error }}</p>
  </section>
</template>

<script setup>
import { ref } from 'vue'
import { api } from './api.js'
const props = defineProps({ sessionId: String, turnIndex: Number, turn: Object, criteria: Array, finished: Boolean })
const emit = defineEmits(['updated'])
const current = ref(props.turn)
const busy = ref(false)
const error = ref('')
// The words say what was found in the transcript, never how good the answer was: a point can be "not found" because
// the speech was transcribed badly. The same words as COVERAGE and POINT_WORDS in controller/attainment.py (the export).
const levels = { demonstrated: 'Expected points found in the transcript', partial: 'Some expected points found in the transcript', not_demonstrated: 'No expected point found in the transcript', review: 'Needs your review' }
const statuses = { demonstrated: 'Found in the transcript', missing: 'Not found in the transcript', contradicted: 'Conflicts with the point', unclear: 'Unclear' }
async function run(request) {
  busy.value = true; error.value = ''
  try { const session = await request(); current.value = session.turns[props.turnIndex]; emit('updated', session) }
  catch (e) { error.value = e.message }
  finally { busy.value = false }
}
function generate() { return run(() => api.attainment(props.sessionId, props.turnIndex)) }
</script>

<style scoped>
.attainment { border-top: 1px solid var(--sf-line); margin-top: 14px; padding-top: 14px; display: grid; gap: 12px; }
h3 { font-size: 15px; margin: 0; }
p { margin: 0; line-height: 1.5; }
.fine { font-size: 12px; color: var(--sf-text-3); }
.suggestion-button { background: var(--sf-turn-avatar); }
.suggestion-button:hover:not(:disabled) { background: var(--sf-turn-avatar); border-color: var(--sf-accent-text); }
ul { padding-left: 20px; margin: 8px 0; }
.point-results li { margin-bottom: 10px; }
blockquote { margin: 4px 0 0; padding-left: 10px; border-left: 2px solid var(--sf-line); color: var(--sf-text-2); }
</style>
