// Reusable animated pieces. Styling and the reduce-motion switch live in
// index.css ("Motion" section); JS helpers in lib/motion.js.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Loader2, Search } from 'lucide-react'
import { reducedMotion, useEdgeGlow, useIsBusy } from '../lib/motion'

// True when extra, temporary elements (an outgoing label or icon) are worth
// rendering: not on reduce-motion phones, not in browsers or tests without
// animation support (they would never be cleaned up there).
function animates() {
  return typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function' && !reducedMotion()
}

// ---- Ring to checkbox ----
// Use currentColor for the filled colour, e.g. className="text-green-600".
export function RingCheck({ on, size = 28, className = 'text-green-600' }) {
  return (
    <svg className={`ring-check ${className}`} data-on={on ? 'true' : 'false'} width={size} height={size}
      viewBox="0 0 28 28" aria-hidden="true">
      <circle className="rc-ring" cx="14" cy="14" r="12.5" strokeWidth="2" />
      <circle className="rc-fill" cx="14" cy="14" r="13.5" />
      <path className="rc-tick" d="M8.5 14.5l3.8 3.8 7.2-8" />
    </svg>
  )
}

// ---- Odometer ----
// Digits roll to a new value. On first render they simply appear.
export function Odometer({ value, className = '' }) {
  const text = value == null ? '' : String(value)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    const id = requestAnimationFrame(() => setReady(true))
    return () => cancelAnimationFrame(id)
  }, [])
  const chars = [...text]
  return (
    <span className={`odo ${className}`} data-ready={ready ? 'true' : 'false'}>
      <span className="sr-only">{text}</span>
      {chars.map((c, i) => {
        const key = chars.length - i // keyed from the right, so 99 -> 100 keeps the last two columns
        return /[0-9]/.test(c)
          ? <span key={key} className="odo-d" style={{ '--d': c }} aria-hidden="true" />
          : <span key={`c${key}`} className="odo-c" data-c={c} aria-hidden="true" />
      })}
    </span>
  )
}

// ---- Text morph ----
// The new text blurs in while the old one blurs out; the width follows.
export function MorphText({ text }) {
  const [cur, setCur] = useState({ text, n: 0 })
  const [prev, setPrev] = useState(null)
  const [width, setWidth] = useState(null)
  const curRef = useRef(null)
  const boxRef = useRef(null)

  if (text !== cur.text) {
    if (animates()) setPrev({ text: cur.text, n: cur.n })
    setCur({ text, n: cur.n + 1 })
  }

  useEffect(() => {
    if (!prev) return
    const id = setTimeout(() => setPrev(null), 220)
    return () => clearTimeout(id)
  }, [prev])

  useLayoutEffect(() => {
    if (!animates() || !curRef.current || !boxRef.current) return
    const from = boxRef.current.getBoundingClientRect().width
    const to = curRef.current.getBoundingClientRect().width
    if (cur.n === 0 || !from || !to || from === to) { setWidth(null); return }
    setWidth(from)
    const id = requestAnimationFrame(() => setWidth(to))
    const done = setTimeout(() => setWidth(null), 300)
    return () => { cancelAnimationFrame(id); clearTimeout(done) }
  }, [cur.n])

  return (
    <span ref={boxRef} className="morph" style={width != null ? { width } : undefined}>
      {prev && <span key={`p${prev.n}`} className="morph-out" aria-hidden="true">{prev.text}</span>}
      <span key={`c${cur.n}`} ref={curRef} className={cur.n > 0 ? 'morph-in' : undefined}>{cur.text}</span>
    </span>
  )
}

// ---- Squash and stretch switch ----
// A checkbox that looks like an on/off switch. Same props as <input>.
// `color` sets the "on" colour (default green).
export function Switch({ className = '', color, style, onChange, ...props }) {
  const ref = useRef(null)
  function handle(e) {
    const el = ref.current
    if (el && animates()) {
      el.classList.remove('squash')
      void el.offsetWidth // restart the animation
      el.classList.add('squash')
    }
    onChange?.(e)
  }
  return (
    <input ref={ref} type="checkbox" className={`switch ${className}`} onChange={handle}
      onAnimationEnd={e => e.currentTarget.classList.remove('squash')}
      style={color ? { ...style, '--switch-on': color } : style} {...props} />
  )
}

// ---- Icon swap ----
// Pass the lucide icon component; when it changes, the icons blur into each other.
export function SwapIcon({ icon: Icon, ...iconProps }) {
  const [cur, setCur] = useState({ Icon, n: 0 })
  const [prev, setPrev] = useState(null)
  if (Icon !== cur.Icon) {
    if (animates()) setPrev({ Icon: cur.Icon, n: cur.n })
    setCur({ Icon, n: cur.n + 1 })
  }
  useEffect(() => {
    if (!prev) return
    const id = setTimeout(() => setPrev(null), 220)
    return () => clearTimeout(id)
  }, [prev])
  const Prev = prev?.Icon
  const Cur = cur.Icon
  return (
    <span className="swap-icon" aria-hidden="true">
      {Prev && <span key={`p${prev.n}`} className="swap-out" style={{ display: 'inline-flex' }}><Prev {...iconProps} /></span>}
      <span key={`c${cur.n}`} className={cur.n > 0 ? 'swap-in' : undefined} style={{ display: 'inline-flex' }}><Cur {...iconProps} /></span>
    </span>
  )
}

// ---- Icon to search bar ----
// Starts as a magnifier button; opens into the full search bar on tap or
// focus. Stays open while there is search text.
export function ExpandingSearch({ value, onChange, placeholder, ariaLabel, inputClassName = '', className = '', openLabel = 'Zoeken' }) {
  const [open, setOpen] = useState(!!value)
  const inputRef = useRef(null)
  const isOpen = open || !!value
  return (
    <div className={`xsearch ${className}`} data-open={isOpen ? 'true' : 'false'}>
      <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400 pointer-events-none z-10" />
      <input ref={inputRef} value={value} onChange={onChange} placeholder={placeholder} aria-label={ariaLabel}
        onFocus={() => setOpen(true)} onBlur={() => { if (!value) setOpen(false) }}
        className={`w-full pl-9 pr-3 py-2.5 bg-white border border-gray-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-green-500 ${inputClassName}`} />
      {!isOpen && (
        <button type="button" aria-label={openLabel}
          onClick={() => { setOpen(true); inputRef.current?.focus() }}
          className="absolute inset-0 rounded-xl bg-white border border-gray-200 shadow-sm" />
      )}
    </div>
  )
}

// ---- Edge glow ----
// Rendered once in App; glows while any component calls useEdgeGlow(true).
export function EdgeGlow() {
  const busy = useIsBusy()
  return busy ? <div className="edge-glow" data-testid="edge-glow" aria-hidden="true" /> : null
}

// Spinner that also lights up the edge glow while it is on screen.
export function Spinner({ size = 14, className = '' }) {
  useEdgeGlow(true)
  return <Loader2 size={size} className={`animate-spin ${className}`} />
}
