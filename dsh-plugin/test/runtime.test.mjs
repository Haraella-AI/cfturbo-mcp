import assert from 'node:assert/strict'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'

import {
  PLUGIN_ROOT,
  RUNTIME_DIR_NAME,
  findProjectRoot,
  resolveStateDir,
  resolveVenvDir,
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

test('plugin venv lives under the DSH runtime directory, not the plugin package', () => {
  const env = { DSH_HOME: 'D:/dsh-home' }
  const venvDir = resolve('D:/dsh-home', 'dsh-runtimes', 'cfturbo-mcp', 'env')

  assert.equal(resolveVenvDir(env), venvDir)
  assert.equal(
    resolveVenvPython(env, 'win32'),
    join(venvDir, 'Scripts', 'python.exe'),
  )
  assert.equal(
    resolveVenvPython(env, 'linux'),
    join(venvDir, 'bin', 'python'),
  )
  assert.equal(
    resolveVenvDir({}),
    resolve(join(homedir(), '.dsh'), 'dsh-runtimes', 'cfturbo-mcp', 'env'),
  )
})

test('runtimeLayout derives Python and state paths without any config fields', () => {
  const layout = runtimeLayout({
    env: { DSH_HOME: 'D:/dsh-home' },
    pluginRoot: PLUGIN_ROOT,
    platform: 'win32',
  })
  const venvDir = resolve('D:/dsh-home', 'dsh-runtimes', 'cfturbo-mcp', 'env')
  assert.equal(layout.pluginRoot, resolve(PLUGIN_ROOT))
  assert.equal(layout.venvDir, venvDir)
  assert.equal(layout.pythonExe, join(venvDir, 'Scripts', 'python.exe'))
  assert.equal(layout.stateDir, resolve('D:/dsh-home', 'dsh-runtimes', 'cfturbo-mcp'))
  assert.ok(!layout.venvDir.startsWith(layout.pluginRoot))
  assert.equal(layout.projectRoot, resolve(PLUGIN_ROOT, '..'))
})

test('findProjectRoot locates the owning cfturbo-mcp project', () => {
  const found = findProjectRoot(PLUGIN_ROOT)
  assert.ok(found)
  assert.equal(found, resolve(PLUGIN_ROOT, '..'))
})
