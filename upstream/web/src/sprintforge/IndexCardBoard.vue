<!--
  IndexCardBoard.vue: the Index cards table, used by StudentView.vue over the examiner's stage. Up to 25 cards in a
  5 x 5 grid, dealt in random places each session by the server. Face down every card looks the same: a plain back
  with no number, like real index cards turned over on a table. The student clicks (or tabs to and presses Enter on)
  any face-down card while `choosing` is true; the card flips in place (emit 'flip' with its place number, which is
  never shown), then IndexCardFull.vue takes over the stage with its question. A finished card stays face up, greyed,
  with a check. A face-down card never carries its question (interview.py _board_public). Presentation only: never a grade.
-->
<template>
  <div class="table" :class="{ choosing, revealing: revealing != null, hc: highContrast }" role="group" aria-label="Index cards on the table">
    <p class="table-head" aria-live="polite">
      <span>{{ revealing != null ? 'Turning it over' : choosing ? 'Pick any card' : '' }}</span>
      <span class="count">{{ answered }} of {{ target }} done</span>
    </p>
    <div class="grid" :style="{ '--cols': cols }">
      <button
        v-for="(card, i) in cards"
        :key="card.number"
        class="card"
        :class="[card.state, { flipping: revealing === card.number }]"
        :disabled="!choosing || card.state !== 'down' || revealing != null"
        :aria-label="label(card, i)"
        @click="emit('flip', card.number)"
      >
        <span class="inner">
          <span class="face back" aria-hidden="true"><span class="mark"></span></span>
          <span class="face front" aria-hidden="true">
            <span class="rule"></span>
            <span class="text">{{ card.text }}</span>
            <!-- done is shown by words, a mark and a pattern, never by color alone (color-blind students) -->
            <span v-if="card.state === 'done'" class="done-tag">✓ Done</span>
          </span>
        </span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  cards: { type: Array, required: true }, // [{ number, state: 'down' | 'current' | 'done', text?, topic?, follow_up? }]
  choosing: { type: Boolean, default: false },
  answered: { type: Number, default: 0 },
  target: { type: Number, default: 0 },
  revealing: { type: Number, default: null }, // the card being turned over right now
  highContrast: { type: Boolean, default: false } // the student's own "High contrast cards" choice
})
const emit = defineEmits(['flip'])
// 25 cards make 5 x 5; a shorter question list makes a smaller, still square-ish table
const cols = computed(() => Math.min(5, Math.max(1, Math.ceil(Math.sqrt(props.cards.length)))))

// screen readers get the card's place on the table, since the cards themselves carry no number
function label(card, index) {
  const place = `row ${Math.floor(index / cols.value) + 1}, column ${(index % cols.value) + 1}`
  if (card.state === 'done') return `Card at ${place}, done`
  if (card.state === 'current') return `Card at ${place}, turned over`
  return `Turn over the card at ${place}`
}
</script>

