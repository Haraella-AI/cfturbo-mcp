import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import vm from 'node:vm'

import { collect, createReactRuntime, findButton, textOf } from './_react.mjs'

const source = readFileSync(new URL('../client.js', import.meta.url), 'utf8')

function loadClient(React) {
  let registration
  vm.runInNewContext(source, {
    window: { __ModuleLoader__: { load(value) { registration = value } } },
  }, { filename: 'client.js' })
  const mod = registration.factory((specifier) => {
    if (specifier === 'react') return React
    throw new Error(`unexpected require: ${specifier}`)
  })
  return { registration, mod }
}

function createFormScope(initialState) {
  let snapshot = initialState
  let mutateImpl = async () => true
  const listeners = new Set()
  const calls = []
  return {
    getSnapshot: () => snapshot,
    subscribe(listener) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    async mutate(ops, revision) {
      calls.push({ ops, revision })
      return await mutateImpl(ops, revision)
    },
    setMutate(next) { mutateImpl = next },
    replace(next) { snapshot = next },
    update(next) {
      snapshot = next
      for (const listener of [...listeners]) listener()
    },
    calls,
  }
}

function mount(initialState = state()) {
  const runtime = createReactRuntime()
  const { registration, mod } = loadClient(runtime.React)
  const slots = []
  const requested = []
  const scope = createFormScope(initialState)
  let formId
  const ctx = {
    locale: {
      register: () => () => {},
      bind: () => (key) => key,
    },
    slots: {
      inject(name, callback) {
        requested.push(name)
        return callback()
      },
      register(options, component) {
        slots.push({ options, component })
        return () => {}
      },
    },
    configForms: {
      get(id) {
        formId = id
        return scope
      },
    },
    effect(setup) {
      return setup()
    },
  }
  mod.apply(ctx)
  return { registration, mod, slots, requested, runtime, page: slots[0].component, scope, formId }
}

function state(overrides = {}) {
  return {
    status: overrides.status || 'ready',
    value: {
      ...(overrides.valueExtra || {}),
    },
    base: {
      ...(overrides.baseExtra || {}),
    },
    user: {
      ...(overrides.userExtra || {}),
    },
    revision: overrides.revision ?? 7,
    writable: overrides.writable ?? true,
  }
}

const OWN_BUNDLE = {
  kind: 'bundle',
  pkg: { name: '@local/cfturbo-mcp-connection', enabled: true, rows: [] },
}

function renderPage(target, formState, mutate = async () => true) {
  if (formState !== undefined) target.scope.replace(formState)
  target.scope.setMutate(mutate)
  target.runtime.render(target.page, { subject: OWN_BUNDLE, t: key => key })
  return { scope: target.scope, calls: target.scope.calls }
}

function connectionInput(target, key) {
  return collect(target.runtime.tree, node => (node.type === 'input' || node.type === 'textarea')
    && node.props && node.props.id === `cfturbo-connection-${key}`)[0]
}

async function settle() {
  for (let i = 0; i < 6; i++) await Promise.resolve()
}

function plain(value) {
  return JSON.parse(JSON.stringify(value))
}

test('client registers only the connection settings section on the plugin page', () => {
  const { registration, mod, slots, requested, formId } = mount()
  assert.equal(registration.id, '@local/cfturbo-mcp-connection')
  assert.deepEqual([...mod.inject], ['slots', 'locale', 'configForms'])
  assert.deepEqual(requested, ['plugins.bundle.settings'])
  assert.equal(formId, 'cfturbo-mcp')
  assert.equal(slots.length, 1)
  assert.equal(slots[0].options.name, 'plugins.bundle.settings')
  assert.equal(slots[0].options.id, 'cfturbo-mcp-settings')
  assert.equal(slots[0].options.locale, 'cfturboMcpConfig')
  assert.equal(typeof slots[0].component, 'function')
})

test('plugin settings section renders connection fields with theme-token CSS and no tool switches', () => {
  const target = mount()
  renderPage(target, state())
  assert.equal(collect(target.runtime.tree, node => node.type === 'input' && node.props.type === 'checkbox').length, 0)
  assert.equal(collect(target.runtime.tree, node => node.props
    && node.props['data-cftmcp-tools-section'] === 'true').length, 0)
  const styles = collect(target.runtime.tree, node => node.type === 'style')
  assert.equal(styles.length, 1)
  assert.match(styles[0].children[0], /--dsw-alias-label-primary/)
  assert.match(styles[0].children[0], /\.cftmcp-field-label-group/)
  assert.match(styles[0].children[0], /--dsw-alias-bg-module-platform/)
  assert.doesNotMatch(styles[0].children[0], /cftmcp-checkbox|cftmcp-tool-list/)
  assert.ok(textOf(findButton(target.runtime.tree, 'save')))
})

