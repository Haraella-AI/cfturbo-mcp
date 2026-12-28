/** Minimal React hook runtime for exercising the Client page in-process. */
export function createReactRuntime() {
  let focused = null
  let dirty = false
  let inPass = false
  let deferSchedules = false
  let rootComponent = null
  let rootProps = null
  let tree = null
  let currentCtx = null
  let hookIndex = 0
  let pendingEffects = []
  const contexts = new Map()

  function schedule() {
    dirty = true
    if (!inPass && !deferSchedules) renderPass()
  }

  function renderPass() {
    let first = true
    while (first || dirty) {
      first = false
      dirty = false
      inPass = true
      pendingEffects = []
      tree = expand(React.createElement(rootComponent, rootProps))
      inPass = false
      const effects = pendingEffects
      pendingEffects = []
      deferSchedules = true
      try {
        for (const effect of effects) effect()
      } finally {
        deferSchedules = false
      }
    }
  }

  function expand(node) {
    if (Array.isArray(node)) return node.map(expand)
    if (node == null || typeof node === 'boolean') return node
    if (typeof node === 'string' || typeof node === 'number') return node
    if (typeof node.type === 'function') {
      const prevCtx = currentCtx
      const prevIndex = hookIndex
      let ctx = contexts.get(node.type)
      if (!ctx) {
        ctx = { list: [], pending: [] }
        contexts.set(node.type, ctx)
      }
      currentCtx = ctx
      hookIndex = 0
      ctx.pending = []
      const out = node.type({ ...node.props, children: node.children })
      currentCtx = prevCtx
      hookIndex = prevIndex
      pendingEffects.push(...ctx.pending)
      return expand(out)
    }
    const children = []
    for (const child of node.children || []) {
      if (Array.isArray(child)) children.push(...child.map(expand))
      else children.push(expand(child))
    }
    const expanded = { type: node.type, props: node.props, children }
    if (node.props && node.props.ref && typeof node.props.ref === 'object') {
      node.props.ref.current = {
        disabled: Boolean(node.props.disabled),
        focus() { focused = expanded },
      }
    }
    return expanded
  }

  const React = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children: children.flat() }
    },
    useState(initial) {
      const ctx = currentCtx
      const index = hookIndex++
      if (!(index in ctx.list)) ctx.list[index] = typeof initial === 'function' ? initial() : initial
      return [ctx.list[index], (next) => {
        const value = typeof next === 'function' ? next(ctx.list[index]) : next
        if (Object.is(value, ctx.list[index])) return
        ctx.list[index] = value
        schedule()
      }]
    },
    useRef(initial) {
      const ctx = currentCtx
      const index = hookIndex++
      if (!(index in ctx.list)) ctx.list[index] = { current: initial }
      return ctx.list[index]
    },
    useEffect(effect, deps) {
      const ctx = currentCtx
      const index = hookIndex++
      const prev = ctx.list[index]
      const changed = !prev || deps === undefined
        || !prev.deps || deps.length !== prev.deps.length
        || deps.some((value, at) => !Object.is(value, prev.deps[at]))
      const hook = prev || { deps: undefined, cleanup: undefined }
      if (changed) {
        hook.deps = deps
        if (typeof hook.cleanup === 'function') ctx.pending.push(hook.cleanup)
        ctx.pending.push(() => { hook.cleanup = effect() || undefined })
      }
      ctx.list[index] = hook
    },
  }

  return {
    React,
    get tree() { return tree },
    get focused() { return focused },
    render(component, props) {
      rootComponent = component
      rootProps = props
      renderPass()
      return this
    },
    update(props) {
      rootProps = props
      renderPass()
      return this
    },
    batch(fn) {
      deferSchedules = true
      try {
        return fn()
      } finally {
        deferSchedules = false
        if (dirty) renderPass()
      }
    },
  }
}

export function collect(node, predicate, out = []) {
  if (typeof node === 'string') {
    if (predicate(node)) out.push(node)
  } else if (Array.isArray(node)) {
    for (const item of node) collect(item, predicate, out)
  } else if (node && typeof node === 'object') {
    if (predicate(node)) out.push(node)
    if (node.children) collect(node.children, predicate, out)
  }
  return out
}

export function textOf(node) {
  return collect(node, value => typeof value === 'string').join('')
}

export function findButton(tree, label) {
  return collect(tree, node => node.type === 'button' && textOf(node).includes(label))[0]
}
