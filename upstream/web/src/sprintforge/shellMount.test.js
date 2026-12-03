// shellMount.test.js: SprintForgeShell.vue really mounted, with Vue itself, to prove one thing the other tests can
// only read from the source: when a professor sign-in ends, Professor View is hidden and NOT unmounted, so what a
// professor typed is still there after signing in again; and someone else who signs in gets a new view.
// No browser: the shell is compiled with @vue/compiler-sfc and rendered into plain objects through Vue's custom
// renderer. Professor View and the sign-in form are stand-ins; the shell's own template and script are the real ones.
// Skipped where the frontend packages are not installed (npm ci has not run).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import * as roleChoice from './roleChoice.js'

async function packages() {
  try {
    return { Vue: await import('vue'), sfc: await import('@vue/compiler-sfc') }
  } catch {
    return null
  }
}

// a DOM made of plain objects: enough for Vue to mount, patch, hide (v-show sets style.display) and remove
function plainDom(Vue) {
  const node = (kind, extra) => ({ kind, parent: null, children: [], style: {}, props: {}, ...extra })
  const detach = (child) => {
    if (!child.parent) return
    child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = null
  }
  return Vue.createRenderer({
    createElement: (tag) => node('element', { tag }),
    createText: (text) => node('text', { text }),
    createComment: (text) => node('comment', { text }),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.children = [node('text', { text })] },
    insert: (child, parent, anchor) => {
      detach(child)
      child.parent = parent
      const at = anchor ? parent.children.indexOf(anchor) : -1
      if (at < 0) parent.children.push(child)
      else parent.children.splice(at, 0, child)
    },
    remove: detach,
    parentNode: (target) => target.parent,
    nextSibling: (target) => (target.parent ? target.parent.children[target.parent.children.indexOf(target) + 1] || null : null),
    patchProp: (target, key, _before, value) => { target.props[key] = value }
  })
}

