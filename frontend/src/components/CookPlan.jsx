import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { InlineConfirm } from './InlineConfirm'
import { ChefHat, CookingPot, Check, Trash2 } from 'lucide-react'

function fmtPortions(n) {
  if (n == null) return ''
  const whole = Math.floor(n)
  const frac = Math.round((n - whole) * 100) / 100
  const sym = { 0.25: '¼', 0.5: '½', 0.75: '¾' }[frac]
  if (frac === 0) return String(whole)
  if (sym) return whole ? `${whole}${sym}` : sym
  return String(n).replace('.', ',')
}

function DoneBox({ done, onToggle, busy }) {
  return (
    <button
      onClick={onToggle}
      disabled={busy}
      role="checkbox"
      aria-checked={done}
      aria-label="Klaar"
      className={`flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition disabled:opacity-50 ${done ? 'bg-gray-200 border-gray-300 text-gray-600' : 'border-green-600 text-green-700 hover:bg-green-50'}`}
    >
      <span className={`w-4 h-4 rounded border flex items-center justify-center ${done ? 'bg-gray-500 border-gray-500' : 'border-green-600'}`}>
        {done && <Check size={12} className="text-white" />}
      </span>
      Klaar
    </button>
  )
}

// One cook / prep moment on Home: recipe, total portions, the division in
// plain language, "Start koken" and a "Klaar" tick. Ticked moments go grey.
export function CookMoment({ item, user, onChanged, showStart = true }) {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function toggle() {
    setBusy(true)
    try {
      await api.setCookPlanDone(item.id, !item.klaar, user)
      await onChanged()
    } finally {
      setBusy(false)
    }
  }

  async function start() {
    setBusy(true)
    setError(null)
    try {
      const session = await api.createSession({ recipe_id: item.recept_id, cooked_by: user, cooking_mode: true })
      navigate(`/recipes/${item.recept_id}/cook?session=${session.id}&porties=${item.porties}`)
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <li className={`py-2.5 ${item.klaar ? 'opacity-50' : ''}`} data-testid={`cook-moment-${item.id}`}>
      <div className="flex items-start gap-2">
        <div className="flex-1 min-w-0">
          {item.recept_id
            ? <Link to={`/recipes/${item.recept_id}`} className={`font-medium text-gray-900 hover:text-green-700 ${item.klaar ? 'line-through' : ''}`}>{item.recept}</Link>
            : <span className="font-medium text-gray-900">{item.recept}</span>}
          <div className="text-xs text-gray-500">{fmtPortions(item.porties)} porties{item.notitie ? ` · ${item.notitie}` : ''}</div>
          <ul className="mt-1 text-xs text-gray-700 space-y-0.5">
            {item.regels.map((r, i) => <li key={i}>{r}</li>)}
          </ul>
        </div>
        <DoneBox done={item.klaar} onToggle={toggle} busy={busy} />
      </div>
      {showStart && item.recept_id && !item.klaar && (
        <button onClick={start} disabled={busy}
          className="mt-2 flex items-center gap-1.5 border border-green-600 text-green-700 px-3 py-1.5 rounded-lg text-xs font-medium hover:bg-green-50 disabled:opacity-50 transition">
          <ChefHat size={13} /> Start koken
        </button>
      )}
      {error && <p className="text-xs text-red-600 mt-1">{error}</p>}
    </li>
  )
}

// Compact list under a day in the planner.
export function PlannerCookList({ items, onChanged }) {
  const [confirmId, setConfirmId] = useState(null)
  if (!items?.length) return null
  return (
    <div className="mt-2 pt-2 border-t border-gray-100" data-testid="planner-cookplan">
      <div className="text-[11px] font-semibold text-gray-500 uppercase tracking-wide flex items-center gap-1 mb-1">
        <CookingPot size={12} /> Kookplan
      </div>
      <ul className="space-y-1.5">
        {items.map(i => (
          <li key={i.id} className={`text-xs ${i.klaar ? 'text-gray-400' : 'text-gray-700'}`}>
            <div className="flex items-center gap-1">
              <span className="font-medium flex-1 min-w-0">
                {i.soort === 'klaarzetten' ? 'Klaarzetten' : 'Koken'}: {i.recept} ({fmtPortions(i.porties)} porties){i.klaar ? ' ✓' : ''}
              </span>
              <button onClick={() => setConfirmId(i.id)} className="p-1 text-gray-300 hover:text-red-500" aria-label="Kookmoment verwijderen">
                <Trash2 size={12} />
              </button>
            </div>
            <div className="text-gray-500">{i.regels.join(' · ')}</div>
            {confirmId === i.id && (
              <div className="mt-1">
                <InlineConfirm text="Dit kookmoment verwijderen? Niet-verstuurde vriezerherinneringen ervan verdwijnen ook."
                  onCancel={() => setConfirmId(null)}
                  onConfirm={async () => { await api.deleteCookPlanItem(i.id); setConfirmId(null); onChanged() }} />
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
