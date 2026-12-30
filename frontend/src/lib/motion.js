// Small motion helpers. Everything here is a no-op on phones set to
// "reduce motion" and in browsers (or tests) without the Web Animations API.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

export function reducedMotion() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function canAnimate(el) {
  return !!el && typeof el.animate === 'function' && !reducedMotion()
}

// Arc paths: a small dot flies in an arc from one element to another.
export function flyArc(fromEl, toEl, { color = '#16a34a', duration = 450 } = {}) {
  if (!fromEl || !toEl || !canAnimate(document.body)) return
  const a = fromEl.getBoundingClientRect()
  const b = toEl.getBoundingClientRect()
  const x0 = a.left + a.width / 2, y0 = a.top + a.height / 2
  const x1 = b.left + Math.min(b.width / 2, 24), y1 = b.top + b.height / 2
  // Control point above both ends, so the dot rises and falls.
  const cx = (x0 + x1) / 2, cy = Math.min(y0, y1) - Math.max(60, Math.abs(x1 - x0) * 0.4)
  const dot = document.createElement('div')
  Object.assign(dot.style, {
    position: 'fixed', left: '0', top: '0', width: '14px', height: '14px', marginLeft: '-7px', marginTop: '-7px',
    borderRadius: '9999px', background: color, pointerEvents: 'none', zIndex: '80',
    boxShadow: '0 2px 6px rgb(0 0 0 / 0.2)',
  })
  document.body.appendChild(dot)
  const frames = []
  for (let i = 0; i <= 16; i++) {
    const t = i / 16
    const x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t ** 2 * x1
    const y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t ** 2 * y1
    const s = 1 - 0.4 * t
    frames.push({ transform: `translate(${x}px, ${y}px) scale(${s})`, opacity: t > 0.85 ? (1 - t) / 0.15 : 1 })
  }
  const anim = dot.animate(frames, { duration, easing: 'cubic-bezier(0.45, 0, 0.55, 1)' })
  const done = () => dot.remove()
  anim.onfinish = done
  anim.oncancel = done
  // A small bump on the target when the dot lands.
  setTimeout(() => {
    if (toEl.isConnected && typeof toEl.animate === 'function') {
      toEl.animate([{ transform: 'scale(1)' }, { transform: 'scale(1.06)' }, { transform: 'scale(1)' }],
        { duration: 250, easing: 'ease-out' })
    }
  }, duration - 60)
}

// Genie effect: the element shrinks towards a point at the bottom of the
// screen, narrowing faster than it shortens. Resolves when done (or at once).
export function genie(el, { toX, toY, duration = 380 } = {}) {
  if (!canAnimate(el)) return Promise.resolve()
  const r = el.getBoundingClientRect()
  const ox = (toX ?? window.innerWidth / 2) - r.left
  const oy = (toY ?? window.innerHeight) - r.top
  el.style.transformOrigin = `${ox}px ${oy}px`
  const anim = el.animate([
    { transform: 'scale(1, 1)', opacity: 1, borderRadius: '0px' },
    { transform: 'scale(0.35, 0.7)', opacity: 0.9, borderRadius: '24px', offset: 0.45 },
    { transform: 'scale(0.06, 0.04)', opacity: 0, borderRadius: '48px' },
  ], { duration, easing: 'cubic-bezier(0.55, 0, 0.75, 0.2)', fill: 'forwards' })
  return new Promise(resolve => {
    anim.onfinish = resolve
    anim.oncancel = resolve
    setTimeout(resolve, duration + 100) // never block navigation
  })
}

// Edge glow: components register "busy" and one glow shows while any is busy.
let busyCount = 0
const listeners = new Set()
const emit = () => listeners.forEach(l => l())
function subscribe(l) { listeners.add(l); return () => listeners.delete(l) }
const getBusy = () => busyCount > 0

export function useIsBusy() {
  return useSyncExternalStore(subscribe, getBusy, () => false)
}

export function useEdgeGlow(active) {
  useEffect(() => {
    if (!active) return
    busyCount++
    emit()
    return () => { busyCount--; emit() }
  }, [active])
}

// Save button phases for text morph: idle -> busy -> done/fail -> idle.
// run(fn) awaits fn; a thrown error or a resolved `false` counts as failed.
export function useSavePhase() {
  const [phase, setPhase] = useState('idle')
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  async function run(fn) {
    clearTimeout(timer.current)
    setPhase('busy')
    let ok = true
    try {
      const r = await fn()
      if (r === false) ok = false
    } catch (e) {
      ok = false
      setPhase('fail')
      timer.current = setTimeout(() => setPhase('idle'), 1500)
      throw e
    }
    setPhase(ok ? 'done' : 'fail')
    timer.current = setTimeout(() => setPhase('idle'), 1500)
    return ok
  }
  return [phase, run]
}

export function saveLabel(phase, idle = 'Opslaan') {
  return { busy: `${idle}…`, done: 'Opgeslagen ✓', fail: 'Mislukt' }[phase] ?? idle
}


// Same phases, derived from an existing busy flag: when busy turns off the
// label shows "done" (or "fail" when `failed` is true) for 1.5 s.
export function useBusyPhase(busy, failed = false) {
  const [after, setAfter] = useState(null)
  const wasBusy = useRef(busy)
  useEffect(() => {
    if (wasBusy.current && !busy) {
      setAfter(failed ? 'fail' : 'done')
      const id = setTimeout(() => setAfter(null), 1500)
      wasBusy.current = busy
      return () => clearTimeout(id)
    }
    wasBusy.current = busy
  }, [busy, failed])
  return busy ? 'busy' : after ?? 'idle'
}
