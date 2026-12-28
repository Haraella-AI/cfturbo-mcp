/**
 * Plugins-page connection section for the local CFturbo MCP server.
 *
 * The Host owns the live status and the reconnect operation; the official
 * connector-account UI renders them on the bundle page. The source mirrors
 * ctx.mcpManager, so refreshing the page starts no extra work.
 */
import { randomUUID } from 'node:crypto'

import { PACKAGE_NAME, SERVER_NAME } from './constants.js'

/** Stable account key and npm package whose bundle page shows the section. */
export const CONNECTION_KEY = PACKAGE_NAME
export const CONNECTION_PACKAGE = PACKAGE_NAME

/** LocalizedText carries every shipped language plus the required English fallback. */
function text(zh, en) {
  return { en, zh }
}

export const CONNECTION_OPERATIONS = Object.freeze([
  Object.freeze({
    kind: 'retry',
    notice: text(
      '已发起重连，实际连接结果以状态区为准。',
      'Reconnect requested; the connection status above reports the result.',
    ),
  }),
])

export const CONNECTION_COPY = Object.freeze({
  title: text('CFturbo 设计控制', 'CFturbo design control'),
  hint: text(
    '连接由 DSH 的 MCP 管理器持有；本机需要能导入 cfturbo_mcp 的 Python 解释器，以及已配置的 CFturbo 与 Simerics 应用。',
    'DSH\'s MCP manager owns this connection; locally it needs a Python interpreter that can import cfturbo_mcp plus configured CFturbo and Simerics applications.',
  ),
  activation: {
    title: text('连接 CFturbo MCP', 'Connect CFturbo MCP'),
    body: text(
      '填写 Python 解释器并保存后，连接本地 CFturbo MCP 服务。',
      'Set the Python interpreter and save to connect the local CFturbo MCP service.',
    ),
    connect: text('连接', 'Connect'),
  },
})

const RETRY = Object.freeze({
  label: text('重试', 'Retry'),
  command: Object.freeze({ kind: 'start', operation: 'retry' }),
  variant: 'primary',
})

const CONNECT = Object.freeze({
  label: text('连接', 'Connect'),
  command: Object.freeze({ kind: 'start', operation: 'retry' }),
  variant: 'primary',
})

const RECONNECT = Object.freeze({
  label: text('重新连接', 'Reconnect'),
  command: Object.freeze({ kind: 'start', operation: 'retry' }),
})

const CONNECT_COMMAND = Object.freeze({ kind: 'start', operation: 'retry' })

function failure(detail) {
  if (detail === undefined || detail === null || String(detail).trim() === '') return undefined
  return Object.freeze({
    text: text('连接失败。', 'Connection failed.'),
    details: Object.freeze([String(detail)]),
  })
}

/**
 * Map the MCP manager's current view of "cfturbo" to the section the Plugins
 * page shows.
 *
 * @param {{ account?: object, result?: object }} view Current source view.
 * @returns {object} ConnectorAccountDisplay for the official registry.
 */
