/**
 * Run all tests in this process. This avoids the Node test runner spawning one
 * child per file, which is blocked by the DSH Windows sandbox (spawn EPERM).
 */
import './connection-config.test.mjs'
import './runtime.test.mjs'
import './service.test.mjs'
import './plugin.test.mjs'
import './connection-account.test.mjs'
import './client.test.mjs'
