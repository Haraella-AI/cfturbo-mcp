/**
 * CFturbo MCP connection — DSH Client half.
 *
 * Adds a native config form to this plugin row via plugins.row.config.
 * The form edits the same fields consumed by index.js on the Host side.
 */
window.__ModuleLoader__.load({
  id: '@local/cfturbo-mcp-connection',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const NS = 'cfturboMcpConfig'

    const zh = {
      title: 'CFturbo 设计控制',
      summary: '本地 CFturbo MCP Server 的 Python、目录与应用路径',
      pythonExe: 'Python 解释器',
      pythonExeHint: '能导入 cfturbo_mcp 的 Python 解释器，通常为本项目 .venv\\Scripts\\python.exe；Windows 上会自动改用同目录的 pythonw.exe 后台运行',
      serverRoot: '源码目录（可选）',
      serverRootHint: '开发期指向仓库 src 目录并注入 PYTHONPATH；已安装包时可留空',
      stateDir: 'MCP 状态目录',
      stateDirHint: 'SQLite、作业、工件与日志目录；由 MCP Server 独占写入',
      cfturboExe: 'CFturbo 可执行文件',
      cfturboExeHint: 'CFturbo 可执行文件，用于按需的批处理更新与 Simerics 导出；提交作业后把手动打开的 Windows Terminal 用于一次性 worker',
      simericsPlusExe: 'SimericsMP+ 可执行文件',
      simericsPlusExeHint: '后台求解、已登记的手工网格运行与曲线实验使用的 SimericsMP+ 程序；首次网格由用户在 GUI 中手工建立并保存',
      simericsMpExe: 'SimericsMP 可执行文件（可选）',
      simericsMpExeHint: '非 Plus 版本，仅作为兼容性探测路径',
      startupTimeoutMs: '启动超时（毫秒）',
      startupTimeoutHint: '启动 Python、MCP 握手并发现工具的预算；范围 1000–600000 毫秒，留空或无效时使用默认值 30000',
      toolCallTimeoutMs: '工具调用超时（毫秒）',
      toolCallTimeoutHint: '范围 1000–3600000 毫秒，留空或无效时使用默认值 60000；长任务应提交为异步作业，单次调用只做提交/查询',
      logLevel: '日志级别',
      logLevelHint: 'DEBUG、INFO、WARNING、ERROR 或 CRITICAL',
      save: '保存并重连',
      discard: '撤销修改',
      reset: '恢复默认',
      saved: '已保存；MCP Server 连接正在重建',
      current: '当前解释器',
      unavailable: '宿主没有把本插件的 Config 投影为设置表单。请检查插件管理器的加载错误后重试。',
      notWritable: '当前 profile 只读，无法保存。',
      dirty: '有未保存的修改',
    }

    const en = {
      title: 'CFturbo design control',
      summary: 'Python, directories and application paths for the local CFturbo MCP server',
      pythonExe: 'Python interpreter',
      pythonExeHint: 'A Python interpreter that can import cfturbo_mcp; normally this project\'s .venv\\Scripts\\python.exe. On Windows its pythonw.exe sibling is used automatically to avoid console windows',
      serverRoot: 'Source directory (optional)',
      serverRootHint: 'Development src directory added to PYTHONPATH; leave empty for an installed package',
      stateDir: 'MCP state directory',
      stateDirHint: 'SQLite, jobs, artifacts and logs; written only by the MCP server',
      cfturboExe: 'CFturbo executable',
      cfturboExeHint: 'CFturbo executable used for on-demand parameter updates and Simerics export; run each job in a one-shot manually opened Windows Terminal worker',
      simericsPlusExe: 'SimericsMP+ executable',
      simericsPlusExeHint: 'SimericsMP+ executable used for background solves, adopted manual-mesh runs and flow curves; the first mesh is built manually by the user in the GUI',
      simericsMpExe: 'SimericsMP executable (optional)',
      simericsMpExeHint: 'Non-Plus compatibility probe only',
      startupTimeoutMs: 'Startup timeout (ms)',
      startupTimeoutHint: 'Budget to start Python, complete MCP negotiation and discover tools; range 1000-600000 ms, blank or invalid uses the default 30000',
      toolCallTimeoutMs: 'Tool call timeout (ms)',
      toolCallTimeoutHint: 'Range 1000-3600000 ms; blank or invalid uses the default 60000. Long work must be submitted as a job; a call only submits or inspects',
      logLevel: 'Log level',
      logLevelHint: 'DEBUG, INFO, WARNING, ERROR or CRITICAL',
      save: 'Save and reconnect',
      discard: 'Discard',
      reset: 'Restore defaults',
      saved: 'Saved; the MCP server connection is being rebuilt',
      current: 'Interpreter in effect',
      unavailable: 'The Host did not project this row\'s Config into a settings form. Check Plugin Manager load diagnostics and retry.',
      notWritable: 'The current profile is read-only.',
      dirty: 'Unsaved changes',
    }

    const DEFAULTS = {
      pythonExe: '',
      serverRoot: '',
      stateDir: '',
      cfturboExe: '',
      simericsPlusExe: '',
      simericsMpExe: '',
      startupTimeoutMs: 30000,
      toolCallTimeoutMs: 60000,
      logLevel: 'INFO',
    }
    const NUMBERS = new Set(['startupTimeoutMs', 'toolCallTimeoutMs'])
    const TIMEOUT_LIMITS = {
      startupTimeoutMs: { min: 1000, max: 600000 },
      toolCallTimeoutMs: { min: 1000, max: 3600000 },
    }
    const PATH_FIELDS = ['pythonExe', 'serverRoot', 'stateDir', 'cfturboExe', 'simericsPlusExe', 'simericsMpExe']
    const CONTROL_FIELDS = ['startupTimeoutMs', 'toolCallTimeoutMs', 'logLevel']
    const LOG_LEVELS = new Set(['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'])

    const styles = {
      wrap: { display: 'flex', flexDirection: 'column', gap: '14px', maxWidth: '760px' },
      section: { fontSize: '12px', fontWeight: 700, letterSpacing: '0.04em', opacity: 0.65, marginTop: '4px' },
      field: { display: 'flex', flexDirection: 'column', gap: '4px' },
      label: { fontSize: '13px', fontWeight: 600 },
      hint: { fontSize: '12px', opacity: 0.65, lineHeight: 1.45 },
      input: {
        font: 'inherit', fontSize: '13px', padding: '6px 8px', borderRadius: '6px',
        color: 'inherit', background: 'transparent', width: '100%', boxSizing: 'border-box',
        border: '1px solid color-mix(in srgb, currentColor 28%, transparent)',
      },
      actions: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' },
      button: {
        font: 'inherit', fontSize: '13px', padding: '5px 12px', borderRadius: '6px',
        cursor: 'pointer', color: 'inherit', background: 'transparent',
        border: '1px solid color-mix(in srgb, currentColor 32%, transparent)',
      },
      primary: {
        font: 'inherit', fontSize: '13px', padding: '5px 14px', borderRadius: '6px',
        cursor: 'pointer', color: 'inherit',
        background: 'color-mix(in srgb, currentColor 12%, transparent)',
        border: '1px solid color-mix(in srgb, currentColor 38%, transparent)',
      },
      note: { fontSize: '12px', opacity: 0.75 },
      code: { fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace', fontSize: '12px' },
      divider: { height: '1px', background: 'color-mix(in srgb, currentColor 15%, transparent)' },
    }

    const textOf = (value) => value === undefined || value === null ? '' : String(value)

    function ConfigPage(props) {
      const t = props.t || ((key) => key)
      const form = props.form
      const state = form && form.state ? form.state : null
      const live = state && state.value ? state.value : {}
      const [draft, setDraft] = React.useState(null)
      const [notice, setNotice] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const liveKey = Object.keys(DEFAULTS).map((key) => textOf(live[key])).join('\u0000')
      React.useEffect(() => { setDraft(null) }, [liveKey])

      if (props.view === 'summary') return h('span', null, t('summary'))
      if (!state) return h('p', { style: styles.note }, t('unavailable'))
      const writable = state.writable !== false
      const view = draft || Object.fromEntries(Object.keys(DEFAULTS).map((key) => [key, textOf(live[key])]))
      const edit = (key) => (event) => {
        setNotice('')
        setDraft({ ...view, [key]: event.target.value })
      }

      const fieldNode = (key) => h('label', { key, style: styles.field },
        h('span', { style: styles.label }, t(key)),
        h('input', {
          type: 'text', inputMode: NUMBERS.has(key) ? 'numeric' : undefined,
          value: view[key], spellCheck: false, autoComplete: 'off',
          disabled: !writable || busy, onChange: edit(key), style: styles.input,
        }),
        h('span', { style: styles.hint }, t(key + 'Hint')),
      )

      const submit = async () => {
        setBusy(true)
        setNotice('')
        try {
          const ops = []
          for (const key of PATH_FIELDS) ops.push({ op: 'set', path: [key], value: view[key].trim() })
          for (const key of ['startupTimeoutMs', 'toolCallTimeoutMs']) {
            const raw = view[key].trim()
            const n = Number(raw)
            const limit = TIMEOUT_LIMITS[key]
            const value = raw === '' || !Number.isFinite(n)
              ? DEFAULTS[key]
              : Math.min(limit.max, Math.max(limit.min, Math.trunc(n)))
            ops.push({ op: 'set', path: [key], value })
          }
          const level = view.logLevel.trim().toUpperCase()
          ops.push({ op: 'set', path: ['logLevel'], value: LOG_LEVELS.has(level) ? level : DEFAULTS.logLevel })
          await form.mutate(ops, state.revision)
          setDraft(null)
          setNotice(t('saved'))
        } catch (err) {
          setNotice(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      const reset = async () => {
        setBusy(true)
        setNotice('')
        try {
          await form.mutate(Object.keys(DEFAULTS).map((key) => ({ op: 'unset', path: [key] })), state.revision)
          setDraft(null)
          setNotice(t('saved'))
        } catch (err) {
          setNotice(String((err && err.message) || err))
        } finally {
          setBusy(false)
        }
      }

      return h('div', { style: styles.wrap },
        h('div', { style: styles.section }, 'MCP Server'),
        PATH_FIELDS.map(fieldNode),
        h('div', { style: styles.divider }),
        h('div', { style: styles.section }, 'Runtime'),
        CONTROL_FIELDS.map(fieldNode),
        h('div', { style: styles.actions },
          h('button', { type: 'button', style: styles.primary, disabled: !writable || busy || draft === null, onClick: submit }, t('save')),
          h('button', { type: 'button', style: styles.button, disabled: !writable || busy || draft === null, onClick: () => { setDraft(null); setNotice('') } }, t('discard')),
          h('button', { type: 'button', style: styles.button, disabled: !writable || busy, onClick: reset }, t('reset')),
        ),
        h('p', { style: styles.note }, t('current') + '：', h('span', { style: styles.code }, textOf(live.pythonExe) || '—')),
        !writable ? h('p', { style: styles.note }, t('notWritable')) : null,
        notice ? h('p', { style: styles.note }, notice) : null,
      )
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'cfturbo-mcp: dictionaries')
        const t = ctx.locale.bind(NS)
        ctx.slots.inject('plugins.row.config', () => ctx.slots.register({
          name: 'plugins.row.config',
          key: '@local/cfturbo-mcp-connection#cfturbo-mcp',
          locale: NS,
        }, (props) => h(ConfigPage, { ...props, t: props.t || t })))
      },
    }
  },
})
