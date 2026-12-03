<!--
  IndexCardFull.vue: the turned-over index card, filling the examiner's stage in Index cards mode. Used by
  StudentView.vue in the stage's overlay layer while the student answers the card and its follow-up, so the question
  is large and stays in view; the examiner keeps talking (voice and caption) behind it. The follow-up appears on the
  card, under the question, once the examiner asks it (interview.py _board_public). Presentation only: never a grade.
-->
<template>
  <div class="takeover" :class="{ hc: highContrast, large }" role="region" aria-label="Your card">
    <article class="index-card">
      <header class="card-top">
        <span class="topic">{{ card.topic || 'Your card' }}</span>
        <span class="count"><span v-if="status" class="state" :class="{ turn: status === 'Your turn' }">{{ status }}</span>Card {{ position }} of {{ target }}</span>
      </header>
      <p class="question">{{ card.text }}</p>
      <transition name="follow">
        <div v-if="card.follow_up" class="follow">
          <span class="follow-label">Follow-up</span>
          <p class="follow-text">{{ card.follow_up }}</p>
        </div>
      </transition>
    </article>
  </div>
</template>

<script setup>
defineProps({
  card: { type: Object, required: true }, // { text, topic?, follow_up? }
  position: { type: Number, default: 1 }, // which card this is in the exam (1 of 5), not its place on the table
  target: { type: Number, default: 1 },
  status: { type: String, default: '' }, // the stage's own label (Speaking, Your turn), which this card covers
  highContrast: { type: Boolean, default: false }, // the student's "High contrast cards" choice
  large: { type: Boolean, default: false } // the student's "Larger card text" choice
})
</script>

<style scoped>
/* the whole stage becomes the desk with one card on it */
.takeover {
  position: absolute; inset: 0; display: grid; place-items: center; pointer-events: auto;
  padding: clamp(10px, 3.5%, 28px);
  background: radial-gradient(120% 90% at 50% 0%, rgba(69, 0, 132, 0.9), rgba(28, 8, 52, 0.96));
}
/* a 5 x 3 ruled index card: red header rule, pale blue lines, grows out of the table like it was picked up */
.index-card {
  --line: clamp(26px, 5.6cqw, 54px);
  height: 100%; width: auto; max-width: 100%; aspect-ratio: 5 / 3; /* as big as the stage allows, keeping card shape */
  display: grid; grid-template-rows: auto 1fr auto; overflow: hidden;
  border-radius: 6px; box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  color: #1d1830; background: repeating-linear-gradient(#fff 0 calc(var(--line) - 1px), #b9d3ef calc(var(--line) - 1px) var(--line)) #fff;
  animation: pick-up 460ms cubic-bezier(.2, .7, .2, 1);
}
@keyframes pick-up { from { transform: perspective(900px) rotateY(80deg) scale(0.3); opacity: 0.2; } to { transform: none; opacity: 1; } }
.card-top {
  display: flex; justify-content: space-between; align-items: center; gap: 8px; min-height: var(--line);
  padding: 0 clamp(10px, 3cqw, 22px); background: #fff; border-bottom: 3px solid #e05a6a;
  font-size: clamp(11px, 1.9cqw, 15px); font-weight: 700;
}
.topic { color: #450084; letter-spacing: 0.04em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.count { display: flex; align-items: center; gap: 8px; color: #4f4960; font-variant-numeric: tabular-nums; flex: none; }
/* Speaking is dark with light text, Your turn is light with dark text and a border: different in brightness and in
   words, so the two never depend on telling purple from gold */
.state { padding: 1px 8px; border-radius: 999px; background: #450084; color: #fff; font-size: 0.9em; }
.state.turn { background: #f3ecd2; color: #1d1830; box-shadow: inset 0 0 0 2px #1d1830; }
.question {
  margin: 0; padding: 0 clamp(10px, 3cqw, 22px); align-self: start; overflow: auto;
  font-family: var(--sf-font-display, Georgia, serif); font-size: clamp(17px, 4.3cqw, 42px); line-height: var(--line);
}
.follow { padding: 0 clamp(10px, 3cqw, 22px) 6px; border-top: 2px dashed #cbb677; background: rgba(243, 236, 210, 0.7); }
.follow-label { display: block; font-size: clamp(10px, 1.6cqw, 13px); font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: #5b4a12; line-height: 1.8; }
.follow-text { margin: 0; font-family: var(--sf-font-display, Georgia, serif); font-size: clamp(15px, 3.2cqw, 30px); line-height: 1.35; }
.follow-enter-active { transition: opacity 300ms, transform 300ms; }
.follow-enter-from { opacity: 0; transform: translateY(8px); }
@media (prefers-reduced-motion: reduce) { .index-card { animation: none; } .follow-enter-active { transition: none; } }
@media (prefers-contrast: more) { .index-card { background: #fff; outline: 3px solid #1d1830; } .follow { border-top-style: solid; border-top-color: #1d1830; } }
/* High contrast cards (the student's choice): black desk, plain white card, black text and rules */
.takeover.hc { background: #000; }
.hc .index-card { background: #fff; color: #000; outline: 3px solid #fff; }
.hc .card-top { border-bottom-color: #000; }
.hc .topic, .hc .count { color: #000; }
.hc .follow { background: #fff; border-top: 3px solid #000; }
.hc .follow-label { color: #000; }
/* Larger card text (the student's choice): about a third bigger; a long question scrolls inside the card */
.takeover.large .index-card { --line: clamp(32px, 7.4cqw, 70px); }
.takeover.large .question { font-size: clamp(22px, 5.7cqw, 56px); }
.takeover.large .follow-text { font-size: clamp(19px, 4.2cqw, 40px); }
@media (forced-colors: active) { .index-card { border: 2px solid CanvasText; } .state { border: 1px solid CanvasText; } }
</style>
