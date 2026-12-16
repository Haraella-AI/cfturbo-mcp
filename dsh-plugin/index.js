/**
 * CFturbo MCP connection — DSH Host half.
 *
 * Registers a local Python MCP server with ctx.mcpManager over stdio. The
 * server name is pinned to "cfturbo", so tools appear as mcp__cfturbo__*.
 * No HTTP listener, URL, or token is involved: the server is a child process
 * of DSH and all configuration is passed explicitly on its command line.
 */
import { existsSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { pathToFileURL } from 'node:url'

import { DEFAULTS, PLUGIN_NAME, SERVER, buildEntry, normalizeConfig } from './entry.js'

export const name = PLUGIN_NAME
export const inject = ['mcpManager']

/**
 * Candidate CLI package directories used to load the same schemastery ESM
 * instance as the Loader. This mirrors the working local-plugin pattern in
 * pumpvalve-kb and falls back to no GUI schema if none can be resolved.
 */
function installCandidates() {
  const out = []
  const fromEnv = String(process.env.DSH_INSTALL_DIR || '').trim()
  if (fromEnv) out.push(fromEnv)
  const resources = String(process.resourcesPath || '').trim()
  if (resources) out.push(join(resources, 'app.asar', 'dsh', 'node_modules', '@deepseek-ai', 'dsh'))
  const exe = String(process.execPath || '').trim()
  if (exe) out.push(join(dirname(exe), 'resources', 'app.asar', 'dsh', 'node_modules', '@deepseek-ai', 'dsh'))
  const seen = new Set()
  return out.filter((dir) => {
    const key = dir.toLowerCase()
    if (seen.has(key) || !existsSync(join(dir, 'package.json'))) return false
    seen.add(key)
    return true
  })
}

async function loadSchema() {
  const candidates = installCandidates()
  if (candidates.length === 0) {
    console.error('[cfturbo-mcp] DSH install directory not found; graphical Config unavailable')
    return null
  }
  for (const dir of candidates) {
    try {
      const cjs = createRequire(join(dir, 'package.json')).resolve('@deepseek-ai/schemastery')
      const esm = cjs.replace(/([\\/])index\.cjs$/, '$1index.mjs')
      if (esm === cjs) continue
      const mod = await import(pathToFileURL(esm).href)
      return mod.default ?? mod
    } catch {
      // Try the next installation anchor.
    }
  }
  try {
    const mod = createRequire(join(candidates[0], 'package.json'))('@deepseek-ai/schemastery')
    return mod.default ?? mod
  } catch (err) {
    console.error(`[cfturbo-mcp] schemastery unavailable; graphical Config disabled: ${err?.message || err}`)
    return null
  }
}

const z = await loadSchema()

export const Config = z ? z.object({
  pythonExe: z.string().default(DEFAULTS.pythonExe).volatile()
    .description('Python interpreter that can import cfturbo_mcp (normally this project\'s .venv\\Scripts\\python.exe). On Windows its pythonw.exe sibling is selected automatically to avoid console windows'),
  serverRoot: z.string().default(DEFAULTS.serverRoot).volatile()
    .description('Optional source directory prepended to PYTHONPATH; may be empty when cfturbo-mcp is installed'),
  stateDir: z.string().default(DEFAULTS.stateDir).volatile()
    .description('Writable directory owned by the MCP server for SQLite, jobs, artifacts and logs'),
  cfturboExe: z.string().default(DEFAULTS.cfturboExe).volatile()
    .description('CFturbo executable checked by env_preflight'),
  simericsPlusExe: z.string().default(DEFAULTS.simericsPlusExe).volatile()
    .description('SimericsMP+ executable used for background solves, adopted manual-mesh runs and flow curves; the first mesh is built manually by the user in the GUI'),
  simericsMpExe: z.string().default(DEFAULTS.simericsMpExe).volatile()
    .description('Optional non-Plus SimericsMP executable'),
  startupTimeoutMs: z.number().step(1).min(1000).max(600000).default(DEFAULTS.startupTimeoutMs).volatile()
    .description('MCP connection and initial tool discovery timeout in milliseconds (1000-600000)'),
  toolCallTimeoutMs: z.number().step(1).min(1000).max(3600000).default(DEFAULTS.toolCallTimeoutMs).volatile()
    .description('Per-tool-call timeout in milliseconds (1000-3600000); long engineering work is submitted as a job'),
  logLevel: z.string().default(DEFAULTS.logLevel).volatile()
    .description('Server log level: DEBUG, INFO, WARNING, ERROR or CRITICAL'),
}) : undefined

/**
 * Register the server and re-register when volatile settings change. Disposing
 * the old registration is awaited by mcpManager; the pid is owned by DSH.
 */
export function apply(ctx, config) {
  let dispose = null
  let last = ''
  let lastError = ''
  const mount = () => {
    const values = normalizeConfig(config)
    const entry = buildEntry(values)
    if (!entry) {
      if (dispose) dispose()
      dispose = null
      last = ''
      console.error('[cfturbo-mcp] Python interpreter is empty; MCP server is not registered')
      return
    }
    const snapshot = JSON.stringify(entry)
    // Only skip when this exact snapshot is still live.  After a failed
    // re-registration `last` is cleared, so reverting to the previously good
    // config must reconnect instead of matching a stale snapshot.
    if (snapshot === last && dispose !== null) return
    try {
      if (dispose) {
        const previous = dispose
        dispose = null
        last = ''
        previous()
      }
      try {
        mkdirSync(values.stateDir, { recursive: true })
      } catch (err) {
        console.error(`[cfturbo-mcp] cannot create state directory: ${err?.message || err}`)
      }
      dispose = ctx.mcpManager.register(SERVER, entry)
      last = snapshot
      lastError = ''
      console.error(`[cfturbo-mcp] registered MCP server ${SERVER}: ${entry.command}`)
    } catch (err) {
      lastError = String(err?.message || err)
      console.error(`[cfturbo-mcp] failed to register MCP server: ${lastError}`)
      last = ''
    }
  }
  mount()
  ctx.on('loader/volatile-update', mount)
  ctx.effect(() => () => {
    if (dispose) dispose()
    dispose = null
  })
}
