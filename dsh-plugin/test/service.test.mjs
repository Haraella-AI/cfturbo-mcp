import assert from 'node:assert/strict'
import { test } from 'node:test'

import { SERVER_NAME, TOOL_PREFIX } from '../src/constants.js'
import { CfturboError } from '../src/errors.js'
import { createCfturboService } from '../src/service.js'

function connectedView(overrides = {}) {
  return {
    name: SERVER_NAME,
    configured: false,
    status: { state: 'connected', toolCount: 23, connectedAt: 1 },
    ...overrides,
  }
}

test('status summarizes only this plugin server and stays stable', () => {
  const ctx = {
    mcpManager: { list: () => [{ name: 'pump', status: { state: 'closed' } }, connectedView()] },
  }
  const service = createCfturboService(ctx)
  assert.deepEqual(service.status(), {
    serverName: 'cfturbo',
    state: 'connected',
    ready: true,
    toolCount: 23,
  })

  ctx.mcpManager.list = () => [{
    name: SERVER_NAME,
    status: { state: 'reconnecting', attempt: 2, maxAttempts: 10, nextRetryAtMs: 2, lastError: 'bridge exited' },
  }]
  assert.deepEqual(service.status(), {
    serverName: 'cfturbo',
    state: 'reconnecting',
    ready: false,
    toolCount: 0,
    lastError: 'bridge exited',
  })

  ctx.mcpManager.list = () => []
  assert.deepEqual(service.status(), {
    serverName: 'cfturbo',
    state: 'unregistered',
    ready: false,
    toolCount: 0,
  })
})

test('service is immutable and lists only CFturbo tools', () => {
  const scope = { id: 'agent-1' }
  let seenScope
  const ctx = {
    tools: {
      getAll(requestedScope) {
        seenScope = requestedScope
        return [
          { name: 'pwsh', description: 'unrelated', parameters: {} },
          { name: `${TOOL_PREFIX}sim_run`, description: 'Run solver.', parameters: { type: 'object', properties: {} } },
          { name: `${TOOL_PREFIX}env_preflight`, description: 'Preflight.', parameters: { type: 'object', properties: {} } },
        ]
      },
    },
  }
  const service = createCfturboService(ctx)
  assert.equal(Object.isFrozen(service), true)
  assert.deepEqual(service.listTools(scope), [
    {
      name: 'sim_run',
      registeredName: `${TOOL_PREFIX}sim_run`,
      description: 'Run solver.',
      parameters: { type: 'object', properties: {} },
    },
    {
      name: 'env_preflight',
      registeredName: `${TOOL_PREFIX}env_preflight`,
      description: 'Preflight.',
      parameters: { type: 'object', properties: {} },
    },
  ])
  assert.equal(seenScope, scope)
})

test('callTool uses DSH tools.execute with the prefixed name and execution context', async () => {
  const agent = { id: 'agent-1' }
  const controller = new AbortController()
  let captured
  const value = { content: [{ type: 'text', text: '[]' }] }
  const ctx = {
    tools: {
      async execute(input) {
        captured = input
        return {
          results: [{ callId: input.calls[0].id, result: { isError: false, value, content: [] } }],
          additionalContexts: [],
          concluded: false,
        }
      },
    },
  }
  const service = createCfturboService(ctx)

  const result = await service.callTool('env_preflight', {}, { agent, signal: controller.signal })

  assert.equal(result, value)
  assert.equal(captured.calls.length, 1)
  assert.equal(captured.calls[0].type, 'tool-call')
  assert.equal(captured.calls[0].name, `${TOOL_PREFIX}env_preflight`)
  assert.equal(captured.signal, controller.signal)
  assert.equal(captured.agent, agent)
  assert.equal(captured.log, undefined)
  assert.equal(captured.toolStep, undefined)
})

test('callTool accepts an already-qualified name and defaults omitted arguments', async () => {
  let captured
  const ctx = {
    tools: {
      async execute(input) {
        captured = input
        return {
          results: [{ callId: input.calls[0].id, result: { isError: false, value: { content: [] }, content: [] } }],
        }
      },
    },
  }
  const service = createCfturboService(ctx)
  await service.callTool(`${TOOL_PREFIX}env_preflight`)
  assert.equal(captured.calls[0].name, `${TOOL_PREFIX}env_preflight`)
  assert.deepEqual(JSON.parse(captured.calls[0].arguments), {})
  assert.ok(captured.signal instanceof AbortSignal)
  assert.equal(captured.agent, undefined)
})

test('callTool rejects malformed names and arguments before dispatch', async () => {
  let dispatched = false
  const service = createCfturboService({
    tools: { async execute() { dispatched = true } },
  })

  for (const name of ['', '   ', 42, `${TOOL_PREFIX}`, 'mcp__pump__search_book']) {
    await assert.rejects(
      service.callTool(name),
      error => error instanceof CfturboError && error.code === 'INVALID_ARGUMENT',
    )
  }
  await assert.rejects(service.callTool('env_preflight', null), { code: 'INVALID_ARGUMENT' })
  await assert.rejects(service.callTool('env_preflight', []), { code: 'INVALID_ARGUMENT' })

  const cyclic = {}
  cyclic.self = cyclic
  await assert.rejects(service.callTool('env_preflight', cyclic), { code: 'INVALID_ARGUMENT' })
  assert.equal(dispatched, false)
})

test('upstream tool failures become structured CfturboError values', async () => {
  const ctx = {
    tools: {
      async execute(input) {
        return {
          results: [{
            callId: input.calls[0].id,
            result: {
              isError: true,
              error: { message: 'runtime is not ready', info: { name: 'McpToolError', code: 'MCP_SERVER_UNAVAILABLE' } },
              content: [{ type: 'text', text: 'runtime is not ready' }],
            },
          }],
        }
      },
    },
  }
  const service = createCfturboService(ctx)
  await assert.rejects(
    service.callTool('env_preflight'),
    error => error instanceof CfturboError
      && error.code === 'UPSTREAM_ERROR'
      && error.message === 'runtime is not ready'
      && error.cause?.info?.code === 'MCP_SERVER_UNAVAILABLE',
  )
})

test('a missing tool outcome is reported as an invalid result', async () => {
  const service = createCfturboService({
    tools: { async execute() { return { results: [] } } },
  })
  await assert.rejects(service.callTool('env_preflight'), { code: 'INVALID_RESULT' })
})
