import assert from 'node:assert/strict'
import { readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { test } from 'node:test'

import { Config, applyWithRuntime, inject, name } from '../index.js'
import { PACKAGE_NAME, PLUGIN_NAME, SERVER_NAME, TOOL_PREFIX } from '../src/constants.js'
import { DEFAULTS } from '../src/connection-config.js'
import { makeAgent, makeHost } from './_helpers.mjs'

const root = new URL('../', import.meta.url)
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

function read(relative) {
  return readFileSync(new URL(relative, root), 'utf8')
}

function officialTools(rawNames) {
  return rawNames.map(toolName => ({
    name: `${TOOL_PREFIX}${toolName}`,
    description: toolName,
    parameters: {},
  }))
}

test('bundle manifest points at Host and Client entries and supported DSH range', () => {
  const pkg = JSON.parse(read('package.json'))
  assert.equal(pkg.name, PACKAGE_NAME)
  assert.equal(pkg.type, 'module')
  assert.equal(pkg.dsh.bundle.patch, './cordis.patch.yml')
  assert.equal(pkg.exports['.'].default, './index.js')
  assert.equal(pkg.exports['.'].types, './types/index.d.ts')
  assert.equal(pkg.exports['./client'], './client.js')
  assert.equal(pkg.exports['./package.json'], './package.json')
  assert.equal(pkg.dsh.client.platform, 'web')
  assert.deepEqual(pkg.dsh.client.inject, [
    '@deepseek-ai/dsh-client-ui-plugin-manager',
    '@deepseek-ai/dsh-client-ui-settings',
  ])
  assert.equal(pkg.dependencies['@deepseek-ai/schemastery'], '~3.21.0')
  assert.equal(pkg.engines.dsh, '^0.4.0-rc.1')
  assert.doesNotMatch(pkg.description, /per-tool switch/i)
  for (const required of ['index.js', 'client.js', 'src', 'types', 'cordis.patch.yml', 'docs', 'icon.svg', 'README.md', 'LICENSE']) {
    assert.ok(pkg.files.includes(required), `files must include ${required}`)
  }
})

test('bundle inserts only the plugin row and keeps its stable id', () => {
  const patch = read('cordis.patch.yml')
  assert.match(patch, /id:\s*cfturbo-mcp\b/)
  assert.match(patch, /name:\s*'@local\/cfturbo-mcp-connection'/)
  assert.doesNotMatch(patch, /dsh-mcp-manager\/server|cfturbo-mcp-server/)
})

test('metadata files and original SVG icon are present and valid', () => {
  const zh = JSON.parse(read('locale/zh.json'))
  const en = JSON.parse(read('locale/en.json'))
  assert.ok(zh.meta.title && zh.meta.description && zh.meta.detail === 'docs/DETAIL.md')
  assert.ok(en.meta.title && en.meta.description && en.meta.detail === 'docs/DETAIL.md')
  assert.ok(read('docs/DETAIL.md').length > 100)
  const icon = read('icon.svg')
  assert.match(icon, /^<svg[^>]+xmlns="http:\/\/www\.w3\.org\/2000\/svg"/)
  assert.ok(statSync(new URL('icon.svg', root)).size < 256 * 1024)
})

test('Host Config schema exposes only volatile application, timeout and log settings', () => {
  assert.ok(Config, 'schemastery is imported as a normal package dependency')
  const resolved = Config({})
  for (const field of ['cfturboExe', 'simericsPlusExe', 'simericsMpExe']) {
    assert.equal(typeof resolved[field].get, 'function', `${field} must be volatile`)
    assert.equal(resolved[field].get(), DEFAULTS[field])
  }
  for (const field of ['startupTimeoutMs', 'toolCallTimeoutMs', 'logLevel']) {
    assert.equal(typeof resolved[field].get, 'function', `${field} must be volatile`)
    assert.equal(resolved[field].get(), DEFAULTS[field])
  }
  const serialized = JSON.stringify(Config.toJSON())
  for (const removed of ['pythonExe', 'serverRoot', 'stateDir', 'tools']) {
    assert.equal(removed in resolved, false)
    assert.equal(serialized.includes(`"${removed}"`), false)
  }
})

test('Config rejects invalid values instead of silently coercing them', () => {
  assert.throws(() => Config({ startupTimeoutMs: 10 }))
  assert.throws(() => Config({ startupTimeoutMs: 600001 }))
  assert.throws(() => Config({ toolCallTimeoutMs: '60000' }))
  assert.throws(() => Config({ logLevel: 'debug' }))
  assert.throws(() => Config({ logLevel: 'LOUD' }))
})

test('Host entry registers the local MCP server using the injected runtime and publishes the service', async () => {
  const a = makeAgent('agent-a')
  const host = makeHost({
    agents: [a],
    officialTools: officialTools(['env_preflight', 'sim_run', 'future-tool']),
  })
  applyWithRuntime(host.ctx, TEST_CONFIG, TEST_RUNTIME)

  assert.equal(name, PLUGIN_NAME)
  assert.equal(PLUGIN_NAME, 'cfturbo-mcp')
  assert.deepEqual(inject, ['mcpManager', 'tools'])
  assert.equal(host.registrations.length, 1)
  assert.equal(host.registrations[0].name, SERVER_NAME)
  const entry = host.registrations[0].entry
  assert.equal(entry.transport, 'stdio')
  assert.equal(entry.command, PYTHON)
  assert.ok(entry.args.includes('serve'))
  assert.ok(entry.args.includes('--stdio'))
  assert.equal(entry.args[entry.args.indexOf('--state-dir') + 1], TEST_RUNTIME.stateDir)
  assert.equal(entry.cwd, TEST_RUNTIME.stateDir)
  assert.equal(entry.startupTimeoutMs, TEST_CONFIG.startupTimeoutMs)
  assert.equal(entry.toolCallTimeoutMs, TEST_CONFIG.toolCallTimeoutMs)

  assert.equal(a.restrictions.length, 0)
  assert.equal(host.guards.length, 0)

  const provided = host.provided.find(entry => entry.serviceName === 'cfturbo')
  assert.ok(provided)
  assert.equal(provided.value.apiVersion, 1)
  const listed = provided.value.listTools().map(tool => tool.name)
  assert.deepEqual(listed, ['env_preflight', 'sim_run', 'future-tool'])
})

test('Host entry registers the live connection on the plugin page through connectorAccounts', () => {
  const servers = [{
    name: SERVER_NAME,
    configured: true,
    status: { state: 'connected', toolCount: 23, connectedAt: 1 },
  }]
  const host = makeHost({ agents: [], officialTools: [], servers })
  applyWithRuntime(host.ctx, TEST_CONFIG, TEST_RUNTIME)

  assert.equal(host.connectorRegistrations.length, 1)
  const registration = host.connectorRegistrations[0]
  assert.equal(registration.key, PACKAGE_NAME)
  assert.equal(registration.packageName, PACKAGE_NAME)
  assert.deepEqual(registration.operations.map(operation => operation.kind), ['retry'])
  assert.equal(registration.copy.title.en, 'CFturbo design control')
  const display = registration.present(registration.source.snapshot())
  assert.equal(display.phase, 'connected')
  assert.equal(display.status.en, 'Connected')
  assert.equal(display.detail.en, '23 MCP tools loaded upstream.')
})

test('a Host without connectorAccounts still registers the MCP connection', () => {
  const host = makeHost({ agents: [], officialTools: [], connectorAccounts: false })
  applyWithRuntime(host.ctx, TEST_CONFIG, TEST_RUNTIME)
  assert.equal(host.registrations.length, 1)
  assert.equal(host.connectorRegistrations.length, 0)
})

test('connection overrides from Config are passed through to mcpManager.register', () => {
  const host = makeHost({ agents: [], officialTools: [] })
  applyWithRuntime(host.ctx, {
    ...TEST_CONFIG,
    cfturboExe: 'D:\\Custom\\CFturbo.exe',
    simericsPlusExe: 'D:\\Custom\\SimericsMP+.exe',
    simericsMpExe: 'D:\\Custom\\SimericsMP.exe',
    startupTimeoutMs: 45000,
    toolCallTimeoutMs: 90000,
    logLevel: 'DEBUG',
  }, TEST_RUNTIME)
  const entry = host.registrations[0].entry
  assert.equal(entry.startupTimeoutMs, 45000)
  assert.equal(entry.toolCallTimeoutMs, 90000)
  assert.equal(entry.args[entry.args.indexOf('--log-level') + 1], 'DEBUG')
  assert.equal(entry.args[entry.args.indexOf('--cfturbo-exe') + 1], 'D:\\Custom\\CFturbo.exe')
  assert.equal(entry.args[entry.args.indexOf('--simerics-plus-exe') + 1], 'D:\\Custom\\SimericsMP+.exe')
  assert.equal(entry.args[entry.args.indexOf('--simerics-mp-exe') + 1], 'D:\\Custom\\SimericsMP.exe')
})

test('volatile connection changes rebuild only the MCP registration', () => {
  const host = makeHost({ agents: [makeAgent('agent-a')], officialTools: officialTools(['env_preflight']) })
  const config = { ...TEST_CONFIG }
  applyWithRuntime(host.ctx, config, TEST_RUNTIME)
  assert.equal(host.registrations.length, 1)
  assert.equal(host.guards.length, 0)

  host.emit('loader/volatile-update')
  assert.equal(host.registrations.length, 1)

  config.cfturboExe = 'D:\\Custom\\CFturbo.exe'
  host.emit('loader/volatile-update')
  assert.equal(host.registrations.length, 2)
  assert.equal(host.registrations[0].disposed, true)
  assert.equal(
    host.registrations[1].entry.args[host.registrations[1].entry.args.indexOf('--cfturbo-exe') + 1],
    'D:\\Custom\\CFturbo.exe',
  )

  config.startupTimeoutMs = 45000
  host.emit('loader/volatile-update')
  assert.equal(host.registrations.length, 3)
  assert.equal(host.registrations[2].entry.startupTimeoutMs, 45000)
  assert.equal(host.guards.length, 0)
})

test('a rejected connection hot update restores the previous registration', () => {
  const host = makeHost({ agents: [], officialTools: [] })
  const register = host.ctx.mcpManager.register
  let rejectNext = false
  host.ctx.mcpManager.register = (serverName, entry) => {
    if (rejectNext) {
      rejectNext = false
      throw new Error('simulated name conflict')
    }
    return register(serverName, entry)
  }
  const config = { ...TEST_CONFIG }
  applyWithRuntime(host.ctx, config, TEST_RUNTIME)
  assert.equal(host.registrations.length, 1)

  config.cfturboExe = 'D:\\Rejected\\CFturbo.exe'
  rejectNext = true
  host.emit('loader/volatile-update')
  assert.equal(host.registrations.length, 2)
  assert.equal(
    host.registrations[1].entry.args[host.registrations[1].entry.args.indexOf('--cfturbo-exe') + 1],
    'C:/apps/CFturbo.exe',
  )
  host.cleanup()
  assert.equal(host.registrations[1].disposed, true)
})