// SprintForgeShell.vue as a component object: its imports are replaced by the arguments given here
async function shellComponent({ Vue, sfc }, deps) {
  const file = await readFile(new URL('./SprintForgeShell.vue', import.meta.url), 'utf8')
  const { descriptor } = sfc.parse(file, { filename: 'SprintForgeShell.vue' })
  const compiled = sfc.compileScript(descriptor, { id: 'shell', inlineTemplate: true, templateOptions: { transformAssetUrls: false } })
  let code = compiled.content.replace(/import\.meta\.env\.VITE_SF_BOX/g, "'1'")
  const fromVue = []
  code = code.replace(/^import \{([^}]*)\} from ['"]vue['"];?$/gm, (_line, names) => { fromVue.push(names); return '' })
  code = code.replace(/^import .*$/gm, '').replace('export default', 'return')
  const vueNames = fromVue.join(',').split(',').map((name) => name.trim()).filter(Boolean).map((name) => name.replace(/\s+as\s+/, ': '))
  const header = `const { ${vueNames.join(', ')} } = Vue;\nconst { ${Object.keys(deps).join(', ')} } = deps;\n`
  return new Function('Vue', 'deps', header + code)(Vue, deps)
}

test('a sign-in that ends hides Professor View without unmounting it; another person gets a new one', async (t) => {
  const found = await packages()
  if (!found) return t.skip('the frontend packages are not installed')
  const { Vue } = found
  const ada = { username: 'ada', display_name: 'Ada Sample', is_test: false }
  const ben = { username: 'ben', display_name: 'Ben Example', is_test: false }
  const views = [] // every Professor View that was ever mounted, with the text "typed" into it
  let unmounted = 0
  let form = null
  const ProfessorView = Vue.defineComponent({
    setup() {
      const typed = Vue.ref('')
      views.push(typed)
      Vue.onBeforeUnmount(() => { unmounted += 1 })
      return () => Vue.h('div', { class: 'prof' }, typed.value)
    }
  })
  const ProfessorSignIn = Vue.defineComponent({
    props: { reason: String, kept: Boolean },
    emits: ['retry', 'signed-in'],
    setup(props, { emit }) {
      form = { props, emit }
      Vue.onBeforeUnmount(() => { form = null })
      return () => Vue.h('section', { class: 'signin' })
    }
  })
  const blank = Vue.defineComponent({ render: () => Vue.h('div') })
  const listeners = new Map()
  const sent = []
  const window = { location: { hash: '#/professor' }, addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener() {},
    dispatchEvent: (event) => sent.push(event.type), matchMedia: null, localStorage: { getItem: () => null, setItem() {} } }
  const deps = {
    ...roleChoice, professorSignIn: async () => ({ gate: true, signedIn: true, reason: null, account: ada, operator: false }),
    signOut: async () => true, api: { health: async () => ({ ok: true }) }, getMode: () => 'live',
    StudentView: blank, RoleChooser: blank, LiveSwitch: blank, ProfessorView, ProfessorSignIn, window,
    ProfessorSignUp: blank, signUpOffered: async () => false, // Create account: not part of this test
    document: { documentElement: { setAttribute() {} }, title: '' }, history: { replaceState() {} },
    setInterval: () => 0, clearInterval() {}
  }
  const shell = await shellComponent(found, deps)
  const root = { kind: 'element', tag: 'root', parent: null, children: [], style: {}, props: {} }
  const app = plainDom(Vue).createApp(shell)
  app.mount(root)
  const settle = async () => { await new Promise((done) => setTimeout(done)); await Vue.nextTick() }
  const shown = (el) => el.style.display !== 'none'
  const find = (el, name) => (el.props && el.props.class === name ? el : (el.children || []).map((child) => find(child, name)).find(Boolean))
  await settle()
  assert.equal(views.length, 1) // signed in as Ada: Professor View is up
  assert.ok(shown(find(root, 'prof')))
  views[0].value = 'What does a sprint review show the product owner?' // typed, not saved
  await settle()

  listeners.get('sf-signin-lost')() // the server restarted: a request was refused
  await settle()
  assert.ok(form, 'the sign-in form is on screen')
  assert.deepEqual([form.props.reason, form.props.kept], ['ended', true])
  assert.equal(unmounted, 0) // hidden, never unmounted
  assert.equal(shown(find(root, 'prof')), false)

  form.emit('signed-in', { account: ada, operator: false }) // Ada signs in again
  await settle()
  assert.equal(form, null)
  assert.deepEqual([views.length, unmounted], [1, 0]) // the very same view
  assert.equal(views[0].value, 'What does a sprint review show the product owner?')
  assert.equal(find(root, 'prof').children[0].text, 'What does a sprint review show the product owner?') // and it is on screen
  assert.ok(shown(find(root, 'prof')))
  assert.deepEqual(sent, ['sf-signin-back'])

  listeners.get('sf-signin-lost')()
  await settle()
  form.emit('signed-in', { account: ben, operator: false }) // someone else signs in on this browser
  await settle()
  assert.deepEqual([views.length, unmounted], [2, 1]) // Ada's view is gone, Ben has a new one
  assert.equal(views[1].value, '')
  assert.equal(find(root, 'prof').children[0].text, '')
  assert.deepEqual(sent, ['sf-signin-back'])
  app.unmount()
})

// Create account (2026-11-11, moved by the owner's test notes): the bare address shows the student start page; its
// Professor link opens the sign-in form; that form's "New here? Create account" (offered only when the server says
// so) opens the sign-up form in its place; "Already have an account? Sign in" goes back; when the account is made the
// shell opens Professor View for it, with the Professor address, without showing the sign-in form in between.
test('Create account goes from the sign-in form to the sign-up form to Professor View, signed in as the new account', async (t) => {
  const found = await packages()
  if (!found) return t.skip('the frontend packages are not installed')
  const { Vue } = found
  const zoe = { username: 'zoe.sample', display_name: 'zoe.sample', is_test: false }
  const seen = { chooser: null, signUp: null, form: null, signIn: 0, identity: [] }
  let statusChecks = 0
  const RoleChooser = Vue.defineComponent({
    props: { box: Boolean },
    emits: ['choose'],
    setup(props, { emit }) {
      seen.chooser = { props, emit }
      Vue.onBeforeUnmount(() => { seen.chooser = null })
      return () => Vue.h('section', { class: 'chooser' })
    }
  })
  const ProfessorSignUp = Vue.defineComponent({
    emits: ['signed-in', 'cancel'],
    setup(_props, { emit }) {
      seen.signUp = { emit }
      Vue.onBeforeUnmount(() => { seen.signUp = null })
      return () => Vue.h('section', { class: 'signup' })
    }
  })
  const ProfessorSignIn = Vue.defineComponent({
    props: { reason: String, kept: Boolean, signup: Boolean },
    emits: ['retry', 'signed-in', 'create-account'],
    setup(props, { emit }) {
      seen.signIn += 1
      seen.form = { props, emit }
      Vue.onBeforeUnmount(() => { seen.form = null })
      return () => Vue.h('section', { class: 'signin' })
    }
  })
  const ProfessorView = Vue.defineComponent({
    props: { identity: Object },
    setup(props) { seen.identity.push(props.identity); return () => Vue.h('div', { class: 'prof' }) }
  })
  const blank = Vue.defineComponent({ render: () => Vue.h('div') })
  const replaced = []
  const window = { location: { hash: '' }, addEventListener() {}, removeEventListener() {}, dispatchEvent() {}, matchMedia: null,
    localStorage: { getItem: () => null, setItem() {} } }
  const document = { documentElement: { setAttribute() {} }, title: '' }
  let offered = true
  const deps = {
    ...roleChoice, professorSignIn: async () => { statusChecks += 1; return { gate: true, signedIn: false, reason: 'missing' } },
    signOut: async () => true, api: { health: async () => ({ ok: true }) }, getMode: () => 'live',
    StudentView: blank, LiveSwitch: blank, RoleChooser, ProfessorSignUp, ProfessorSignIn, ProfessorView, window, document,
    signUpOffered: async () => offered,
    history: { replaceState: (_state, _title, url) => { replaced.push(url); if (typeof url === 'string') window.location.hash = url } },
    setInterval: () => 0, clearInterval() {}
  }
  const shell = await shellComponent(found, deps)
  const mount = () => {
    const root = { kind: 'element', tag: 'root', parent: null, children: [], style: {}, props: {} }
    const app = plainDom(Vue).createApp(shell)
    app.mount(root)
    return app
  }
  const settle = async () => { await new Promise((done) => setTimeout(done)); await Vue.nextTick() }

  let app = mount()
  await settle()
  assert.ok(seen.chooser, 'the bare address shows the start page')
  assert.equal('signup' in seen.chooser.props, false) // no Create account on the start page any more
  seen.chooser.emit('choose', 'professor')
  await settle()
  assert.equal(seen.chooser, null)
  assert.ok(seen.form, 'the Professor link opens the sign-in form')
  assert.equal(seen.form.props.signup, true) // the server offers web sign-up, so "New here? Create account" shows
  assert.equal(statusChecks, 1)
  seen.form.emit('create-account')
  await settle()
  assert.equal(seen.form, null)
  assert.ok(seen.signUp, 'the Create account form is on screen')
  assert.equal(document.title, 'SprintForge - Create account')
  assert.equal(window.location.hash, '#/professor')

  seen.signUp.emit('cancel') // Already have an account? Sign in
  await settle()
  assert.ok(seen.form)
  assert.equal(seen.signUp, null)
  assert.equal(document.title, 'SprintForge - Professor')
  seen.form.emit('create-account')
  await settle()

  seen.signUp.emit('signed-in', { account: zoe, operator: false }) // the server made the account and set the cookie
  await settle()
  assert.equal(seen.signUp, null)
  assert.equal(window.location.hash, '#/professor')
  assert.equal(document.title, 'SprintForge - Professor')
  assert.deepEqual(seen.identity, [{ name: 'zoe.sample', test: false, operator: false }]) // Professor View, as the new account
  assert.equal(seen.signIn, 2) // the sign-in form came back once (after Sign in), never after the account was made
  assert.equal(seen.form, null)
  assert.equal(statusChecks, 1) // and the shell did not ask the server again who is signed in
  app.unmount()

  // a server with web sign-up turned off: the form gets signup false, so the link is not drawn
  offered = false
  window.location.hash = '#/professor'
  app = mount()
  await settle()
  assert.equal(seen.form.props.signup, false)
  app.unmount()
})