<style scoped>
/* a table top over the stage; the cards are classic ruled index cards */
.table {
  position: absolute; inset: 0; display: grid; grid-template-rows: auto 1fr; gap: 6px;
  padding: clamp(8px, 2.2%, 18px); pointer-events: auto;
  background: radial-gradient(120% 90% at 50% 0%, rgba(69, 0, 132, 0.86), rgba(28, 8, 52, 0.94));
  animation: table-in var(--sf-dur-base, 260ms) var(--sf-ease-out, ease-out);
}
@keyframes table-in { from { opacity: 0; } to { opacity: 1; } }
.table-head {
  display: flex; justify-content: space-between; align-items: baseline; margin: 0; min-height: 1.4em;
  color: #fff; font-weight: 700; font-size: clamp(12px, 1.6vw, 16px); letter-spacing: 0.04em;
}
.table-head .count { color: #e7d9a6; font-weight: 600; font-variant-numeric: tabular-nums; }
.grid { display: grid; grid-template-columns: repeat(var(--cols), minmax(0, 1fr)); grid-auto-rows: 1fr; gap: clamp(4px, 1.1%, 10px); min-height: 0; }

.card { position: relative; padding: 0; border: 0; background: none; cursor: pointer; perspective: 700px; min-width: 0; min-height: 0; font: inherit; }
.card:disabled { cursor: default; }
.inner {
  position: absolute; inset: 0; display: block; transform-style: preserve-3d;
  transition: transform 520ms cubic-bezier(.2, .7, .2, 1);
}
.card.current .inner, .card.done .inner, .card.flipping .inner { transform: rotateY(180deg); }
.face { position: absolute; inset: 0; display: grid; border-radius: 4px; backface-visibility: hidden; -webkit-backface-visibility: hidden; overflow: hidden; box-shadow: 0 2px 6px rgba(0, 0, 0, 0.35); }
/* the plain back of an index card: cream stock with a faint weave, the same on every card */
.back { place-items: center; background: repeating-linear-gradient(135deg, #f6f1df 0 6px, #efe6c6 6px 12px); border: 2px solid #cbb677; }
.mark { width: 22%; aspect-ratio: 1; transform: rotate(45deg); border: 2px solid rgba(69, 0, 132, 0.35); border-radius: 2px; }
.front {
  transform: rotateY(180deg); align-content: start; padding: 0;
  background: repeating-linear-gradient(#fff 0 calc(1.25em - 1px), #b9d3ef calc(1.25em - 1px) 1.25em) #fff;
  color: #1d1830; font-size: clamp(7px, 0.85vw, 11px); line-height: 1.25;
}
.rule { display: block; height: 1.25em; border-bottom: 2px solid #e05a6a; margin-bottom: 0.15em; }
.text { padding: 0 6px; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; text-align: left; }
/* a finished card: full-strength text, a diagonal hatch over it and a dark "Done" band, so it reads as done in any
   color vision, in grayscale and in high contrast; nothing relies on the green or red alone */
.done-tag { position: absolute; left: 0; right: 0; bottom: 0; padding: 2px 0; text-align: center; background: #1d1830; color: #fff;
  font-weight: 800; font-size: clamp(8px, 1.1vw, 13px); letter-spacing: 0.06em; }
.card.done .front::after { content: ""; position: absolute; inset: 0; background: repeating-linear-gradient(135deg, transparent 0 7px, rgba(29, 24, 48, 0.16) 7px 9px); }

.card:not(:disabled):hover .back, .card:not(:disabled):focus-visible .back { border-color: #fff; }
.card:not(:disabled):hover .inner { transform: translateY(-3px); }
.card:focus-visible { outline: 3px solid #fff; outline-offset: 2px; border-radius: 6px; }

.card.flipping { z-index: 2; }
.card.flipping .inner { transform: rotateY(180deg) scale(1.12); }

@media (prefers-reduced-motion: reduce) {
  .inner { transition: none; }
  .table { animation: none; }
}
/* High contrast cards: chosen by the student on the exam screen, or asked for by their system's contrast setting.
   Plain white cards, heavy black borders, a black table, no stripes, tints or blue lines. */
.table.hc { background: #000; }
.hc .back { background: #fff; border: 3px solid #000; }
.hc .mark { border-color: #000; }
.hc .front { background: #fff; color: #000; }
.hc .card.done .front::after { background: repeating-linear-gradient(135deg, transparent 0 7px, rgba(0, 0, 0, 0.3) 7px 9px); }
.hc .done-tag { background: #000; }
.hc .table-head .count { color: #fff; }
@media (prefers-contrast: more) {
  .back { background: #fff; border: 3px solid #1d1830; }
  .mark { border-color: #1d1830; }
  .front { background: #fff; }
}
/* Windows high contrast: the system's own colors, with the borders kept so each card is still a card */
@media (forced-colors: active) {
  .face { border: 2px solid CanvasText; box-shadow: none; }
  .card:not(:disabled) .back { border-color: ButtonText; }
  .done-tag { background: CanvasText; color: Canvas; forced-color-adjust: none; }
}
</style>
