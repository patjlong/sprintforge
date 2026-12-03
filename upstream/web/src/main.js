// Linly-Talker-Stream (https://github.com/Kedreamix/Linly-Talker-Stream). Copyright [Linly-talker-stream@kedreamix]. Apache-2.0.
// Modified for SprintForge (2026-09-24): the URL hash picks the app; Bootstrap loads only for #/brainstorm.
// Two apps share this page. #/brainstorm is Pat's personal brainstorm console (the original UI, with
// Bootstrap now loaded from node_modules instead of a CDN). Everything else is the SprintForge
// interviewer: #/student and #/professor.
// 2026-10-13: box builds (VITE_SF_BOX=1, deploy/ubuntu/build_dist.py) leave the brainstorm console out. Vite
// replaces the flag at build time, so the branch below and its App.vue and Bootstrap chunks are not bundled.
import { createApp } from 'vue'

const BOX = import.meta.env.VITE_SF_BOX === '1'
const isBrainstorm = () => window.location.hash.startsWith('#/brainstorm')

async function mount() {
  if (!BOX && isBrainstorm()) {
    await import('bootstrap/dist/css/bootstrap.min.css')
    await import('bootstrap-icons/font/bootstrap-icons.css')
    await import('bootstrap/dist/js/bootstrap.bundle.min.js')
    const { default: App } = await import('./App.vue')
    document.title = 'Scrum DAWG Avatar Brainstorm'
    createApp(App).mount('#app')
  } else {
    const { default: Shell } = await import('./sprintforge/SprintForgeShell.vue')
    createApp(Shell).mount('#app')
  }
}

// Crossing between the two apps reloads the page so each keeps its own styles.
const startedInBrainstorm = !BOX && isBrainstorm()
window.addEventListener('hashchange', () => {
  if (!BOX && isBrainstorm() !== startedInBrainstorm) window.location.reload()
})

mount()
