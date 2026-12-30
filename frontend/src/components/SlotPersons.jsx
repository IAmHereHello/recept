import { useEffect, useState } from 'react'
import { X, Snowflake, Utensils } from 'lucide-react'
import { api } from '../lib/api'
import { MorphText } from './motion'
import { saveLabel, useBusyPhase } from '../lib/motion'

export const PERSONS = ['michael', 'rachel']
export const PERSON_NAMES = { michael: 'Michael', rachel: 'Rachel' }

const CHOICES = [
  { soort: 'gedeeld', label: 'Samen' },
  { soort: 'recept', label: 'Eigen recept' },
  { soort: 'vriezer', label: 'Vriezer' },
  { soort: 'elders', label: 'Elders' },
  { soort: 'niets', label: 'Niets' },
]

export function fmtNum(n) {
  if (n == null) return ''
  return String(Math.round(n * 100) / 100).replace('.', ',')
}

export function fmtKcal(n) {
  return Math.round(n).toLocaleString('nl-NL')
}

// True when someone in this slot eats something other than the shared dish.
export function hasDeviation(entry) {
  return Boolean(entry?.personen && PERSONS.some(p => entry.personen[p]))
}

// The slot's dishes stacked, each with who eats it (phone friendly).
export function SlotDishes({ entry, className = 'ml-16 mt-1' }) {
  const dishes = entry?.gerechten || []
  if (!hasDeviation(entry) || dishes.length === 0) {
    const removed = PERSONS.filter(p => entry?.personen?.[p]?.verwijderd)
    return removed.length > 0
      ? <div className={`${className} text-xs text-amber-600`}>{removed.map(p => PERSON_NAMES[p]).join(' en ')}: gerecht is verwijderd</div>
      : null
  }
  return (
    <ul className={`${className} space-y-0.5`} data-testid="slot-dishes">
      {dishes.map((d, i) => (
        <li key={i} className="text-xs text-gray-700 flex items-center gap-1.5 flex-wrap">
          {d.soort === 'vriezer' && <Snowflake size={10} className="text-sky-500" />}
          {d.soort === 'elders' && <Utensils size={10} className="text-amber-500" />}
          <span className="font-medium">{d.soort === 'elders' ? `Elders: ${d.naam}` : d.naam}</span>
          <span className="text-gray-400">
            {(d.personen || []).map(p => d.soort === 'elders'
              ? PERSON_NAMES[p]
              : `${PERSON_NAMES[p]} ${fmtNum(d[p])}`).join(' · ')}
          </span>
          {d.soort === 'elders' && d[`kcal_${d.personen?.[0]}`] != null && (
            <span className="text-amber-600">ca. {fmtKcal(d[`kcal_${d.personen[0]}`])} kcal</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function initialChoice(entry, person) {
  const dev = entry?.personen?.[person]
  if (dev) {
    return {
      soort: dev.soort, recept_id: dev.recept_id ?? '', vriezer_id: dev.vriezer_id ?? '',
      porties: fmtNum(dev.porties || 1), label: dev.label || '', kcal: dev.kcal != null ? String(dev.kcal) : '',
    }
  }
  const shared = person === 'michael' ? entry?.portions_michael : entry?.portions_rachel
  const hasShared = Boolean(entry?.recipe_id || entry?.freezer_item_id)
  return {
    soort: hasShared && shared > 0 ? 'gedeeld' : (hasShared ? 'niets' : 'gedeeld'),
    recept_id: '', vriezer_id: '', porties: fmtNum(hasShared && shared > 0 ? shared : 1), label: '', kcal: '',
  }
}

function num(text) {
  const n = Number(String(text).replace(',', '.'))
  return Number.isFinite(n) ? n : null
}

// Bottom sheet: per person "same as shared / own recipe / freezer / elders / nothing".
export function PersonSheet({ weekStart, day, slot, title, entry, recipes, onClose, onSaved }) {
  const [choices, setChoices] = useState(() => Object.fromEntries(PERSONS.map(p => [p, initialChoice(entry, p)])))
  const [stock, setStock] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const savePhase = useBusyPhase(busy, !!error)
  const needsStock = PERSONS.some(p => choices[p].soort === 'vriezer')

  useEffect(() => {
    if (needsStock && stock === null) {
      api.getFreezerStock().then(s => setStock(s.gerechten || [])).catch(() => setStock([]))
    }
  }, [needsStock, stock])

  const set = (p, patch) => setChoices(c => ({ ...c, [p]: { ...c[p], ...patch } }))
  const mains = recipes.filter(r => !r.is_side_dish).sort((a, b) => a.name.localeCompare(b.name))

  async function save() {
    setBusy(true)
    setError(null)
    try {
      for (const p of PERSONS) {
        const c = choices[p]
        const before = initialChoice(entry, p)
        if (JSON.stringify(c) === JSON.stringify(before)) continue
        const body = { soort: c.soort, porties: num(c.porties) ?? 1 }
        if (c.soort === 'recept') body.recept_id = Number(c.recept_id)
        if (c.soort === 'vriezer') body.vriezer_id = Number(c.vriezer_id)
        if (c.soort === 'elders') {
          if (c.label.trim()) body.label = c.label.trim()
          if (c.kcal !== '') body.kcal = num(c.kcal)
        }
        await api.setSlotPerson(weekStart, day, slot, p, body)
      }
      onSaved()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-end">
      <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[85vh] overflow-y-auto" data-testid="person-sheet">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-gray-900">Per persoon, {title}</h3>
          <button onClick={onClose} aria-label="Sluiten"><X size={20} className="text-gray-500" /></button>
        </div>
        {entry?.naam && <p className="text-xs text-gray-500 mb-3">Samen: {entry.naam}</p>}
        {PERSONS.map(p => {
          const c = choices[p]
          return (
            <div key={p} className="mb-4" data-testid={`person-${p}`}>
              <div className="text-sm font-semibold text-gray-800 mb-1.5">{PERSON_NAMES[p]}</div>
              <div className="flex flex-wrap gap-1.5 mb-2">
                {CHOICES.map(ch => (
                  <button key={ch.soort} type="button" onClick={() => set(p, { soort: ch.soort })}
                    aria-pressed={c.soort === ch.soort}
                    className={`text-xs px-2.5 py-1 rounded-full border ${c.soort === ch.soort
                      ? 'bg-green-600 text-white border-green-600' : 'border-gray-200 text-gray-600'}`}>
                    {ch.label}
                  </button>
                ))}
              </div>
              {c.soort === 'recept' && (
                <select aria-label={`Recept ${PERSON_NAMES[p]}`} value={c.recept_id}
                  onChange={e => set(p, { recept_id: e.target.value })}
                  className="w-full border border-gray-200 rounded-lg px-2 py-2 text-sm mb-2">
                  <option value="">Kies een recept</option>
                  {mains.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
              )}
              {c.soort === 'vriezer' && (
                <select aria-label={`Vriezer ${PERSON_NAMES[p]}`} value={c.vriezer_id}
                  onChange={e => set(p, { vriezer_id: e.target.value })}
                  className="w-full border border-gray-200 rounded-lg px-2 py-2 text-sm mb-2">
                  <option value="">{stock === null ? 'Laden...' : 'Kies uit de vriezer'}</option>
                  {(stock || []).map(i => (
                    <option key={i.id} value={i.id}>{i.naam} (nog {fmtNum(i.vrij)} vrij)</option>
                  ))}
                </select>
              )}
              {c.soort === 'elders' && (
                <div className="flex gap-2 mb-2">
                  <input aria-label={`Waar ${PERSON_NAMES[p]}`} value={c.label} placeholder="Bijv. uit eten"
                    onChange={e => set(p, { label: e.target.value })}
                    className="flex-1 border border-gray-200 rounded-lg px-2 py-2 text-sm" />
                  <input aria-label={`Kcal ${PERSON_NAMES[p]}`} value={c.kcal} placeholder="ca. kcal" inputMode="numeric"
                    onChange={e => set(p, { kcal: e.target.value })}
                    className="w-24 border border-gray-200 rounded-lg px-2 py-2 text-sm" />
                </div>
              )}
              {['gedeeld', 'recept', 'vriezer'].includes(c.soort) && (
                <label className="flex items-center gap-2 text-xs text-gray-500">
                  Porties
                  <input aria-label={`Porties ${PERSON_NAMES[p]}`} value={c.porties} inputMode="decimal"
                    onChange={e => set(p, { porties: e.target.value })}
                    className="w-16 border border-gray-200 rounded px-1 py-1 text-sm text-center" />
                </label>
              )}
            </div>
          )
        })}
        {error && <p className="text-sm text-red-600 mb-2">{error}</p>}
        <button onClick={save} disabled={busy}
          className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium disabled:opacity-50">
          <MorphText text={saveLabel(savePhase)} />
        </button>
      </div>
    </div>
  )
}
