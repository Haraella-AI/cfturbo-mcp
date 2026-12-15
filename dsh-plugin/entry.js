/**
 * Pure config -> MCP manager registration translation.
 *
 * Kept free of DSH imports so the contract can be tested with plain Node.
 */

/** Frozen DSH namespace: renaming it would rename every mcp__cfturbo__* tool. */
export const SERVER = 'cfturbo'
export const PLUGIN_NAME = 'cfturbo-mcp'

export const DEFAULTS = {
  pythonExe: 'D:\\Documents\\Workspace\\cfturbo-mcp\\.venv\\Scripts\\python.exe',
  serverRoot: 'D:\\Documents\\Workspace\\cfturbo-mcp\\src',
  stateDir: 'D:\\Documents\\Workspace\\cfturbo-mcp\\.runtime-dsh',
  cfturboExe: 'C:\\Program Files\\CFturbo 2026.2.2\\CFturbo.exe',
  simericsPlusExe: 'C:\\Program Files\\Simerics\\SimericsMP+.exe',
  simericsMpExe: 'C:\\Program Files\\Simerics\\SimericsMP.exe',
  threads: 4,
  startupTimeoutMs: 30000,
  toolCallTimeoutMs: 60000,
  logLevel: 'INFO',
}

function text(value, fallback = '') {
  const s = String(value ?? '').trim()
  return s || fallback
}

function positiveInt(value, fallback, max) {
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  const i = Math.max(1, Math.trunc(n))
  return max ? Math.min(max, i) : i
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
  return {
    // Unlike optional paths, an explicitly blank interpreter disables registration.
    pythonExe: text(read('pythonExe')),
    serverRoot: text(read('serverRoot')),
    stateDir: text(read('stateDir'), DEFAULTS.stateDir),
    cfturboExe: text(read('cfturboExe'), DEFAULTS.cfturboExe),
    simericsPlusExe: text(read('simericsPlusExe'), DEFAULTS.simericsPlusExe),
    simericsMpExe: text(read('simericsMpExe'), DEFAULTS.simericsMpExe),
    threads: positiveInt(read('threads'), DEFAULTS.threads, 128),
    startupTimeoutMs: positiveInt(read('startupTimeoutMs'), DEFAULTS.startupTimeoutMs, 600000),
    toolCallTimeoutMs: positiveInt(read('toolCallTimeoutMs'), DEFAULTS.toolCallTimeoutMs, 3600000),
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
  const args = [
    '-m', 'cfturbo_mcp', 'serve', '--stdio',
    '--state-dir', c.stateDir,
    '--cfturbo-exe', c.cfturboExe,
    '--simerics-plus-exe', c.simericsPlusExe,
    '--threads', String(c.threads),
    '--log-level', c.logLevel,
  ]
  if (c.simericsMpExe) args.push('--simerics-mp-exe', c.simericsMpExe)
  const env = { PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
  if (c.serverRoot) env.PYTHONPATH = c.serverRoot
  return {
    transport: 'stdio',
    command: c.pythonExe,
    args,
    cwd: c.stateDir,
    env,
    startupTimeoutMs: c.startupTimeoutMs,
    toolCallTimeoutMs: c.toolCallTimeoutMs,
  }
}
