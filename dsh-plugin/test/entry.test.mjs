import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'

import { DEFAULTS, SERVER, buildEntry, defaultStateDir, normalizeConfig, preferBackgroundPython } from '../entry.js'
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

test('Windows uses pythonw beside python.exe when the sibling exists', () => {
  assert.equal(
    preferBackgroundPython('C:\\venv\\Scripts\\python.exe', { platform: 'win32', fileExists: () => true }),
    'C:\\venv\\Scripts\\pythonw.exe',
  )
  assert.equal(
    preferBackgroundPython('C:/venv/Scripts/python.exe', { platform: 'win32', fileExists: () => true }),
    'C:/venv/Scripts/pythonw.exe',
  )
  assert.equal(
    preferBackgroundPython('C:\\venv\\Scripts\\python.exe', { platform: 'win32', fileExists: () => false }),
    'C:\\venv\\Scripts\\python.exe',
  )
  assert.equal(
    preferBackgroundPython('C:\\venv\\Scripts\\pythonw.exe', { platform: 'win32', fileExists: () => true }),
    'C:\\venv\\Scripts\\pythonw.exe',
  )
  assert.equal(
    preferBackgroundPython('C:\\venv\\Scripts\\python.exe', { platform: 'linux', fileExists: () => true }),
    'C:\\venv\\Scripts\\python.exe',
  )
})

test('buildEntry selects the installed pythonw sibling on Windows', (t) => {
  if (process.platform !== 'win32') return t.skip('Windows-only path selection')
  const dir = mkdtempSync(join(tmpdir(), 'cfturbo-plugin-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const python = join(dir, 'python.exe')
  const pythonw = join(dir, 'pythonw.exe')
  writeFileSync(python, '')
  writeFileSync(pythonw, '')
  assert.equal(buildEntry({ ...TEST_CONFIG, pythonExe: python }).command, pythonw)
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

test('timeouts clamp to 1000..max and the ineffective threads option is gone', () => {
  const c = normalizeConfig({ ...DEFAULTS, threads: 64, startupTimeoutMs: -1, toolCallTimeoutMs: 'bad', logLevel: 'LOUD' })
  assert.equal(c.startupTimeoutMs, 1000)
  assert.equal(c.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  assert.equal(c.logLevel, 'INFO')
  assert.equal(c.threads, undefined)
  assert.equal(buildEntry(TEST_CONFIG).args.includes('--threads'), false)

  const low = normalizeConfig({ ...DEFAULTS, startupTimeoutMs: 0, toolCallTimeoutMs: 999 })
  assert.equal(low.startupTimeoutMs, 1000)
  assert.equal(low.toolCallTimeoutMs, 1000)

  const high = normalizeConfig({ ...DEFAULTS, startupTimeoutMs: 600001, toolCallTimeoutMs: 3600001 })
  assert.equal(high.startupTimeoutMs, 600000)
  assert.equal(high.toolCallTimeoutMs, 3600000)

  const truncated = normalizeConfig({ ...DEFAULTS, startupTimeoutMs: 1500.9, toolCallTimeoutMs: '2500' })
  assert.equal(truncated.startupTimeoutMs, 1500)
  assert.equal(truncated.toolCallTimeoutMs, 2500)
})

test('blank, null and invalid timeouts fall back to defaults instead of clamping to 1', () => {
  for (const blank of [null, undefined, '', '   ']) {
    const c = normalizeConfig({ ...DEFAULTS, startupTimeoutMs: blank, toolCallTimeoutMs: blank })
    assert.equal(c.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
    assert.equal(c.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  }
  const bad = normalizeConfig({ ...DEFAULTS, startupTimeoutMs: 'bad', toolCallTimeoutMs: NaN })
  assert.equal(bad.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
  assert.equal(bad.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
})

test('stateDir default follows Python: LOCALAPPDATA/cfturbo-mcp, then ~/.cfturbo-mcp', () => {
  assert.equal(defaultStateDir({ LOCALAPPDATA: 'C:/Users/test/AppData/Local' }), resolve('C:/Users/test/AppData/Local/cfturbo-mcp'))
  assert.equal(defaultStateDir({}), join(homedir(), '.cfturbo-mcp'))
  assert.equal(
    defaultStateDir({ LOCALAPPDATA: 'C:/Users/test/AppData/Local', CFTURBO_MCP_STATE_DIR: ' D:/explicit ' }),
    'D:/explicit',
  )
  const empty = normalizeConfig({ ...DEFAULTS, stateDir: '' })
  assert.equal(empty.stateDir, resolve(DEFAULTS.stateDir))
})

test('host and client source are syntactically valid and client does not request credentials', () => {
  const host = readFileSync(new URL('../index.js', import.meta.url), 'utf8')
  const client = readFileSync(new URL('../client.js', import.meta.url), 'utf8')
  assert.match(host, /ctx\.mcpManager\.register\(SERVER, entry\)/)
  assert.match(host, /ctx\.on\('loader\/volatile-update', mount\)/)
  assert.match(host, /startupTimeoutMs: z\.number\(\)\.step\(1\)\.min\(1000\)\.max\(600000\)/)
  assert.match(host, /toolCallTimeoutMs: z\.number\(\)\.step\(1\)\.min\(1000\)\.max\(3600000\)/)
  assert.doesNotMatch(host, /GUI mesh building/)
  assert.doesNotMatch(client, /GUI meshing/)
  assert.match(client, /startupTimeoutMs: \{ min: 1000, max: 600000 \}/)
  assert.match(client, /toolCallTimeoutMs: \{ min: 1000, max: 3600000 \}/)
  assert.doesNotMatch(client, /credentials\.set/)
  assert.match(client, /plugins\.row\.config/)
  assert.match(client, /@local\/cfturbo-mcp-connection#cfturbo-mcp/)
})

test('locale descriptions describe 23 tools and the manual GUI mesh contract', () => {
  for (const lang of ['zh', 'en']) {
    const locale = JSON.parse(readFileSync(new URL(`../locale/${lang}.json`, import.meta.url), 'utf8'))
    const text = locale.meta.description
    assert.match(text, /23/)
    assert.doesNotMatch(text, /Milestone 6/)
    assert.doesNotMatch(text, /GUI meshing|GUI 建网格/)
  }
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
