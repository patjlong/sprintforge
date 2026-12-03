<!--
  RoleChooser.vue: the start page the bare address shows (launcher card, 2026-11-09; the launcher notes are in the
  docs folder). SprintForgeShell.vue mounts it when the URL has no #/student or #/professor, so the address Pat
  bookmarks carries no role and no credential. It emits choose('student' | 'professor').
  2026-11-11 (owner's test notes): the page is about the student. One large Student button with a small inline icon
  and "Take your oral exam", centered. Professor is a small, quiet link at the bottom of the page. Create account is
  not here any more: it sits under the form on the professor sign-in page (ProfessorSignIn.vue).
  box: true on box builds (VITE_SF_BOX=1), where Professor needs a sign-in (a professor account, 2026-11-10, or
  the team's one-time ticket); false on the laptop's Vite page, which has no professor gate at all and says so
  (single-user development copy). Students read this page too, so it names no desktop shortcut and no docs file.
  The Student button comes first in the page, then the Professor link, so the keyboard order is the visual order.
-->
<template>
  <section class="chooser" aria-labelledby="chooser-title">
    <div class="student-area">
      <h1 id="chooser-title">Welcome to SprintForge</h1>
      <button type="button" class="student" @click="emit('choose', 'student')">
        <svg class="student-icon" viewBox="0 0 64 64" aria-hidden="true" focusable="false">
          <path class="cap-top" d="M32 10 4 24l28 14 28-14Z" />
          <path class="cap-base" d="M16 33v11c0 4 7 9 16 9s16-5 16-9V33l-16 8Z" />
          <path class="cap-tassel" d="M57 27v18" />
        </svg>
        <span class="student-name">Student</span>
        <span class="student-note">Take your oral exam</span>
      </button>
    </div>
    <div class="professor-area">
      <p class="note warn" v-if="!box">
        This is the single-user development copy on this laptop. It has no professor sign-in, so anyone using
        this computer can open Professor. Never let a student use this laptop's session; give students the
        class server address instead.
      </p>
      <button type="button" class="professor" @click="emit('choose', 'professor')">{{ box ? 'Professor sign in' : 'Professor' }}</button>
    </div>
  </section>
</template>

<script setup>
defineProps({ box: { type: Boolean, default: false } })
const emit = defineEmits(['choose'])
</script>

<style scoped>
/* fills the space under the header, so Professor sits at the bottom of the page and Student in the middle */
.chooser {
  max-width: 720px;
  min-height: calc(100vh - 220px);
  margin: 0 auto;
  display: grid;
  grid-template-rows: 1fr auto;
  gap: var(--sf-space-lg);
}
.student-area { display: grid; align-content: center; justify-items: center; gap: var(--sf-space-lg); padding-top: var(--sf-space-lg); text-align: center; }
h1 { margin: 0; font-family: var(--sf-font-display); font-size: var(--sf-fs-h1); font-weight: 400; color: var(--sf-text); }
.student {
  display: grid;
  justify-items: center;
  gap: var(--sf-space-xs);
  width: min(440px, 100%);
  padding: var(--sf-space-xl) var(--sf-space-lg);
  border: var(--sf-rule-heavy) solid var(--sf-accent);
  border-radius: var(--sf-radius);
  background: var(--sf-surface);
  color: var(--sf-text);
  font: inherit;
  cursor: pointer;
  transition: border-color var(--sf-dur-fast) var(--sf-ease-out), background-color var(--sf-dur-fast) var(--sf-ease-out);
}
.student:hover { background: var(--sf-surface-2); }
.student:focus-visible { outline: 3px solid var(--sf-focus); outline-offset: 3px; }
.student-icon { width: 84px; height: 84px; color: var(--sf-accent-text); }
.student-icon path { stroke: currentColor; stroke-width: 3; stroke-linejoin: round; stroke-linecap: round; }
.student-icon .cap-top { fill: currentColor; }
.student-icon .cap-base { fill: none; }
.student-icon .cap-tassel { fill: none; }
.student-name { font-size: 32px; font-weight: 700; color: var(--sf-accent-text); line-height: 1.1; }
.student-note { color: var(--sf-text-2); font-size: var(--sf-fs-lead); }
.professor-area { display: grid; justify-items: center; gap: var(--sf-space-sm); padding-bottom: var(--sf-space-md); }
/* small and quiet: a way in for the professor, not a second role card */
.professor {
  padding: var(--sf-space-2xs) var(--sf-space-xs);
  border: 0;
  background: transparent;
  color: var(--sf-text-2);
  font: inherit;
  font-size: var(--sf-fs-sm);
  text-decoration: underline;
  cursor: pointer;
}
.professor:hover { color: var(--sf-accent-text); }
.professor:focus-visible { outline: 2px solid var(--sf-focus); outline-offset: 2px; }
.note { margin: 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); line-height: 1.5; }
.note.warn { padding: var(--sf-space-sm) var(--sf-space-md); border-left: var(--sf-rule-heavy) solid var(--sf-gold); background: var(--sf-note-bg); color: var(--sf-note); text-align: left; }
@media (max-height: 800px) { .chooser { min-height: calc(100vh - 200px); } .student-icon { width: 64px; height: 64px; } .student { padding: var(--sf-space-lg); } }
</style>