test('override fields group the label and info icon together, with badges at the end', () => {
  const target = mount()
  renderPage(target, state({ userExtra: { cfturboExe: 'C:\\Custom\\CFturbo.exe' } }))
  const field = collect(target.runtime.tree, node => node.props
    && node.props['data-cftmcp-field'] === 'cfturboExe')[0]
  const head = collect(field, node => node.props && node.props.className === 'cftmcp-field-head')[0]
  assert.deepEqual(head.children.map(child => child.props.className), ['cftmcp-field-label-group', 'cftmcp-badges'])

  const labelGroup = head.children[0]
  assert.equal(labelGroup.children[0].type, 'label')
  assert.equal(labelGroup.children[0].props.htmlFor, 'cfturbo-connection-cfturboExe')
  const helpButton = labelGroup.children[1]
  assert.equal(helpButton.type, 'button')
  assert.equal(helpButton.props.className, 'cftmcp-help-button')
  const icon = collect(helpButton, node => node.type === 'svg')[0]
  assert.equal(icon.props.width, 12)
  assert.equal(icon.props.height, 12)
  assert.equal(collect(icon, node => node.type === 'circle').length, 1)

  const badges = head.children[1]
  const tag = collect(badges, node => node.props && node.props.className === 'cftmcp-tag')[0]
  assert.equal(tag.props['data-tone'], 'neutral')
  assert.equal(textOf(tag), 'overridden')
  const reset = collect(badges, node => node.type === 'button')[0]
  assert.equal(textOf(reset), 'resetField')
})

test('field help discloses the connection hint on demand', () => {
  const target = mount()
  renderPage(target, state())
  let field = collect(target.runtime.tree, node => node.props
    && node.props['data-cftmcp-field'] === 'cfturboExe')[0]
  const helpButton = collect(field, node => node.type === 'button' && node.props.className === 'cftmcp-help-button')[0]
  assert.equal(helpButton.props['aria-expanded'], false)
  assert.equal(collect(field, node => node.props && node.props.className === 'cftmcp-help').length, 0)

  target.runtime.batch(() => helpButton.props.onClick())
  field = collect(target.runtime.tree, node => node.props
    && node.props['data-cftmcp-field'] === 'cfturboExe')[0]
  const help = collect(field, node => node.props && node.props.className === 'cftmcp-help')[0]
  assert.equal(textOf(help), 'conn.cfturboExe.hint')
})

test('settings section renders nothing for other bundles', () => {
  const target = mount()
  renderPage(target)
  target.runtime.render(target.page, {
    subject: { kind: 'bundle', pkg: { name: '@acme/other', enabled: true, rows: [] } },
    t: key => key,
  })
  assert.equal(target.runtime.tree, null)
})

test('settings section follows accepted Host form updates', () => {
  const target = mount()
  renderPage(target, state())
  const next = state({
    revision: 8,
    baseExtra: { cfturboExe: 'C:\\Custom\\CFturbo.exe' },
    valueExtra: { cfturboExe: 'C:\\Custom\\CFturbo.exe' },
  })
  target.scope.update(next)
  assert.equal(connectionInput(target, 'cfturboExe').props.value, 'C:\\Custom\\CFturbo.exe')
})

test('connection settings render the six Host fields with their resolved values', () => {
  const target = mount()
  const baseExtra = {
    cfturboExe: 'C:\\Program Files\\CFturbo 2026.2.2\\CFturbo.exe',
    simericsPlusExe: 'C:\\Program Files\\Simerics\\SimericsMP+.exe',
    simericsMpExe: 'C:\\Program Files\\Simerics\\SimericsMP.exe',
    startupTimeoutMs: 45000,
    toolCallTimeoutMs: 90000,
    logLevel: 'DEBUG',
  }
  renderPage(target, state({ baseExtra, valueExtra: baseExtra }))
  assert.equal(connectionInput(target, 'cfturboExe').props.value, baseExtra.cfturboExe)
  assert.equal(connectionInput(target, 'simericsPlusExe').props.value, baseExtra.simericsPlusExe)
  assert.equal(connectionInput(target, 'simericsMpExe').props.value, baseExtra.simericsMpExe)
  assert.equal(connectionInput(target, 'startupTimeoutMs').props.value, '45000')
  assert.equal(connectionInput(target, 'toolCallTimeoutMs').props.value, '90000')
  assert.equal(connectionInput(target, 'logLevel').props.value, 'DEBUG')
  for (const removed of ['pythonExe', 'serverRoot', 'stateDir']) {
    assert.equal(connectionInput(target, removed), undefined)
  }
})

