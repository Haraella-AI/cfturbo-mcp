import { TOOL_PREFIX } from '../src/constants.js'

export function makeAgent(id) {
  const restrictions = []
  return {
    restrictions,
    agent: {
      id,
      ctx: {
        tools: {
          restrict(filter) {
            const record = { filter, disposed: false }
            restrictions.push(record)
            return () => { record.disposed = true }
          },
        },
      },
    },
  }
}

export function makeHost(options = {}) {
  const provided = []
  const guards = []
  const listeners = new Map()
  const cleanups = []
  const registrations = []
  const restartCalls = []
  const connectorRegistrations = []
  const agentRecords = [...(options.agents || [])]
  const officialTools = options.officialTools || []
  const servers = options.servers || []
  const connectorAccounts = options.connectorAccounts === false
    ? undefined
    : {
      register(registration) {
        connectorRegistrations.push(registration)
        return () => {}
      },
    }
  const ctx = {
    mcpManager: {
      list: () => servers,
      register(name, entry) {
        const record = { name, entry, disposed: false }
        registrations.push(record)
        return () => { record.disposed = true }
      },
      async restart(name) {
        restartCalls.push(name)
      },
    },
    connectorAccounts,
    agents: { list: () => agentRecords.map(record => record.agent) },
    tools: {
      getAll: () => officialTools,
      guard(guard) {
        guards.push(guard)
        return () => {}
      },
    },
    provide(serviceName, value) {
      provided.push({ serviceName, value })
    },
    logger: { error() {}, warn() {} },
    on(event, listener) {
      if (!listeners.has(event)) listeners.set(event, [])
      listeners.get(event).push(listener)
      return () => {
        const current = listeners.get(event) || []
        const at = current.indexOf(listener)
        if (at >= 0) current.splice(at, 1)
      }
    },
    inject(deps, callback) {
      const scope = { ...ctx, effect: ctx.effect }
      for (const dep of deps) {
        if (ctx[dep] === undefined) return { dispose() {} }
        scope[dep] = ctx[dep]
      }
      return callback(scope)
    },
    effect(setup) {
      const cleanup = setup()
      if (typeof cleanup === 'function') cleanups.push(cleanup)
      return () => {
        if (typeof cleanup === 'function') cleanup()
      }
    },
  }
  return {
    ctx,
    provided,
    guards,
    listeners,
    cleanups,
    registrations,
    restartCalls,
    connectorRegistrations,
    connectorAccounts,
    agentRecords,
    emit(event, payload) {
      for (const listener of listeners.get(event) || []) listener(payload)
    },
    cleanup() {
      for (const cleanup of cleanups.splice(0)) cleanup()
    },
  }
}

export function fullToolNames(rawNames) {
  return rawNames.map(name => `${TOOL_PREFIX}${name}`)
}
