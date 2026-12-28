/**
 * Plugin-owned Python runtime and state-directory discovery/bootstrap.
 *
 * The Python interpreter always lives in
 * `<DSH_HOME>/dsh-runtimes/cfturbo-mcp/env`; it is created on first
 * activation/install and populated with the owning cfturbo-mcp project. The
 * state directory is `<DSH_HOME>/dsh-runtimes/cfturbo-mcp`.
 */
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const PLUGIN_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
export const RUNTIME_DIR_NAME = 'cfturbo-mcp'
const INSTALL_TIMEOUT_MS = 600000
const COMMAND_TIMEOUT_MS = 120000

function dshHome(env = process.env) {
  const configured = String(env.DSH_HOME ?? '').trim()
  return configured ? resolve(configured) : join(homedir(), '.dsh')
}

/** Directory under .dsh/dsh-runtimes owned by this plugin. */
export function resolveStateDir(env = process.env) {
  return join(dshHome(env), 'dsh-runtimes', RUNTIME_DIR_NAME)
}

/** Python virtual environment under the DSH runtime directory. */
export function resolveVenvDir(env = process.env) {
  return join(resolveStateDir(env), 'env')
}

/** Canonical interpreter path inside the plugin-managed runtime environment. */
export function resolveVenvPython(env = process.env, platform = process.platform) {
  const venvDir = resolveVenvDir(env)
  return platform === 'win32'
    ? join(venvDir, 'Scripts', 'python.exe')
    : join(venvDir, 'bin', 'python')
}

/** Locate the cfturbo-mcp project that owns this plugin directory. */
export function findProjectRoot(start = PLUGIN_ROOT) {
  let current = resolve(start)
  for (let depth = 0; depth < 8; depth += 1) {
    try {
      const text = readFileSync(join(current, 'pyproject.toml'), 'utf8')
      const name = /^\s*name\s*=\s*["']([^"']+)["']/m.exec(text)?.[1]
      if (name === 'cfturbo-mcp') return current
    } catch {
      // Keep walking up; a plugin package alone does not contain the project.
    }
    const parent = dirname(current)
    if (parent === current) break
    current = parent
  }
  return undefined
}

/**
 * Pure path layout used by the Host entry and tests.
 */
export function runtimeLayout(options = {}) {
  const env = options.env ?? process.env
  const pluginRoot = resolve(options.pluginRoot ?? PLUGIN_ROOT)
  const platform = options.platform ?? process.platform
  const projectRoot = options.projectRoot ?? findProjectRoot(pluginRoot)
  const stateDir = resolveStateDir(env)
  return {
    pluginRoot,
    projectRoot,
    venvDir: resolveVenvDir(env),
    pythonExe: resolveVenvPython(env, platform),
    stateDir,
  }
}

function pathValue(env, platform) {
  const key = platform === 'win32'
    ? (Object.keys(env).find(name => name.toUpperCase() === 'PATH') ?? 'PATH')
    : 'PATH'
  return String(env[key] ?? '')
}

function findOnPath(name, env, platform, separator) {
  const extensions = platform === 'win32' ? ['.exe'] : ['']
  for (const directory of pathValue(env, platform).split(separator)) {
    if (!directory) continue
    for (const extension of extensions) {
      const candidate = join(directory, `${name}${extension}`)
      if (existsSync(candidate)) return candidate
    }
  }
  return undefined
}