test('long path and log fields span the full row while the two timeouts stay paired', () => {
  const target = mount()
  renderPage(target, state())
  for (const key of ['cfturboExe', 'simericsPlusExe', 'simericsMpExe', 'logLevel']) {
    const field = collect(target.runtime.tree, node => node.props && node.props['data-cftmcp-field'] === key)[0]
    assert.ok(field.props.className.includes('cftmcp-field-wide'), `${key} must span the full row`)
  }
  for (const key of ['startupTimeoutMs', 'toolCallTimeoutMs']) {
    const field = collect(target.runtime.tree, node => node.props && node.props['data-cftmcp-field'] === key)[0]
    assert.equal(field.props.className.includes('cftmcp-field-wide'), false)
  }
})

test('saving connection settings writes only changed scalar fields and shows dirty feedback', async () => {
  const target = mount()
  const { calls } = renderPage(target, state())
  target.runtime.batch(() => connectionInput(target, 'cfturboExe').props.onChange({
    target: { value: 'D:\\Custom\\CFturbo.exe' },
  }))
  target.runtime.batch(() => connectionInput(target, 'startupTimeoutMs').props.onChange({
    target: { value: '45000' },
  }))
  target.runtime.batch(() => connectionInput(target, 'logLevel').props.onChange({
    target: { value: 'debug' },
  }))
  const save = findButton(target.runtime.tree, 'save')
  assert.equal(save.props.disabled, false)
  assert.ok(textOf(target.runtime.tree).includes('dirty'))
  target.runtime.batch(() => save.props.onClick())
  await settle()
  assert.deepEqual(plain(calls[0].ops), [
    { op: 'set', path: ['cfturboExe'], value: 'D:\\Custom\\CFturbo.exe' },
    { op: 'set', path: ['startupTimeoutMs'], value: 45000 },
    { op: 'set', path: ['logLevel'], value: 'DEBUG' },
  ])
  assert.equal(target.runtime.focused.props['data-kind'], 'status')
  assert.equal(textOf(target.runtime.focused), 'saved')
})

test('blank optional paths save as empty strings instead of failing validation', async () => {
  const target = mount()
  const baseExtra = { cfturboExe: 'C:\\Custom\\CFturbo.exe' }
  const { calls } = renderPage(target, state({ baseExtra, valueExtra: baseExtra }))
  target.runtime.batch(() => connectionInput(target, 'cfturboExe').props.onChange({
    target: { value: '   ' },
  }))
  const save = findButton(target.runtime.tree, 'save')
  assert.equal(save.props.disabled, false)
  target.runtime.batch(() => save.props.onClick())
  await settle()
  assert.deepEqual(plain(calls[0].ops), [{ op: 'set', path: ['cfturboExe'], value: '' }])
})

test('invalid numbers and log levels block the save without calling mutate', () => {
  const target = mount()
  const { calls } = renderPage(target, state())
  target.runtime.batch(() => connectionInput(target, 'startupTimeoutMs').props.onChange({ target: { value: '10' } }))
  assert.equal(findButton(target.runtime.tree, 'save').props.disabled, true)
  assert.ok(textOf(target.runtime.tree).includes('invalidNumber'))
  assert.equal(calls.length, 0)

  target.runtime.batch(() => connectionInput(target, 'startupTimeoutMs').props.onChange({ target: { value: '30000' } }))
  target.runtime.batch(() => connectionInput(target, 'logLevel').props.onChange({ target: { value: 'LOUD' } }))
  assert.equal(findButton(target.runtime.tree, 'save').props.disabled, true)
  assert.ok(textOf(target.runtime.tree).includes('invalidLogLevel'))
  assert.equal(calls.length, 0)
})

test('restoring defaults clears connection overrides', async () => {
  const target = mount()
  const overridden = state({
    userExtra: {
      cfturboExe: 'C:\\Custom\\CFturbo.exe',
      startupTimeoutMs: 45000,
    },
  })
  const { calls } = renderPage(target, overridden)
  for (const key of ['cfturboExe', 'startupTimeoutMs']) {
    const field = collect(target.runtime.tree, node => node.props && node.props['data-cftmcp-field'] === key)[0]
    const reset = collect(field, node => node.type === 'button' && textOf(node).includes('resetField'))[0]
    assert.ok(reset, `field ${key} must offer a reset`)
    target.runtime.batch(() => reset.props.onClick())
  }
  target.runtime.batch(() => findButton(target.runtime.tree, 'save').props.onClick())
  await settle()
  assert.deepEqual(plain(calls[0].ops), [
    { op: 'unset', path: ['cfturboExe'] },
    { op: 'unset', path: ['startupTimeoutMs'] },
  ])
})

test('settings section reports an unavailable Host form', () => {
  const target = mount()
  renderPage(target, { ...state(), status: 'unavailable' })
  assert.ok(textOf(target.runtime.tree).includes('unavailable'))
})

test('summary view describes the connection settings section', () => {
  const target = mount()
  renderPage(target, state())
  target.runtime.render(target.page, { subject: OWN_BUNDLE, view: 'summary', t: key => key })
  assert.equal(textOf(target.runtime.tree), 'summary')
})
