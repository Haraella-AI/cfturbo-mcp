import assert from 'node:assert/strict'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'

import {
  PLUGIN_ROOT,
  RUNTIME_DIR_NAME,
  findProjectRoot,
  resolveStateDir,
  resolveVenvPython,
  runtimeLayout,
} from '../src/runtime.js'

test('state directory lives under DSH_HOME/dsh-runtimes/cfturbo-mcp', () => {
  assert.equal(RUNTIME_DIR_NAME, 'cfturbo-mcp')
  assert.equal(
    resolveStateDir({ DSH_HOME: 'D:/dsh-home' }),
    resolve('D:/dsh-home', 'dsh-runtimes', 'cfturbo-mcp'),
  )
  assert.equal(
    resolveStateDir({}),
    resolve(join(homedir(), '.dsh'), 'dsh-runtimes', 'cfturbo-mcp'),
  )
})

test('plugin venv interpreter uses the plugin-local .venv platform layout', () => {
  assert.equal(
    resolveVenvPython('C:/plugin', 'win32'),
    join('C:/plugin', '.venv', 'Scripts', 'python.exe'),
  )
  assert.equal(
    resolveVenvPython('C:/plugin', 'linux'),
    join('C:/plugin', '.venv', 'bin', 'python'),
  )
})

test('runtimeLayout derives Python and state paths without any config fields', () => {
  const layout = runtimeLayout({
    env: { DSH_HOME: 'D:/dsh-home' },
    pluginRoot: PLUGIN_ROOT,
    platform: 'win32',
  })
  assert.equal(layout.pluginRoot, resolve(PLUGIN_ROOT))
  assert.equal(layout.venvDir, join(PLUGIN_ROOT, '.venv'))
  assert.equal(layout.pythonExe, join(PLUGIN_ROOT, '.venv', 'Scripts', 'python.exe'))
  assert.equal(layout.stateDir, resolve('D:/dsh-home', 'dsh-runtimes', 'cfturbo-mcp'))
  assert.equal(layout.projectRoot, resolve(PLUGIN_ROOT, '..'))
})

test('findProjectRoot locates the owning cfturbo-mcp project', () => {
  const found = findProjectRoot(PLUGIN_ROOT)
  assert.ok(found)
  assert.equal(found, resolve(PLUGIN_ROOT, '..'))
})
