/** Error thrown by the public CFturbo service when a call cannot complete. */
export class CfturboError extends Error {
  /**
   * @param {string} message
   * @param {'INVALID_ARGUMENT' | 'INVALID_RESULT' | 'UPSTREAM_ERROR'} code
   * @param {{ cause?: unknown }} [options]
   */
  constructor(message, code, options) {
    super(message, options)
    this.name = 'CfturboError'
    this.code = code
  }
}