export function presentConnection(view) {
  const server = view && view.account
  if (!server || !server.status) {
    return {
      phase: 'checking',
      status: text('正在检查连接…', 'Checking connection…'),
      buttons: [],
      notes: [],
    }
  }

  const status = server.status
  switch (status.state) {
    case 'connected': {
      const count = status.toolCount ?? 0
      return {
        phase: 'connected',
        status: text('已连接', 'Connected'),
        badge: text('已连接', 'Connected'),
        detail: text(
          `上游已加载 ${count} 个 MCP 工具。`,
          `${count} MCP tool${count === 1 ? '' : 's'} loaded upstream.`,
        ),
        buttons: [RECONNECT],
        notes: [],
      }
    }
    case 'connecting':
    case 'reconnecting':
      return {
        phase: 'connecting',
        status: text('正在连接…', 'Connecting…'),
        badge: text('连接中', 'Connecting'),
        buttons: [],
        notes: [],
      }
    case 'closed':
      return {
        phase: 'disconnected',
        status: text('未连接', 'Disconnected'),
        badge: text('未连接', 'Disconnected'),
        buttons: [CONNECT],
        connect: CONNECT_COMMAND,
        detail: text('MCP 服务已关闭，可重新连接。', 'The MCP service is closed. Connect again to restart it.'),
        notes: [],
      }
    case 'failed': {
      const recoverable = status.reason === 'gave-up' || status.reason === 'reconnect-disabled'
      const detail = status.reason === 'cleanup'
        ? status.result?.cleanupError
        : status.lastError
      if (recoverable) {
        return {
          phase: 'disconnected',
          status: text('未连接', 'Disconnected'),
          badge: text('未连接', 'Disconnected'),
          buttons: [CONNECT],
          connect: CONNECT_COMMAND,
          detail: text(
            '连接已失败，自动重试已停止，可重新连接。',
            'The connection failed and automatic retries stopped. Connect again to restart it.',
          ),
          notes: [],
          ...(failure(detail) === undefined ? {} : { failure: failure(detail) }),
        }
      }
      const retryable = status.reason === 'load'
      return {
        phase: 'unavailable',
        status: text('不可用', 'Unavailable'),
        badge: text('不可用', 'Unavailable'),
        buttons: retryable ? [RETRY] : [],
        detail: status.reason === 'unclosed-generation'
          ? text('连接清理未完成，需要重启 DSH。', 'Connection cleanup did not finish; restart DSH.')
          : status.reason === 'cleanup'
            ? text('连接清理失败，需要重启 DSH。', 'Connection cleanup failed; restart DSH.')
            : text('插件未能注册 MCP 服务。', 'The plugin could not register the MCP service.'),
        notes: [],
        ...(failure(detail) === undefined ? {} : { failure: failure(detail) }),
      }
    }
    case 'waiting-credentials':
      return {
        phase: 'unavailable',
        status: text('不可用', 'Unavailable'),
        badge: text('不可用', 'Unavailable'),
        buttons: [],
        detail: text(
          '连接缺少必要配置；请在下方连接设置中填写 Python 解释器并保存。',
          'The connection is missing required configuration; set the Python interpreter below and save.',
        ),
        notes: [],
        ...(failure(status.lastError) === undefined ? {} : { failure: failure(status.lastError) }),
      }
    case 'waiting-authorization':
      return {
        phase: 'unavailable',
        status: text('不可用', 'Unavailable'),
        badge: text('不可用', 'Unavailable'),
        buttons: [RETRY],
        detail: text('MCP 服务需要授权。', 'The MCP service requires authorization.'),
        notes: [],
        ...(failure(status.lastError) === undefined ? {} : { failure: failure(status.lastError) }),
      }
    case 'disabled':
      return {
        phase: 'unavailable',
        status: text('不可用', 'Unavailable'),
        badge: text('不可用', 'Unavailable'),
        buttons: [],
        detail: text('该 MCP 服务已被停用。', 'The MCP server is disabled.'),
        notes: [],
      }
    default:
      return {
        phase: 'unavailable',
        status: text('不可用', 'Unavailable'),
        badge: text('不可用', 'Unavailable'),
        buttons: [],
        notes: [],
      }
  }
}

/**
 * Create the connector-account source backed by the MCP manager.
 *
 * @param {object} ctx Host context carrying mcpManager.
 * @param {string} [serverName] Managed server name; fixed to "cfturbo".
 */
export function createConnectionSource(ctx, serverName = SERVER_NAME) {
  let result

  const readServer = () => {
    try {
      return ctx.mcpManager.list().find(item => item.name === serverName)
    } catch {
      return undefined
    }
  }

  const listeners = new Set()
  const notify = () => {
    for (const listener of listeners) listener()
  }

  return {
    snapshot() {
      const account = readServer()
      return result === undefined ? { account } : { account, result }
    },

    observe(listener) {
      listeners.add(listener)
      const stop = ctx.on('mcp-manager/status', (name) => {
        if (name === serverName) listener()
      })
      return () => {
        listeners.delete(listener)
        if (typeof stop === 'function') stop()
      }
    },

    // The manager publishes every status change; the view is always current.
    refresh() {},

    async start(kind) {
      if (kind !== 'retry') {
        throw new Error(`cfturbo-mcp: unknown page operation "${kind}"`)
      }
      result = undefined
      // restart() resolves after the manager remounts the server, before the
      // fresh transport has connected. A successful result therefore means the
      // request was accepted; the live status section remains authoritative.
      await ctx.mcpManager.restart(serverName)
      const id = randomUUID()
      result = { id, kind, outcome: 'succeeded' }
      notify()
      return id
    },

    async cancel() {},
  }
}
