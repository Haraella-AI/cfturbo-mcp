import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { test } from 'node:test'

import {
  DEFAULTS,
  LOG_LEVELS,
  buildRegistration,
  normalizeConfig,
  preferBackgroundPython,
} from '../src/connection-config.js'

const PYTHON = 'C:/cfturbo-test-venv/python.exe'
const TEST_CONFIG = {
  ...DEFAULTS,
  cfturboExe: 'C:/apps/CFturbo.exe',
  simericsPlusExe: 'C:/apps/SimericsMP+.exe',
  simericsMpExe: 'C:/apps/SimericsMP.exe',
  startupTimeoutMs: 30000,
  toolCallTimeoutMs: 60000,
  logLevel: 'INFO',
}
const TEST_RUNTIME = {
  pythonExe: PYTHON,
  stateDir: resolve('C:/state'),
}

test('runtime config no longer declares python, source or state paths', () => {
  for (const field of ['pythonExe', 'serverRoot', 'stateDir']) {
    assert.equal(field in DEFAULTS, false)
  }
})

test('defaults produce one local stdio registration without a token', () => {
  const entry = buildRegistration(TEST_CONFIG, TEST_RUNTIME)
  assert.equal(entry.transport, 'stdio')
  assert.equal(entry.command, PYTHON)
  assert.ok(entry.args.includes('serve'))
  assert.ok(entry.args.includes('--stdio'))
  assert.ok(entry.args.includes('--state-dir'))
  assert.equal(entry.args[entry.args.indexOf('--state-dir') + 1], TEST_RUNTIME.stateDir)
  assert.equal(entry.cwd, TEST_RUNTIME.stateDir)
  assert.equal(entry.env.PYTHONUTF8, '1')
  assert.equal(entry.env.PYTHONIOENCODING, 'utf-8')
  assert.equal(entry.env.PYTHONPATH, undefined)
  assert.equal(entry.env.CFTURBO_TOKEN, undefined)
  assert.equal(entry.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
  assert.equal(entry.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  assert.equal(entry.args.includes('--threads'), false)
})

test('legacy python/source/state config values are ignored in favor of the runtime layout', () => {
  const entry = buildRegistration({
    ...TEST_CONFIG,
    pythonExe: 'C:/legacy/python.exe',
    serverRoot: 'C:/legacy/src',
    stateDir: 'C:/legacy/state',
  }, TEST_RUNTIME)
  assert.equal(entry.command, PYTHON)
  assert.equal(entry.cwd, TEST_RUNTIME.stateDir)
  assert.equal(entry.args[entry.args.indexOf('--state-dir') + 1], TEST_RUNTIME.stateDir)
  assert.equal(entry.env.PYTHONPATH, undefined)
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

test('volatile refs are read and values are normalized', () => {
  const config = {
    cfturboExe: { get: () => ' C:/apps/CFturbo.exe ' },
    simericsPlusExe: { get: () => ' C:/apps/SimericsMP+.exe ' },
    simericsMpExe: { get: () => ' C:/apps/SimericsMP.exe ' },
    startupTimeoutMs: { get: () => 9000 },
    toolCallTimeoutMs: { get: () => 45000 },
    logLevel: { get: () => 'debug' },
  }
  const entry = buildRegistration(config, {
    pythonExe: ' C:/venv/python.exe ',
    stateDir: resolve('C:/state'),
  })
  assert.equal(entry.command, 'C:/venv/python.exe')
  assert.equal(entry.env.PYTHONPATH, undefined)
  assert.equal(entry.args[entry.args.indexOf('--log-level') + 1], 'DEBUG')
  assert.equal(entry.cwd, resolve('C:/state'))
  assert.equal(entry.startupTimeoutMs, 9000)
  assert.equal(entry.args[entry.args.indexOf('--simerics-mp-exe') + 1], 'C:/apps/SimericsMP.exe')
  assert.equal(entry.args[entry.args.indexOf('--cfturbo-exe') + 1], 'C:/apps/CFturbo.exe')
})

test('blank app paths omit their arguments', () => {
  const entry = buildRegistration(
    { ...TEST_CONFIG, cfturboExe: '', simericsPlusExe: '', simericsMpExe: '' },
    TEST_RUNTIME,
  )
  assert.equal(entry.args.includes('--cfturbo-exe'), false)
  assert.equal(entry.args.includes('--simerics-plus-exe'), false)
  assert.equal(entry.args.includes('--simerics-mp-exe'), false)
})

test('timeouts clamp and invalid timeouts or log levels fall back safely', () => {
  const c = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: -1, toolCallTimeoutMs: 'bad', logLevel: 'LOUD' })
  assert.equal(c.startupTimeoutMs, 1000)
  assert.equal(c.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  assert.equal(c.logLevel, 'INFO')

  const low = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: 0, toolCallTimeoutMs: 999 })
  assert.equal(low.startupTimeoutMs, 1000)
  assert.equal(low.toolCallTimeoutMs, 1000)

  const high = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: 600001, toolCallTimeoutMs: 3600001 })
  assert.equal(high.startupTimeoutMs, 600000)
  assert.equal(high.toolCallTimeoutMs, 3600000)

  const truncated = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: 1500.9, toolCallTimeoutMs: '2500' })
  assert.equal(truncated.startupTimeoutMs, 1500)
  assert.equal(truncated.toolCallTimeoutMs, 2500)

  for (const level of LOG_LEVELS) {
    assert.equal(normalizeConfig({ ...TEST_CONFIG, logLevel: level.toLowerCase() }).logLevel, level)
  }
})

test('blank, null and invalid timeouts fall back to defaults instead of clamping to one', () => {
  for (const blank of [null, undefined, '', '   ']) {
    const c = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: blank, toolCallTimeoutMs: blank })
    assert.equal(c.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
    assert.equal(c.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
  }
  const bad = normalizeConfig({ ...TEST_CONFIG, startupTimeoutMs: 'bad', toolCallTimeoutMs: NaN })
  assert.equal(bad.startupTimeoutMs, DEFAULTS.startupTimeoutMs)
  assert.equal(bad.toolCallTimeoutMs, DEFAULTS.toolCallTimeoutMs)
})

test('the plugin ships no developer checkout paths', () => {
  for (const file of ['index.js', 'client.js', 'cordis.patch.yml', 'src/connection-config.js', 'src/runtime.js']) {
    const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8')
    assert.doesNotMatch(source, /D:[\\/]Documents[\\/]Workspace/)
  }
})
