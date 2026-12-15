import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test } from 'node:test'

import { DEFAULTS, SERVER, buildEntry, normalizeConfig } from '../entry.js'
const { apply } = await import('../index.js')
const PYTHON = 'C:/venv/python.exe'
const TEST_CONFIG = {
  ...DEFAULTS,
  pythonExe: PYTHON,
  serverRoot: '',
  stateDir: 'C:/state',
  cfturboExe: 'C:/apps/CFturbo.exe',
  simericsPlusExe: 'C:/apps/SimericsMP+.exe',
  simericsMpExe: 'C:/apps/SimericsMP.exe',
}

test('server namespace and package identity are stable', () => {
  assert.equal(SERVER, 'cfturbo')
  const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  assert.equal(pkg.name, '@local/cfturbo-mcp-connection')
  assert.equal(pkg.dsh.bundle.patch, './cordis.patch.yml')
  assert.equal(pkg.exports['./client'], './client.js')
  for (const required of ['index.js', 'entry.js', 'client.js', 'cordis.patch.yml', 'icon.svg', 'locale/*.json']) {
    assert.ok(pkg.files.includes(required), `package files must include ${required}`)
  }
})

test('defaults produce one local stdio registration', () => {
  const entry = buildEntry(TEST_CONFIG)
  assert.equal(entry.transport, 'stdio')
  assert.equal(entry.command, PYTHON)
  assert.ok(entry.args.includes('serve'))
  assert.ok(entry.args.includes('--stdio'))
  assert.ok(entry.args.includes('--state-dir'))
  assert.ok(entry.args.includes(resolve('C:/state')))
  assert.equal(entry.env.PYTHONUTF8, '1')
  assert.equal(entry.env.PYTHONPATH, undefined)
  assert.equal(entry.env.CFTURBO_TOKEN, undefined)
  assert.equal(entry.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
  assert.equal(entry.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
})

test('volatile refs are read and values are normalized', () => {
  const config = {
    pythonExe: { get: () => ' C:/venv/python.exe ' },
    stateDir: { get: () => 'C:/state' },
    serverRoot: { get: () => '' },
    cfturboExe: { get: () => ' C:/apps/CFturbo.exe ' },
    simericsPlusExe: { get: () => ' C:/apps/SimericsMP+.exe ' },
    simericsMpExe: { get: () => ' C:/apps/SimericsMP.exe ' },
    startupTimeoutMs: { get: () => 9000 },
    toolCallTimeoutMs: { get: () => 45000 },
    logLevel: { get: () => 'debug' },
  }
  const entry = buildEntry(config)
  assert.equal(entry.command, 'C:/venv/python.exe')
  assert.equal(entry.env.PYTHONPATH, undefined)
  assert.equal(entry.args[entry.args.indexOf('--log-level') + 1], 'DEBUG')
  assert.equal(entry.cwd, resolve('C:/state'))
  assert.equal(entry.startupTimeoutMs, 9000)
  assert.equal(entry.args[entry.args.indexOf('--simerics-mp-exe') + 1], 'C:/apps/SimericsMP.exe')
  assert.equal(entry.args[entry.args.indexOf('--cfturbo-exe') + 1], 'C:/apps/CFturbo.exe')
})

test('blank python interpreter disables registration', () => {
  assert.equal(buildEntry({ ...DEFAULTS, pythonExe: '' }), null)
})

test('timeouts are bounded and the ineffective threads option is gone', () => {
  const c = normalizeConfig({ ...DEFAULTS, threads: 64, startupTimeoutMs: -1, toolCallTimeoutMs: 'bad', logLevel: 'LOUD' })
  assert.equal(c.startupTimeoutMs, 1)
  assert.equal(c.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  assert.equal(c.logLevel, 'INFO')
  assert.equal(c.threads, undefined)
  assert.equal(buildEntry(TEST_CONFIG).args.includes('--threads'), false)
})

test('host and client source are syntactically valid and client does not request credentials', () => {
  const host = readFileSync(new URL('../index.js', import.meta.url), 'utf8')
  const client = readFileSync(new URL('../client.js', import.meta.url), 'utf8')
  assert.match(host, /ctx\.mcpManager\.register\(SERVER, entry\)/)
  assert.match(host, /ctx\.on\('loader\/volatile-update', mount\)/)
  assert.doesNotMatch(client, /credentials\.set/)
  assert.match(client, /plugins\.row\.config/)
  assert.match(client, /@local\/cfturbo-mcp-connection#cfturbo-mcp/)
})

test('apply registers through mcpManager and disposes before re-registration', () => {
  const calls = []
  const listeners = new Map()
  let cleanup = null
  const ctx = {
    mcpManager: {
      register(server, entry) {
        calls.push({ kind: 'register', server, entry })
        return () => calls.push({ kind: 'dispose', server })
      },
    },
    on(event, callback) { listeners.set(event, callback) },
    effect(factory) { cleanup = factory() },
  }
  const config = { ...TEST_CONFIG }
  apply(ctx, config)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].server, 'cfturbo')
  assert.equal(calls[0].entry.transport, 'stdio')
  assert.equal(calls[0].entry.command, PYTHON)
  assert.ok(listeners.has('loader/volatile-update'))

  // Unrelated event re-evaluates to the same snapshot and must not reconnect.
  listeners.get('loader/volatile-update')()
  assert.equal(calls.length, 1)

  config.startupTimeoutMs = 9000
  listeners.get('loader/volatile-update')()
  assert.deepEqual(calls.slice(1).map((item) => item.kind), ['dispose', 'register'])
  assert.equal(calls[2].entry.startupTimeoutMs, 9000)

  cleanup()
  assert.equal(calls.at(-1).kind, 'dispose')
})

test('a failed re-registration can recover by reverting to the old config', () => {
  const calls = []
  const listeners = new Map()
  let cleanup = null
  let failNext = false
  const ctx = {
    mcpManager: {
      register(server, entry) {
        calls.push({ kind: 'register', server, entry })
        if (failNext) {
          failNext = false
          throw new Error('name conflict')
        }
        return () => calls.push({ kind: 'dispose', server })
      },
    },
    on(event, callback) { listeners.set(event, callback) },
    effect(factory) { cleanup = factory() },
  }
  const config = { ...TEST_CONFIG }
  apply(ctx, config)
  failNext = true
  config.startupTimeoutMs = 9000
  listeners.get('loader/volatile-update')()
  assert.deepEqual(calls.slice(1).map((item) => item.kind), ['dispose', 'register'])

  // Reverting to the old config must actually call register again; the old
  // registration was disposed even though the failed snapshot equals `last`.
  config.startupTimeoutMs = TEST_CONFIG.startupTimeoutMs
  listeners.get('loader/volatile-update')()
  assert.deepEqual(calls.slice(3).map((item) => item.kind), ['register'])
  cleanup()
})

test('defaults are portable and blank app paths omit machine-specific arguments', () => {
  const entry = buildEntry({ ...TEST_CONFIG, cfturboExe: '', simericsPlusExe: '', simericsMpExe: '' })
  assert.equal(entry.args.includes('--cfturbo-exe'), false)
  assert.equal(entry.args.includes('--simerics-plus-exe'), false)
  assert.equal(entry.args.includes('--simerics-mp-exe'), false)
  for (const file of ['entry.js', 'client.js', 'cordis.patch.yml']) {
    const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8')
    assert.doesNotMatch(source, /D:[\\/]Documents[\\/]Workspace/)
  }
})

test('relative stateDir is resolved once to an absolute cwd and argument', () => {
  const entry = buildEntry({ ...TEST_CONFIG, stateDir: 'relative-state' })
  assert.equal(entry.cwd, resolve('relative-state'))
  assert.equal(entry.args[entry.args.indexOf('--state-dir') + 1], entry.cwd)
})
