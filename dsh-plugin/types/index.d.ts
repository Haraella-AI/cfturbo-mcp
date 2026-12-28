/**
 * Developer-facing contract exported by @local/cfturbo-mcp-connection.
 *
 * Tool plugins normally consume this through ctx.cfturbo after declaring
 * `inject: ['cfturbo']`; importing the package is only needed for types.
 */
export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [key: string]: JsonValue }

export type CfturboServerState =
  | 'unregistered'
  | 'disabled'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'waiting-credentials'
  | 'waiting-authorization'
  | 'closed'
  | 'failed'

export interface CfturboStatus {
  readonly serverName: 'cfturbo'
  readonly state: CfturboServerState
  readonly ready: boolean
  /** Live tool count while connected; zero in other states. */
  readonly toolCount: number
  readonly lastError?: string
}

export interface CfturboToolInfo {
  /** Raw tool name, for example env_preflight. */
  readonly name: string
  /** Exact DSH-registered name, for example mcp__cfturbo__env_preflight. */
  readonly registeredName: string
  readonly description: string
  readonly parameters: Record<string, unknown>
}

export interface CfturboCallOptions {
  /** The calling tool's execution agent. Pass exec.agent when available. */
  readonly agent?: object
  /** The calling tool's cancellation signal. Pass exec.signal. */
  readonly signal?: AbortSignal
}

/** Canonical MCP tool value returned by the DSH MCP adapter. */
export interface CfturboToolResult {
  readonly content: readonly JsonValue[]
  readonly structuredContent?: JsonValue
  readonly [key: string]: unknown
}

export type CfturboErrorCode =
  | 'INVALID_ARGUMENT'
  | 'INVALID_RESULT'
  | 'UPSTREAM_ERROR'

export declare class CfturboError extends Error {
  readonly code: CfturboErrorCode
  constructor(message: string, code: CfturboErrorCode, options?: { cause?: unknown })
}

export interface CfturboService {
  readonly apiVersion: 1
  status(): CfturboStatus
  /** Currently visible mcp__cfturbo__* tools in the DSH tool registry. */
  listTools(scope?: object): readonly CfturboToolInfo[]
  /** Calls a CFturbo MCP tool through the DSH execution pipeline. */
  callTool(
    name: string,
    args?: Record<string, unknown>,
    options?: CfturboCallOptions,
  ): Promise<CfturboToolResult>
}

export declare const API_VERSION: 1

declare module '@deepseek-ai/cordis' {
  interface Context {
    /** Available when the cfturbo-mcp core plugin is active. */
    cfturbo: CfturboService
  }
}
