import { useRef, useState } from 'react'
import { normName } from '../lib/stepIngredients'

const MAX_OPTIONS = 8

// The "@query" right before the caret, or null.
function activeQuery(text, caret) {
  const before = text.slice(0, caret)
  const m = before.match(/@([^@[\]\n|]{0,30})$/)
  return m ? { start: caret - m[0].length, query: m[1] } : null
}

// Options for a query: this recipe's ingredients first, then catalog names,
// then (when nothing matches exactly) the typed text as a new ingredient.
export function tagOptions(query, recipeNames, catalogNames) {
  const q = normName(query)
  const seen = new Set()
  const out = []
  const push = (name, source) => {
    const key = normName(name)
    if (!key || seen.has(key)) return
    if (q && !key.includes(q)) return
    seen.add(key)
    out.push({ name, source })
  }
  for (const n of recipeNames || []) push(n, 'recept')
  for (const n of catalogNames || []) push(n, 'catalogus')
  const sorted = [
    ...out.filter(o => o.source === 'recept'),
    ...out.filter(o => o.source === 'catalogus').sort((a, b) => {
      const as = normName(a.name).startsWith(q) ? 0 : 1
      const bs = normName(b.name).startsWith(q) ? 0 : 1
      return as - bs
    }),
  ].slice(0, MAX_OPTIONS)
  if (q.length >= 2 && !seen.has(q)) sorted.push({ name: query.trim(), source: 'nieuw' })
  return sorted
}

// Step textarea: typing @ opens a list of ingredients; picking one inserts
// "@[naam]". Picking one that is not in the recipe yet calls onNewIngredient.
export function IngredientTagTextarea({ value, onChange, recipeNames, catalogNames, onNewIngredient, ...rest }) {
  const ref = useRef(null)
  const [active, setActive] = useState(null) // { start, query }
  const [highlight, setHighlight] = useState(0)

  const options = active ? tagOptions(active.query, recipeNames, catalogNames) : []
  const open = active && options.length > 0

  function refresh(text, caret) {
    const a = activeQuery(text, caret)
    setActive(a)
    setHighlight(0)
  }

  function pick(option) {
    const el = ref.current
    const caret = el ? el.selectionStart : value.length
    const start = active.start
    const insert = `@[${option.name}] `
    const next = value.slice(0, start) + insert + value.slice(caret).replace(/^ /, '')
    onChange(next)
    setActive(null)
    if (option.source !== 'recept') onNewIngredient?.(option.name)
    requestAnimationFrame(() => {
      if (!el) return
      el.focus()
      const pos = start + insert.length
      el.setSelectionRange(pos, pos)
    })
  }

  function onKeyDown(e) {
    if (!open) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setHighlight(h => (h + 1) % options.length)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setHighlight(h => (h - 1 + options.length) % options.length)
    } else if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault()
      pick(options[Math.min(highlight, options.length - 1)])
    } else if (e.key === 'Escape') {
      e.preventDefault()
      setActive(null)
    }
  }

  return (
    <div className="relative">
      <textarea
        ref={ref}
        value={value}
        onChange={e => {
          onChange(e.target.value)
          refresh(e.target.value, e.target.selectionStart)
        }}
        onKeyDown={onKeyDown}
        onClick={e => refresh(e.target.value, e.target.selectionStart)}
        onBlur={() => setTimeout(() => setActive(null), 150)}
        {...rest}
      />
      {open && (
        <ul
          role="listbox"
          data-testid="tag-options"
          className="absolute z-20 left-0 right-0 mt-1 bg-white border border-gray-200 rounded-lg shadow-lg max-h-60 overflow-auto text-sm"
        >
          {options.map((o, i) => (
            <li key={`${o.source}-${o.name}`}>
              <button
                type="button"
                role="option"
                aria-selected={i === highlight}
                onMouseDown={e => { e.preventDefault(); pick(o) }}
                className={`w-full text-left px-3 py-2 flex justify-between gap-2 ${i === highlight ? 'bg-green-50' : 'hover:bg-gray-50'}`}
              >
                <span>{o.source === 'nieuw' ? `Nieuw: ${o.name}` : o.name}</span>
                <span className="text-xs text-gray-400">
                  {o.source === 'recept' ? 'in recept' : o.source === 'catalogus' ? 'toevoegen' : 'nieuw ingrediënt'}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
