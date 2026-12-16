/**
 * Pure config -> MCP manager registration translation.
 *
 * Kept free of DSH imports so the contract can be tested with plain Node.
 */
import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'

/** Frozen DSH namespace: renaming it would rename every mcp__cfturbo__* tool. */
export const SERVER = 'cfturbo'
export const PLUGIN_NAME = 'cfturbo-mcp'

const ENV = process.env
const programFiles = ENV.ProgramFiles || ENV.PROGRAMFILES || ''

/**
 * Mirror Python's `config._default_state_dir`: an explicit
 * CFTURBO_MCP_STATE_DIR wins, otherwise Windows LOCALAPPDATA/cfturbo-mcp,
 * otherwise ~/.cfturbo-mcp. Kept as a pure helper so it can be tested without
 * reloading the module under a different environment.
 */
export function defaultStateDir(env = process.env) {
  const explicit = String(env.CFTURBO_MCP_STATE_DIR ?? '').trim()
  if (explicit) return explicit
  const localAppData = String(env.LOCALAPPDATA ?? '').trim()
  return localAppData ? join(localAppData, 'cfturbo-mcp') : join(homedir(), '.cfturbo-mcp')
}

export const DEFAULTS = {
  // There is no portable way to guess which interpreter can import this
  // package. Leave it blank so installation is visible in config/preflight
  // instead of silently pointing at another checkout's virtual environment.
  pythonExe: ENV.CFTURBO_MCP_PYTHON || '',
  serverRoot: ENV.CFTURBO_MCP_SERVER_ROOT || '',
  stateDir: defaultStateDir(ENV),
  cfturboExe: ENV.CFTURBO_MCP_CFTURBO_EXE || (programFiles
    ? join(programFiles, 'CFturbo 2026.2.2', 'CFturbo.exe') : ''),
  simericsPlusExe: ENV.CFTURBO_MCP_SIMERICS_PLUS_EXE || (programFiles
    ? join(programFiles, 'Simerics', 'SimericsMP+.exe') : ''),
  simericsMpExe: ENV.CFTURBO_MCP_SIMERICS_MP_EXE || (programFiles
    ? join(programFiles, 'Simerics', 'SimericsMP.exe') : ''),
  startupTimeoutMs: 30000,
  toolCallTimeoutMs: 60000,
  logLevel: 'INFO',
}

function text(value, fallback = '') {
  const s = String(value ?? '').trim()
  return s || fallback
}

function boundedInt(value, fallback, min, max) {
  if (value === null || value === undefined) return fallback
  if (typeof value === 'string' && value.trim() === '') return fallback
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(max, Math.max(min, Math.trunc(n)))
}

/**
 * On Windows use the consoleless pythonw.exe beside a configured python.exe.
 * MCP stdio is redirected, so pythonw still has usable stdin/stdout while no
 * console window can be allocated.  Keep non-python.exe launchers and
 * interpreters without a pythonw sibling untouched.
 */
export function preferBackgroundPython(pythonExe, options = {}) {
  const value = String(pythonExe ?? '').trim()
  const platform = options.platform ?? process.platform
  if (!value || platform !== 'win32') return value
  const slash = Math.max(value.lastIndexOf('\\'), value.lastIndexOf('/'))
  if (slash < 0 || value.slice(slash + 1).toLowerCase() !== 'python.exe') return value
  const candidate = value.slice(0, slash + 1) + 'pythonw.exe'
  const fileExists = options.fileExists ?? existsSync
  try {
    return fileExists(candidate) ? candidate : value
  } catch {
    return value
  }
}

/**
 * Convert runtime Config fields (plain or volatile refs) into plain values.
 * @param {Record<string, any>} config
 */
export function normalizeConfig(config = {}) {
  const read = (key) => {
    const raw = config[key]
    return raw && typeof raw.get === 'function' ? raw.get() : raw
  }
  const rawStateDir = text(read('stateDir'), DEFAULTS.stateDir)
  const expandedStateDir = rawStateDir === '~' || rawStateDir.startsWith('~/') || rawStateDir.startsWith('~\\')
    ? join(homedir(), rawStateDir.slice(1)) : rawStateDir
  return {
    // Unlike optional paths, an explicitly blank interpreter disables registration.
    pythonExe: text(read('pythonExe')),
    serverRoot: text(read('serverRoot')),
    // Resolve once on the host. Passing a relative path as both cwd and
    // --state-dir would otherwise make Python resolve it a second time below
    // the already-changed working directory.
    stateDir: resolve(expandedStateDir),
    cfturboExe: text(read('cfturboExe')),
    simericsPlusExe: text(read('simericsPlusExe')),
    simericsMpExe: text(read('simericsMpExe')),
    // Blank/null/invalid values mean "not configured" -> use the default.
    // Valid numbers are clamped to the same [1000, max] range as the Config
    // schema and the client form.
    startupTimeoutMs: boundedInt(read('startupTimeoutMs'), DEFAULTS.startupTimeoutMs, 1000, 600000),
    toolCallTimeoutMs: boundedInt(read('toolCallTimeoutMs'), DEFAULTS.toolCallTimeoutMs, 1000, 3600000),
    logLevel: ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'].includes(String(read('logLevel')).toUpperCase())
      ? String(read('logLevel')).toUpperCase() : DEFAULTS.logLevel,
  }
}

/**
 * Build the stdio registration passed to ctx.mcpManager.register().
 * Returns null when no Python interpreter is configured.
 */
export function buildEntry(config = {}) {
  const c = normalizeConfig(config)
  if (!c.pythonExe) return null
  const command = preferBackgroundPython(c.pythonExe)
  const args = [
    '-m', 'cfturbo_mcp', 'serve', '--stdio',
    '--state-dir', c.stateDir,
    '--log-level', c.logLevel,
  ]
  if (c.cfturboExe) args.push('--cfturbo-exe', c.cfturboExe)
  if (c.simericsPlusExe) args.push('--simerics-plus-exe', c.simericsPlusExe)
  if (c.simericsMpExe) args.push('--simerics-mp-exe', c.simericsMpExe)
  const env = { PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
  if (c.serverRoot) env.PYTHONPATH = c.serverRoot
  return {
    transport: 'stdio',
    command,
    args,
    cwd: c.stateDir,
    env,
    startupTimeoutMs: c.startupTimeoutMs,
    toolCallTimeoutMs: c.toolCallTimeoutMs,
  }
}
