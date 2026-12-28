/**
 * CFturbo MCP connector and developer service.
 *
 * The bundle inserts only this plugin. The plugin owns its external capability:
 * it registers the local Python MCP server with ctx.mcpManager, shows the live
 * connection state in the official Plugins-page connector section, and
 * publishes ctx.cfturbo for native tool authors.
 */
import Schema from '@deepseek-ai/schemastery'

import { PLUGIN_NAME, SERVER_NAME } from './src/constants.js'
import {
  CONNECTION_COPY,
  CONNECTION_KEY,
  CONNECTION_OPERATIONS,
  CONNECTION_PACKAGE,
  createConnectionSource,
  presentConnection,
} from './src/connection-account.js'
import { DEFAULTS, LIMITS, LOG_LEVELS, buildRegistration } from './src/connection-config.js'
import { PLUGIN_ROOT, ensureRuntime, runtimeLayout } from './src/runtime.js'
import { createCfturboService } from './src/service.js'

export { API_VERSION } from './src/constants.js'
export { CfturboError } from './src/errors.js'

export const name = PLUGIN_NAME

/** The manager owns the live connection; ctx.tools backs the public service facade. */
export const inject = ['mcpManager', 'tools']

/**
 * Host Config schema. Every field is volatile so the plugin page can edit it
 * through ctx.configForms; changes arrive live through loader/volatile-update.
 * Connection changes rebuild the managed MCP registration.
 */
export const Config = Schema.object({
  cfturboExe: Schema.string().default(DEFAULTS.cfturboExe).volatile()
    .description('CFturbo executable checked by env_preflight.'),
  simericsPlusExe: Schema.string().default(DEFAULTS.simericsPlusExe).volatile()
    .description(
      'SimericsMP+ executable used for background solves, adopted manual-mesh runs and flow curves; '
      + 'the first mesh is built manually by the user in the GUI.',
    ),
  simericsMpExe: Schema.string().default(DEFAULTS.simericsMpExe).volatile()
    .description('Optional non-Plus SimericsMP executable.'),
  startupTimeoutMs: Schema.number().step(1)
    .min(LIMITS.startupTimeoutMs.min).max(LIMITS.startupTimeoutMs.max)
    .default(DEFAULTS.startupTimeoutMs).volatile()
    .description('MCP connection and initial tool discovery timeout in milliseconds.'),
  toolCallTimeoutMs: Schema.number().step(1)
    .min(LIMITS.toolCallTimeoutMs.min).max(LIMITS.toolCallTimeoutMs.max)
    .default(DEFAULTS.toolCallTimeoutMs).volatile()
    .description('Per-tool-call timeout in milliseconds; long engineering work is submitted as a job.'),
  logLevel: Schema.union(LOG_LEVELS).default(DEFAULTS.logLevel).volatile()
    .description('Server log level: DEBUG, INFO, WARNING, ERROR or CRITICAL.'),
})

/**
 * Bootstrap the plugin-owned runtime env and state directory, then publish the
 * developer-facing service and manage the MCP registration.
 *
 * @param {object} ctx DSH Host plugin context.
 * @param {object} [config] Plugin row configuration.
 */
export function apply(ctx, config = {}) {
  const logger = ctx.logger ?? console
  const runtime = ensureRuntime(runtimeLayout({ pluginRoot: PLUGIN_ROOT }), { logger })
  applyWithRuntime(ctx, config, runtime)
}

/**
 * Same as apply() with a pre-resolved runtime layout; exported for tests.
 */
export function applyWithRuntime(ctx, config = {}, runtime) {
  const logger = ctx.logger ?? console

  // The registration belongs to this plugin's lifetime: disabling or
  // uninstalling the plugin unmounts the server and withdraws its tools.
  // Connection fields are volatile; a change rebuilds this one registration.
  let disposeRegistration
  let mountedSnapshot = ''
  let mountedRegistration
  const mountConnection = () => {
    const entry = buildRegistration(config, runtime)
    const snapshot = JSON.stringify(entry)
    if (disposeRegistration && snapshot === mountedSnapshot) return
    const previousDispose = disposeRegistration
    const previousEntry = mountedRegistration
    if (previousDispose) {
      try {
        previousDispose()
      } catch (error) {
        throw new Error(`cfturbo-mcp: cannot dispose the previous MCP server "${SERVER_NAME}"`, { cause: error })
      }
      disposeRegistration = undefined
      mountedSnapshot = ''
      mountedRegistration = undefined
    }
    try {
      disposeRegistration = ctx.mcpManager.register(SERVER_NAME, entry)
      mountedSnapshot = snapshot
      mountedRegistration = entry
      console.error(`[cfturbo-mcp] registered MCP server ${SERVER_NAME}: ${entry.command}`)
    } catch (error) {
      // The previous registration has already been withdrawn. Restore it before
      // reporting the failure so a rejected hot update does not leave this
      // active plugin without a managed server.
      if (previousEntry !== undefined) {
        try {
          disposeRegistration = ctx.mcpManager.register(SERVER_NAME, previousEntry)
          mountedSnapshot = JSON.stringify(previousEntry)
          mountedRegistration = previousEntry
        } catch (rollbackError) {
          logger.error('[cfturbo-mcp] failed to restore the previous MCP registration', rollbackError)
        }
      }
      throw new Error(`cfturbo-mcp: cannot register MCP server "${SERVER_NAME}"`, { cause: error })
    }
  }
  mountConnection()

  // Show live connection status and a Reconnect/Retry action on the plugin's
  // own page through the official connector-account registry. The Host keeps
  // the connection; the browser only receives the display and sends actions.
  const connection = createConnectionSource(ctx, SERVER_NAME)
  ctx.inject(['connectorAccounts'], (scope) => {
    scope.effect(() => scope.connectorAccounts.register({
      key: CONNECTION_KEY,
      packageName: CONNECTION_PACKAGE,
      source: connection,
      operations: CONNECTION_OPERATIONS,
      copy: CONNECTION_COPY,
      present: presentConnection,
    }), 'cfturbo-mcp: Plugins page connection')
  })

  ctx.on('loader/volatile-update', () => {
    try {
      mountConnection()
    } catch (error) {
      logger.error('[cfturbo-mcp] failed to apply a connection setting change', error)
    }
  })

  // ctx.provide registers a Cordis service owned by the current plugin fiber.
  // Consumers declare inject: ['cfturbo'] and receive this object as ctx.cfturbo.
  ctx.provide('cfturbo', createCfturboService(ctx))

  ctx.effect(() => () => {
    if (disposeRegistration) {
      try {
        disposeRegistration()
      } catch {
        // mcpManager may already have withdrawn the registration on unload.
      }
      disposeRegistration = undefined
      mountedRegistration = undefined
      mountedSnapshot = ''
    }
  })
}