function findBasePython(env, platform, separator) {
  const home = dshHome(env)
  const runtimeDir = join(home, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python')
  const candidates = platform === 'win32'
    ? [
      { command: join(runtimeDir, 'python.exe'), args: [] },
      { command: findOnPath('python', env, platform, separator), args: [] },
      { command: findOnPath('python3', env, platform, separator), args: [] },
    ]
    : [
      { command: join(runtimeDir, 'bin', 'python3'), args: [] },
      { command: join(runtimeDir, 'bin', 'python'), args: [] },
      { command: findOnPath('python3', env, platform, separator), args: [] },
      { command: findOnPath('python', env, platform, separator), args: [] },
    ]
  return candidates.find(candidate => candidate.command && existsSync(candidate.command))
}

function findUv(env, platform, separator) {
  const fromEnv = String(env.UV ?? '').trim()
  if (fromEnv && existsSync(fromEnv)) return fromEnv
  const fromPath = findOnPath('uv', env, platform, separator)
  if (fromPath) return fromPath
  const name = platform === 'win32' ? 'uv.exe' : 'uv'
  for (const candidate of [
    join(homedir(), '.local', 'bin', name),
    join(homedir(), '.cargo', 'bin', name),
  ]) {
    if (existsSync(candidate)) return candidate
  }
  return undefined
}

function run(command, args, options) {
  const result = spawnSync(command, args, {
    cwd: options.cwd,
    env: options.env,
    encoding: 'utf8',
    windowsHide: true,
    timeout: options.timeout ?? COMMAND_TIMEOUT_MS,
    maxBuffer: 64 * 1024 * 1024,
  })
  return {
    ok: !result.error && result.status === 0,
    stdout: result.stdout ?? '',
    stderr: result.stderr ?? '',
    error: result.error,
  }
}

function canImport(pythonExe, layout, env) {
  return run(pythonExe, ['-c', 'import cfturbo_mcp'], {
    cwd: layout.projectRoot,
    env,
    timeout: 30000,
  }).ok
}

/**
 * A workspace mounted at Low integrity can keep derived files Low too. Raise
 * the plugin-owned runtime environment to Medium on Windows; skip the
 * recursive pass when the interpreter is already Medium.
 */
function ensureWindowsIntegrity(layout, env) {
  if (process.platform !== 'win32') return
  const icacls = join(env.SystemRoot || 'C:\\Windows', 'System32', 'icacls.exe')
  if (!existsSync(icacls)) return
  const probe = run(icacls, [layout.pythonExe], { cwd: layout.projectRoot, env, timeout: 30000 })
  const probeText = `${probe.stdout}\n${probe.stderr}`
  if (/Medium Mandatory Level/i.test(probeText) && !/Low Mandatory Level/i.test(probeText)) return
  const result = run(icacls, [
    layout.venvDir, '/setintegritylevel', '(OI)(CI)Medium', '/T', '/Q',
  ], { cwd: layout.projectRoot, env, timeout: COMMAND_TIMEOUT_MS })
  if (!result.ok) {
    throw new Error(
      `cfturbo-mcp: cannot set runtime env integrity to Medium: ${result.stderr || result.stdout || result.error?.message || 'icacls failed'}`,
    )
  }
}

function installProject(layout, env, platform, separator) {
  const diagnostics = []
  const uv = findUv(env, platform, separator)
  if (uv) {
    const args = ['pip', 'install', '--python', layout.pythonExe]
    const cacheDir = join(layout.projectRoot, '.uv-cache')
    if (existsSync(cacheDir)) args.push('--cache-dir', cacheDir)
    args.push('-e', layout.projectRoot)
    const result = run(uv, args, {
      cwd: layout.projectRoot,
      env,
      timeout: INSTALL_TIMEOUT_MS,
    })
    if (result.ok && canImport(layout.pythonExe, layout, env)) return { ok: true, diagnostics }
    diagnostics.push(`uv: ${result.stderr || result.stdout || result.error?.message || 'failed'}`)
  }

  const pip = run(layout.pythonExe, [
    '-m', 'pip', 'install', '--disable-pip-version-check', '-e', layout.projectRoot,
  ], { cwd: layout.projectRoot, env, timeout: INSTALL_TIMEOUT_MS })
  if (pip.ok && canImport(layout.pythonExe, layout, env)) return { ok: true, diagnostics }
  diagnostics.push(`pip: ${pip.stderr || pip.stdout || pip.error?.message || 'failed'}`)

  const base = findBasePython(env, platform, separator)
  if (base) {
    const basePip = run(base.command, [
      ...base.args, '-m', 'pip', 'install', '--disable-pip-version-check',
      '--python', layout.pythonExe, '-e', layout.projectRoot,
    ], { cwd: layout.projectRoot, env, timeout: INSTALL_TIMEOUT_MS })
    if (basePip.ok && canImport(layout.pythonExe, layout, env)) return { ok: true, diagnostics }
    diagnostics.push(`base pip: ${basePip.stderr || basePip.stdout || basePip.error?.message || 'failed'}`)
  }
  return { ok: false, diagnostics }
}

/**
 * Ensure the plugin-owned state directory and runtime env exist and can import
 * cfturbo_mcp. Called synchronously on first activation after installation.
 */
export function ensureRuntime(layout = runtimeLayout(), options = {}) {
  const env = options.env ?? process.env
  const platform = options.platform ?? process.platform
  const separator = platform === 'win32' ? ';' : ':'
  mkdirSync(layout.stateDir, { recursive: true })

  if (!layout.projectRoot) {
    throw new Error(
      'cfturbo-mcp: cannot locate the parent cfturbo-mcp project containing pyproject.toml; '
      + 'the plugin must be installed from the repository\'s dsh-plugin directory.',
    )
  }

  let createdVenv = false
  if (!existsSync(layout.pythonExe)) {
    const base = findBasePython(env, platform, separator)
    if (!base) {
      throw new Error('cfturbo-mcp: no Python interpreter is available to create the runtime env')
    }
    if (existsSync(layout.venvDir)) {
      rmSync(layout.venvDir, { recursive: true, force: true })
    }
    let created = run(base.command, [...base.args, '-m', 'venv', layout.venvDir], {
      cwd: layout.projectRoot,
      env,
      timeout: COMMAND_TIMEOUT_MS,
    })
    if (!created.ok) {
      // DSH's bundled Python may not include a usable ensurepip on every host.
      // A pip-less venv with base site-packages still exposes pip and can be
      // populated by uv or pip on the following step.
      rmSync(layout.venvDir, { recursive: true, force: true })
      created = run(base.command, [
        ...base.args, '-m', 'venv', '--without-pip', '--system-site-packages', layout.venvDir,
      ], { cwd: layout.projectRoot, env, timeout: COMMAND_TIMEOUT_MS })
    }
    if (!created.ok || !existsSync(layout.pythonExe)) {
      throw new Error(
        `cfturbo-mcp: cannot create runtime env: ${created.stderr || created.stdout || created.error?.message || 'venv failed'}`,
      )
    }
    createdVenv = true
  }
  ensureWindowsIntegrity(layout, env)

  if (!canImport(layout.pythonExe, layout, env)) {
    const installed = installProject(layout, env, platform, separator)
    if (!installed.ok) {
      throw new Error(
        `cfturbo-mcp: cannot install cfturbo_mcp into ${layout.venvDir}: ${installed.diagnostics.join(' | ')}`,
      )
    }
  }
  ensureWindowsIntegrity(layout, env)
  if (!canImport(layout.pythonExe, layout, env)) {
    throw new Error(`cfturbo-mcp: ${layout.pythonExe} cannot import cfturbo_mcp after installation`)
  }
  return { ...layout, createdVenv }
}
