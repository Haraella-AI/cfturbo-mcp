/**
 * CFturbo MCP connection — DSH Client half.
 *
 * Adds connection settings to the plugin's own page through
 * plugins.bundle.settings. The live connection status above it is rendered by
 * the official connector-account UI from Host data. Settings are read and saved
 * through ctx.configForms, using the Host-owned revision and sparse user
 * overrides.
 */
window.__ModuleLoader__.load({
  id: '@local/cfturbo-mcp-connection',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const NS = 'cfturboMcpConfig'

    // Keep the controls local to this plugin so no private Host Client module is
    // part of the public plugin boundary. Markup and theme tokens mirror the
    // built-in settings controls used by the Designcenter MCP plugin.
    function Tag({ tone = 'neutral', children }) {
      return h('span', { className: 'cftmcp-tag', 'data-tone': tone }, children)
    }

    function InfoIcon({ size = 12 }) {
      return h('svg', {
        width: size,
        height: size,
        viewBox: '0 0 16 16',
        fill: 'none',
        'aria-hidden': 'true',
        focusable: 'false',
      },
      h('circle', {
        cx: 8, cy: 8, r: 6.5,
        stroke: 'currentColor',
        strokeWidth: 1,
        vectorEffect: 'non-scaling-stroke',
      }),
      h('path', {
        d: 'M8 7V11M8 4.5V5.5',
        stroke: 'currentColor',
        strokeWidth: 1,
        vectorEffect: 'non-scaling-stroke',
      }))
    }

    function SettingsValueField(props) {
      const [helpOpen, setHelpOpen] = React.useState(false)
      const helpId = `${props.id}-help`
      const messageId = `${props.id}-message`
      const hasMessage = props.invalid || Boolean(props.hint)
      const description = [
        hasMessage ? messageId : '',
        helpOpen ? helpId : '',
      ].filter(Boolean).join(' ')
      const controlProps = {
        id: props.id,
        className: props.multiline === true ? 'cftmcp-input cftmcp-textarea' : 'cftmcp-input',
        ...(props.multiline === true
          ? { rows: props.rows || 3, spellCheck: false }
          : { type: 'text', ...(props.numeric === true ? { inputMode: 'numeric' } : {}) }),
        ...(props.invalid ? { 'aria-invalid': true } : {}),
        'aria-describedby': description || undefined,
        value: props.text,
        ...(props.multiline === true ? {} : { placeholder: props.placeholder || '' }),
        disabled: props.disabled,
        onChange: event => props.onEdit(event.target.value),
      }
      return h('div', { className: 'cftmcp-field' },
        h('div', { className: 'cftmcp-field-head' },
          h('div', { className: 'cftmcp-field-label-group' },
            h('label', { className: 'cftmcp-field-label', htmlFor: props.id }, props.label),
            props.help
              ? h('button', {
                type: 'button',
                className: 'cftmcp-help-button',
                'aria-label': props.help.label,
                'aria-expanded': helpOpen,
                'aria-controls': helpId,
                onClick: () => setHelpOpen(open => !open),
              }, h(InfoIcon, { size: 12 }))
              : null),
          props.overridden
            ? h('span', { className: 'cftmcp-badges' },
              h(Tag, { tone: 'neutral' }, props.overriddenLabel),
              h('button', {
                type: 'button',
                className: 'cftmcp-reset',
                disabled: props.disabled,
                onClick: props.onReset,
              }, props.resetLabel))
            : null),
        props.multiline === true ? h('textarea', controlProps) : h('input', controlProps),
        hasMessage
          ? h('p', {
            id: messageId,
            className: props.invalid ? 'cftmcp-invalid' : 'cftmcp-hint',
          }, props.invalid ? props.invalidLabel : props.hint)
          : null,
        props.help && helpOpen
          ? h('div', {
            id: helpId,
            className: 'cftmcp-help',
            role: 'region',
            'aria-label': props.help.label,
          }, props.help.content)
          : null)
    }

    function SettingsForm(props) {
      const discard = React.useRef(props.onDiscard)
      discard.current = props.onDiscard
      React.useEffect(() => () => { discard.current() }, [])
      if (!props.state.available) {
        return h('p', { className: 'cftmcp-form-status', role: 'status' }, props.labels.unavailable)
      }
      const blocked = !props.state.dirty || props.state.invalid || props.state.saving
      return h('div', { className: 'cftmcp-form' },
        !props.state.writable
          ? h('p', { className: 'cftmcp-form-status', role: 'status' }, props.labels.readOnly)
          : null,
        props.children,
        h('div', { className: 'cftmcp-form-footer' },
          props.state.dirty && !props.state.saving
            ? h('p', { className: 'cftmcp-form-status', role: 'status' }, props.labels.dirty)
            : null,
          props.state.failed
            ? h('p', { className: 'cftmcp-form-status', role: 'status', 'data-kind': 'alert' }, props.labels.saveFailed)
            : null,
          h('button', {
            type: 'button',
            className: 'cftmcp-save',
            disabled: blocked,
            onClick: props.onSave,
          }, props.state.saving ? props.labels.saving : props.labels.save)))
    }

    const CONNECTION_DEFAULTS = {
      cfturboExe: 'C:\\Program Files\\CFturbo 2026.2.2\\CFturbo.exe',
      simericsPlusExe: 'C:\\Program Files\\Simerics\\SimericsMP+.exe',
      simericsMpExe: 'C:\\Program Files\\Simerics\\SimericsMP.exe',
      startupTimeoutMs: 30000,
      toolCallTimeoutMs: 60000,
      logLevel: 'INFO',
    }
    const LOG_LEVELS = Object.freeze(['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'])
    const CONNECTION_FIELDS = [
      { key: 'cfturboExe', type: 'text', wide: true },
      { key: 'simericsPlusExe', type: 'text', wide: true },
      { key: 'simericsMpExe', type: 'text', wide: true },
      { key: 'startupTimeoutMs', type: 'number', min: 1000, max: 600000 },
      { key: 'toolCallTimeoutMs', type: 'number', min: 1000, max: 3600000 },
      { key: 'logLevel', type: 'enum', values: LOG_LEVELS, wide: true },
    ]
    const CONN_COPY = {
      cfturboExe: {
        zh: ['CFturbo 可执行文件', 'CFturbo 可执行文件，用于按需的批处理更新与 Simerics 导出；提交作业后把手动打开的 Windows Terminal 用于一次性 worker。'],
        en: ['CFturbo executable', 'CFturbo executable used for on-demand parameter updates and Simerics export; run each job in a one-shot manually opened Windows Terminal worker.'],
      },
      simericsPlusExe: {
        zh: ['SimericsMP+ 可执行文件', '后台求解、已登记的手工网格运行与曲线实验使用的 SimericsMP+ 程序；首次网格由用户在 GUI 中手工建立并保存。'],
        en: ['SimericsMP+ executable', 'SimericsMP+ executable used for background solves, adopted manual-mesh runs and curves; the first mesh is built manually by the user in the GUI.'],
      },
      simericsMpExe: {
        zh: ['SimericsMP 可执行文件（可选）', '非 Plus 版本，仅作为兼容性探测路径。'],
        en: ['SimericsMP executable (optional)', 'Non-Plus compatibility probe only.'],
      },
      startupTimeoutMs: {
        zh: ['启动超时（毫秒）', '启动 Python、完成 MCP 握手并发现工具的预算；范围 1000–600000。'],
        en: ['Startup timeout (ms)', 'Budget to start Python, complete MCP negotiation and discover tools; range 1000–600000.'],
      },
      toolCallTimeoutMs: {
        zh: ['工具调用超时（毫秒）', '单次工具调用的超时；范围 1000–3600000。长任务应提交为异步作业。'],
        en: ['Tool-call timeout (ms)', 'Per-tool-call timeout; range 1000–3600000. Long engineering work should be submitted as a job.'],
      },
      logLevel: {
        zh: ['日志级别', 'DEBUG、INFO、WARNING、ERROR 或 CRITICAL；保存时会转为大写。'],
        en: ['Log level', 'DEBUG, INFO, WARNING, ERROR or CRITICAL; saved values are uppercased.'],
      },
    }

    const zh = {
      summary: 'CFturbo 与 Simerics 应用路径、超时和日志级别',
      connectionTitle: '连接设置',
      connectionHint: 'CFturbo 与 Simerics 应用路径、超时和日志级别。保存后由 Loader 重新加载 CFturbo MCP 连接。',
      save: '保存',
      discard: '撤销修改',
      reset: '恢复默认值',
      saving: '正在保存设置…',
      saved: '已保存；连接设置改动会重新加载 MCP 连接。',
      rejected: '宿主未接受本次修改；草稿已保留，请检查后重试。',
      unavailable: '宿主没有提供此插件行的配置表单，请检查插件管理器中的加载错误。',
      notWritable: '当前 profile 只读，无法保存。',
      dirty: '有未保存的修改',
      loading: '正在加载配置…',
      invalidNumber: '请输入有效范围内的整数',
      invalidField: '此项格式无效',
      invalidLogLevel: '请输入 DEBUG、INFO、WARNING、ERROR 或 CRITICAL',
      overridden: '已覆盖',
      resetField: '恢复默认',
      fieldHelp: '字段说明',
    }
    const en = {
      summary: 'CFturbo and Simerics application paths, timeouts and log level',
      connectionTitle: 'Connection settings',
      connectionHint: 'CFturbo and Simerics application paths, timeouts and log level. Saving reloads the CFturbo MCP connection through the Loader.',
      save: 'Save',
      discard: 'Discard',
      reset: 'Restore default values',
      saving: 'Saving settings…',
      saved: 'Saved; connection changes reload the MCP connection.',
      rejected: 'The Host did not accept this change. Your draft is still here; review it and try again.',
      unavailable: 'The Host did not provide the configuration form for this plugin row. Check Plugin Manager diagnostics and retry.',
      notWritable: 'The current profile is read-only.',
      dirty: 'Unsaved changes',
      loading: 'Loading configuration…',
      invalidNumber: 'Enter a valid integer within range',
      invalidField: 'This value is invalid',
      invalidLogLevel: 'Enter DEBUG, INFO, WARNING, ERROR or CRITICAL',
      overridden: 'Overridden',
      resetField: 'Reset to default',
      fieldHelp: 'field help',
    }
    for (const [fieldName, copy] of Object.entries(CONN_COPY)) {
      zh[`conn.${fieldName}.label`] = copy.zh[0]
      zh[`conn.${fieldName}.hint`] = copy.zh[1]
      en[`conn.${fieldName}.label`] = copy.en[0]
      en[`conn.${fieldName}.hint`] = copy.en[1]
    }

    const css = `
.cftmcp-page { display: flex; flex-direction: column; min-width: 0; color: var(--dsw-alias-label-primary); font-size: 13px; line-height: 1.5; }
.cftmcp-note { margin: 0; font-size: 12px; line-height: 1.5; color: var(--dsw-alias-label-tertiary); }
.cftmcp-note:focus-visible { outline: var(--dsw-focus-ring-width) solid var(--dsw-focus-ring-color, var(--dsw-alias-state-business-primary)); outline-offset: 1px; border-radius: var(--dsw-radius-sm); }
.cftmcp-note[data-kind="alert"] { color: var(--dsw-alias-label-error); }
.cftmcp-section { min-width: 0; padding: 16px 0; }
.cftmcp-section-title { margin: 0; font-size: 13px; font-weight: 600; line-height: 1.5; color: var(--dsw-alias-label-primary); }
.cftmcp-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 16px; }
.cftmcp-field { display: flex; flex-direction: column; gap: 6px; padding: 12px 0; min-width: 0; }
.cftmcp-field-wrap { min-width: 0; }
.cftmcp-field-wide { grid-column: 1 / -1; }
.cftmcp-field-head { display: flex; align-items: center; gap: 8px; }
.cftmcp-field-label-group { display: flex; align-items: center; gap: 4px; flex: 1; min-width: 0; }
.cftmcp-field-label { flex: 0 1 auto; min-width: 0; font-size: 13px; font-weight: 500; line-height: 1.5; color: var(--dsw-alias-label-primary); }
.cftmcp-badges { display: inline-flex; align-items: center; gap: 8px; }
.cftmcp-reset { border: none; background: none; padding: 0; font: inherit; font-size: 12px; line-height: 1.5; color: var(--dsw-alias-label-secondary); cursor: pointer; }
.cftmcp-reset:hover:not(:disabled) { color: var(--dsw-alias-label-primary); }
.cftmcp-reset:disabled { cursor: default; }
.cftmcp-tag { display: inline-flex; align-items: center; border-radius: 999px; corner-shape: round; padding: 1px 8px; font-size: 11px; line-height: 17px; font-weight: 500; white-space: nowrap; }
.cftmcp-tag[data-tone='neutral'] { background: var(--dsw-alias-bg-module-platform); color: var(--dsw-alias-label-secondary); }
.cftmcp-help-button { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 24px; height: 24px; padding: 0; border: 0; border-radius: var(--dsw-radius-sm); background: none; color: var(--dsw-alias-label-tertiary); cursor: pointer; }
.cftmcp-help-button[aria-expanded='true'] { background: var(--dsw-alias-bg-layer-4); color: var(--dsw-alias-label-secondary); }
@media (hover: hover) { .cftmcp-help-button:hover { background: var(--dsw-alias-bg-layer-4); color: var(--dsw-alias-label-secondary); } }
.cftmcp-help-button:focus-visible { outline: var(--dsw-focus-ring-width) solid var(--dsw-focus-ring-color, var(--dsw-alias-state-business-primary)); outline-offset: 1px; }
.cftmcp-help { margin: 0; padding: 10px 0 0; font-size: 12px; line-height: 1.6; color: var(--dsw-alias-label-secondary); }
.cftmcp-help > p { margin: 0; }
.cftmcp-help > p:not(:first-child) { margin-top: 8px; }
.cftmcp-input { box-sizing: border-box; width: 100%; height: 34px; padding: 0 12px; border: 0.5px solid var(--dsw-alias-border-l4); border-radius: var(--dsw-radius-md); background: var(--dsw-alias-bg-layer-3); font: inherit; font-size: 13px; line-height: 1.5; color: var(--dsw-alias-label-primary); }
.cftmcp-input:focus-visible { outline: none; border-color: var(--dsw-alias-state-business-primary); }
.cftmcp-input:disabled { color: var(--dsw-alias-label-tertiary); cursor: default; }
.cftmcp-input[aria-invalid='true'] { border-color: var(--dsw-alias-state-error-primary); }
.cftmcp-textarea { height: auto; min-height: 68px; padding: 8px 12px; resize: vertical; }
.cftmcp-hint { margin: 0; font-size: 12px; line-height: 1.5; color: var(--dsw-alias-label-tertiary); }
.cftmcp-invalid { margin: 0; font-size: 12px; line-height: 1.5; color: var(--dsw-alias-state-error-primary); }
.cftmcp-form { display: flex; flex-direction: column; min-width: 0; }
.cftmcp-form-status { flex: 1; min-width: 0; margin: 0 0 12px; font-size: 12px; line-height: 1.5; color: var(--dsw-alias-label-tertiary); }
.cftmcp-form-status[data-kind='alert'] { color: var(--dsw-alias-label-error); }
.cftmcp-form-footer { display: flex; align-items: center; gap: 8px; position: sticky; bottom: 0; z-index: 2; margin-top: 8px; padding: 10px 0 12px; border-top: 0.5px solid var(--dsw-alias-border-l1); background: var(--dsw-alias-bg-base); }
.cftmcp-form-footer .cftmcp-form-status { margin: 0; }
.cftmcp-save { appearance: none; flex: none; border: 1px solid transparent; border-radius: var(--dsw-radius-md); padding: 5px 14px; font: inherit; font-size: 13px; line-height: 1.5; cursor: pointer; background: var(--dsw-alias-label-primary); color: var(--dsw-alias-bg-layer-3); }
.cftmcp-save:disabled { opacity: 0.4; cursor: default; }
.cftmcp-save:focus-visible { outline: var(--dsw-focus-ring-width) solid var(--dsw-focus-ring-color, var(--dsw-alias-state-business-primary)); outline-offset: 1px; }
`

    function hasOwn(object, key) {
      return Object.prototype.hasOwnProperty.call(object, key)
    }

    function fieldDisplay(field, value) {
      if (field.type === 'lines') {
        return Array.isArray(value) ? value.join('\n') : (value === undefined || value === null ? '' : String(value))
      }
      return value === undefined || value === null ? '' : String(value)
    }

    function parseField(field, raw) {
      if (field.type === 'number') {
        const textValue = String(raw).trim()
        if (!/^\d+$/.test(textValue)) return { ok: false }
        const number = Number(textValue)
        if (!Number.isSafeInteger(number) || number < field.min || number > field.max) return { ok: false }
        return { ok: true, value: number }
      }
      if (field.type === 'enum') {
        const textValue = String(raw).trim().toUpperCase()
        return field.values.includes(textValue) ? { ok: true, value: textValue } : { ok: false }
      }
      if (field.type === 'lines') {
        const lines = String(raw).split(/\r?\n/).map(line => line.trim()).filter(line => line.length > 0)
        return lines.length > 0 ? { ok: true, value: lines } : { ok: false }
      }
      // Image/application/source/state paths are optional: a blank value is
      // meaningful (use the Python-side default or disable the registration).
      return { ok: true, value: String(raw).trim() }
    }

    // Connection fields are scalar settings with sparse overrides: clearing a
    // field restores the inherited value instead of pinning it in the user layer.
    function buildConnectionOps(view, defaults, user) {
      const ops = []
      const invalid = []
      for (const field of CONNECTION_FIELDS) {
        const desired = view[field.key]
        const parsed = parseField(field, desired)
        if (!parsed.ok) {
          invalid.push(field)
          continue
        }
        const inherited = parseField(field, defaults[field.key])
        if (inherited.ok && parsed.value === inherited.value) {
          if (hasOwn(user, field.key)) ops.push({ op: 'unset', path: [field.key] })
          continue
        }
        ops.push({ op: 'set', path: [field.key], value: parsed.value })
      }
      return { ops, invalid }
    }

    function ConfigPage(props) {
      const t = props.t || ((key) => key)
      const form = props.form || null
      const state = form && form.state ? form.state : null
      const mutate = form && typeof form.mutate === 'function' ? form.mutate : null
      const live = state && state.value && typeof state.value === 'object' ? state.value : {}
      const base = state && state.base && typeof state.base === 'object' ? state.base : {}
      const user = state && state.user && typeof state.user === 'object' ? state.user : {}
      const liveConnection = {}
      const baseConnection = {}
      for (const field of CONNECTION_FIELDS) {
        liveConnection[field.key] = fieldDisplay(
          field,
          live[field.key] !== undefined ? live[field.key] : CONNECTION_DEFAULTS[field.key],
        )
        baseConnection[field.key] = fieldDisplay(
          field,
          base[field.key] !== undefined ? base[field.key] : CONNECTION_DEFAULTS[field.key],
        )
      }
      const [connDraft, setConnDraft] = React.useState(null)
      const [notice, setNotice] = React.useState(null)
      const [busy, setBusy] = React.useState(false)
      const noticeRef = React.useRef(null)
      React.useEffect(() => {
        if (notice && noticeRef.current) noticeRef.current.focus()
      }, [notice])

      if (props.view === 'summary') return h('span', null, t('summary'))
      if (!form || !state || !mutate || state.status === 'unavailable') {
        return h('div', { className: 'cftmcp-page' },
          h('style', null, css),
          h('p', { className: 'cftmcp-note' }, t('unavailable')),
        )
      }
      if (state.status === 'loading') {
        return h('div', { className: 'cftmcp-page' },
          h('style', null, css),
          h('p', { className: 'cftmcp-note' }, t('loading')),
        )
      }

      const writable = state.writable !== false
      const connView = connDraft === null
        ? liveConnection
        : Object.fromEntries(CONNECTION_FIELDS.map(field => [
          field.key,
          hasOwn(connDraft, field.key) ? connDraft[field.key] : liveConnection[field.key],
        ]))
      const connectionPlan = buildConnectionOps(connView, baseConnection, user)
      const pendingConnection = connDraft === null
        ? { ops: [], invalid: [] }
        : connectionPlan
      const isDirty = pendingConnection.ops.length > 0 || pendingConnection.invalid.length > 0
      const editConnection = (name, value) => {
        if (!writable || busy) return
        setNotice(null)
        setConnDraft(current => ({ ...(current || {}), [name]: value }))
      }

      const performSave = async () => {
        if (!mutate) {
          setNotice({ kind: 'alert', text: t('unavailable') })
          return
        }
        if (connectionPlan.invalid.length > 0) return
        const ops = connDraft === null ? [] : connectionPlan.ops
        if (ops.length === 0) return
        setBusy(true)
        setNotice(null)
        try {
          const accepted = await mutate(ops, state.revision)
          if (accepted === true) {
            setConnDraft(null)
            setNotice({ kind: 'status', text: t('saved') })
          } else {
            setNotice({ kind: 'alert', text: t('rejected') })
          }
        } catch (err) {
          setNotice({ kind: 'alert', text: String((err && err.message) || err) })
        } finally {
          setBusy(false)
        }
      }

      const submit = () => {
        if (!writable || busy || !isDirty) return
        if (connectionPlan.invalid.length > 0) return
        void performSave()
      }

      const renderConnectionField = (field) => {
        const id = `cfturbo-connection-${field.key}`
        const label = t(`conn.${field.key}.label`)
        const hint = t(`conn.${field.key}.hint`)
        const overridden = connDraft !== null && hasOwn(connDraft, field.key)
          ? connView[field.key] !== baseConnection[field.key]
          : hasOwn(user, field.key)
        const invalid = connectionPlan.invalid.some(item => item.key === field.key)
        const disabled = !writable || busy
        return h('div', {
          key: field.key, 'data-cftmcp-field': field.key,
          className: field.wide ? 'cftmcp-field-wrap cftmcp-field-wide' : 'cftmcp-field-wrap',
        },
          h(SettingsValueField, {
            id,
            label,
            help: {
              label: `${label} ${t('fieldHelp')}`,
              content: h('p', null, hint),
            },
            text: connView[field.key],
            overridden,
            invalid,
            overriddenLabel: t('overridden'),
            resetLabel: t('resetField'),
            invalidLabel: field.type === 'number'
              ? t('invalidNumber')
              : field.type === 'enum' ? t('invalidLogLevel') : t('invalidField'),
            disabled,
            ...(field.type === 'number' ? { numeric: true } : {}),
            onEdit: (text) => editConnection(field.key, text),
            onReset: () => editConnection(field.key, baseConnection[field.key]),
          }))
      }

      return h('div', { className: 'cftmcp-page', 'aria-busy': busy },
        h('style', null, css),
        h(SettingsForm, {
          labels: {
            unavailable: t('unavailable'),
            readOnly: t('notWritable'),
            saveFailed: t('rejected'),
            save: t('save'),
            saving: t('saving'),
            dirty: t('dirty'),
          },
          state: {
            available: true,
            writable,
            dirty: isDirty,
            invalid: connectionPlan.invalid.length > 0,
            saving: busy,
            failed: false,
          },
          onSave: submit,
          onDiscard: () => {
            setConnDraft(null)
            setNotice(null)
          },
        },
          h('section', { className: 'cftmcp-section', 'data-cftmcp-connection': 'true' },
            h('h3', { className: 'cftmcp-section-title' }, t('connectionTitle')),
            h('p', { className: 'cftmcp-hint' }, t('connectionHint')),
            h('div', { className: 'cftmcp-fields' }, CONNECTION_FIELDS.map(renderConnectionField)),
          ),
          notice ? h('p', {
            ref: noticeRef, tabIndex: -1,
            role: notice.kind === 'alert' ? 'alert' : 'status',
            'aria-live': notice.kind === 'alert' ? 'assertive' : 'polite',
            'data-kind': notice.kind,
            className: 'cftmcp-note',
          }, notice.text) : null,
        ),
      )
    }

    return {
      inject: ['slots', 'locale', 'configForms'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'cfturbo-mcp: dictionaries')
        const t = ctx.locale.bind(NS)
        const formScope = ctx.configForms.get('cfturbo-mcp')

        // Follow the Host-owned settings form: accepted Host values refresh
        // the draft-compatible form passed to ConfigPage, and writes go
        // through the same shared mutate queue as every other editor.
        function SettingsSection(props) {
          const [snapshot, setSnapshot] = React.useState(() => formScope.getSnapshot())
          React.useEffect(() => {
            let stopped = false
            const sync = () => { if (!stopped) setSnapshot(formScope.getSnapshot()) }
            const stop = formScope.subscribe(sync)
            sync()
            return () => {
              stopped = true
              if (typeof stop === 'function') stop()
            }
          }, [])
          const subject = props.subject
          const pkg = subject && subject.kind === 'bundle' ? subject.pkg : null
          if (!pkg || pkg.name !== '@local/cfturbo-mcp-connection') return null
          const form = {
            state: snapshot,
            mutate: (ops, revision) => formScope.mutate(ops, revision),
          }
          return h(ConfigPage, { ...props, form, t: props.t || t })
        }

        ctx.slots.inject('plugins.bundle.settings', () => ctx.slots.register({
          name: 'plugins.bundle.settings',
          id: 'cfturbo-mcp-settings',
          order: 10,
          locale: NS,
        }, SettingsSection))
      },
    }
  },
})
