/**
 * Pure translation from plugin configuration and the resolved runtime layout
 * to the stdio entry registered with ctx.mcpManager. Kept free of DSH imports.
 */
import { existsSync } from 'node:fs'
import { join } from 'node:path'

import { runtimeLayout } from './runtime.js'

const ENV = process.env
const programFiles = ENV.ProgramFiles || ENV.PROGRAMFILES || ''

/** Connection defaults owned by the plugin; no machine-specific checkout path is baked in. */
export const DEFAULTS = Object.freeze({
  cfturboExe: ENV.CFTURBO_MCP_CFTURBO_EXE || (programFiles
    ? join(programFiles, 'CFturbo 2026.2.2', 'CFturbo.exe') : ''),
  simericsPlusExe: ENV.CFTURBO_MCP_SIMERICS_PLUS_EXE || (programFiles
    ? join(programFiles, 'Simerics', 'SimericsMP+.exe') : ''),
  simericsMpExe: ENV.CFTURBO_MCP_SIMERICS_MP_EXE || (programFiles
    ? join(programFiles, 'Simerics', 'SimericsMP.exe') : ''),
  startupTimeoutMs: 30000,
  toolCallTimeoutMs: 60000,
  logLevel: 'INFO',
})

/** Bounds enforced by the Host Config schema and shared with the docs. */
export const LIMITS = Object.freeze({
  startupTimeoutMs: Object.freeze({ min: 1000, max: 600000 }),
  toolCallTimeoutMs: Object.freeze({ min: 1000, max: 3600000 }),
})

export const LOG_LEVELS = Object.freeze(['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'])

function text(value, fallback = '') {
  const s = String(value ?? '').trim()
  return s || fallback
}

function read(value) {
  // Volatile Config fields arrive as references; plain values arrive as-is.
  if (value && typeof value.get === 'function') return value.get()
  return value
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
 * console window can be allocated. Keep other launchers untouched.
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
  const readValue = (key) => read(config[key])
  const logLevel = String(readValue('logLevel') ?? '').toUpperCase()
  return {
    cfturboExe: text(readValue('cfturboExe')),
    simericsPlusExe: text(readValue('simericsPlusExe')),
    simericsMpExe: text(readValue('simericsMpExe')),
    startupTimeoutMs: boundedInt(
      readValue('startupTimeoutMs'), DEFAULTS.startupTimeoutMs, LIMITS.startupTimeoutMs.min, LIMITS.startupTimeoutMs.max,
    ),
    toolCallTimeoutMs: boundedInt(
      readValue('toolCallTimeoutMs'), DEFAULTS.toolCallTimeoutMs,
      LIMITS.toolCallTimeoutMs.min, LIMITS.toolCallTimeoutMs.max,
    ),
    logLevel: LOG_LEVELS.includes(logLevel) ? logLevel : DEFAULTS.logLevel,
  }
}

/**
 * Build the stdio registration passed to ctx.mcpManager.register().
 * Python and state paths come exclusively from the plugin runtime layout.
 */
export function buildRegistration(config = {}, runtime = runtimeLayout()) {
  const normalized = normalizeConfig(config)
  const command = preferBackgroundPython(runtime.pythonExe)
  const args = [
    '-m', 'cfturbo_mcp', 'serve', '--stdio',
    '--state-dir', runtime.stateDir,
    '--log-level', normalized.logLevel,
  ]
  if (normalized.cfturboExe) args.push('--cfturbo-exe', normalized.cfturboExe)
  if (normalized.simericsPlusExe) args.push('--simerics-plus-exe', normalized.simericsPlusExe)
  if (normalized.simericsMpExe) args.push('--simerics-mp-exe', normalized.simericsMpExe)
  const env = { PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
  return {
    transport: 'stdio',
    command,
    args,
    cwd: runtime.stateDir,
    env,
    startupTimeoutMs: normalized.startupTimeoutMs,
    toolCallTimeoutMs: normalized.toolCallTimeoutMs,
  }
}
