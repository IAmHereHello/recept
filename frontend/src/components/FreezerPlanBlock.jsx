import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { InlineConfirm } from './InlineConfirm'
import { Bell, Pencil, Trash2, Plus, ChevronDown, ChevronUp } from 'lucide-react'
import { SwapIcon } from './motion'

const STATUS_LABEL = { gepland: 'Gepland', verstuurd: 'Verstuurd', gedaan: 'Gedaan', overgeslagen: 'Overgeslagen' }
const STATUS_CLASS = {
  gepland: 'bg-gray-100 text-gray-600',
  verstuurd: 'bg-sky-100 text-sky-700',
  gedaan: 'bg-green-100 text-green-700',
  overgeslagen: 'bg-amber-100 text-amber-700',
}
const SLOTS = ['ontbijt', 'lunch', 'diner', 'snack']

function fmtDay(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', { weekday: 'short', day: 'numeric', month: 'short' })
}

function emptyForm(settings) {
  return { soort: 'uithalen', recept: '', porties: '', datum: '', tijd: settings?.uithalen || '20:00', tekst: '', voorDatum: '', voorVak: '' }
}

function formFrom(r) {
  return {
    soort: r.soort, recept: r.recept_id ? String(r.recept_id) : r.recept, porties: r.porties ?? '',
    datum: r.datum, tijd: r.tijd, tekst: r.tekst, voorDatum: r.voor?.datum || '', voorVak: r.voor?.vak || '',
  }
}

function payloadFrom(f) {
  return {
    soort: f.soort, recept: /^\d+$/.test(f.recept) ? Number(f.recept) : f.recept,
    porties: f.porties === '' ? null : Number(f.porties), datum: f.datum, tijd: f.tijd || null,
    tekst: f.tekst.trim() || null,
    voor: f.voorDatum ? { datum: f.voorDatum, vak: f.voorVak || null } : null,
  }
}

function ReminderForm({ initial, recipes, settings, onSave, onCancel, isNew }) {
  const [f, setF] = useState(initial)
  const [error, setError] = useState(null)
  const set = (k, v) => setF(prev => ({ ...prev, [k]: v }))
  const input = 'w-full border border-gray-200 rounded-lg px-2 py-1.5 text-sm'

  async function save() {
    setError(null)
    try {
      await onSave(payloadFrom(f))
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div className="bg-gray-50 border border-gray-200 rounded-xl p-3 space-y-2 text-sm" data-testid="reminder-form">
      <div className="grid grid-cols-2 gap-2">
        <label>Soort
          <select value={f.soort} className={input} onChange={e => {
            const soort = e.target.value
            setF(prev => ({ ...prev, soort, tijd: isNew && settings ? settings[soort] : prev.tijd }))
          }}>
            <option value="uithalen">Uithalen</option>
            <option value="invriezen">Invriezen</option>
          </select>
        </label>
        <label>Porties
          <input type="number" min="0.25" step="0.25" value={f.porties} onChange={e => set('porties', e.target.value)} className={input} />
        </label>
      </div>
      <label className="block">Recept
        <select value={f.recept} onChange={e => set('recept', e.target.value)} className={input}>
          <option value="">Kies een recept…</option>
          {recipes.map(r => <option key={r.id} value={String(r.id)}>{r.name}</option>)}
        </select>
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label>Datum<input type="date" value={f.datum} onChange={e => set('datum', e.target.value)} className={input} /></label>
        <label>Tijd<input type="time" value={f.tijd} onChange={e => set('tijd', e.target.value)} className={input} /></label>
      </div>
      <label className="block">Tekst (leeg = standaardtekst)
        <input value={f.tekst} onChange={e => set('tekst', e.target.value)} maxLength={200} className={input} />
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label>Voor dag (optioneel)<input type="date" value={f.voorDatum} onChange={e => set('voorDatum', e.target.value)} className={input} /></label>
        <label>Vak
          <select value={f.voorVak} onChange={e => set('voorVak', e.target.value)} className={input}>
            <option value="">—</option>
            {SLOTS.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
      </div>
      {error && <p className="text-xs text-red-600">{error}</p>}
      <div className="flex gap-2">
        <button onClick={save} disabled={!f.recept || !f.datum}
          className="bg-sky-600 text-white px-3 py-1.5 rounded-lg text-sm font-medium disabled:opacity-50">Opslaan</button>
        <button onClick={onCancel} className="border border-gray-300 px-3 py-1.5 rounded-lg text-sm">Annuleer</button>
      </div>
    </div>
  )
}

function ReminderRow({ r, recipes, settings, onChanged, editable = true }) {
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [warnings, setWarnings] = useState([])
  const open = r.status === 'gepland' || r.status === 'verstuurd'

  if (editing) {
    return (
      <ReminderForm initial={formFrom(r)} recipes={recipes} settings={settings} onCancel={() => setEditing(false)}
        onSave={async payload => {
          const res = await api.updateFreezerReminder(r.id, payload)
          setWarnings(res.waarschuwingen || [])
          setEditing(false)
          onChanged()
        }} />
    )
  }
  return (
    <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm" data-testid="reminder-row">
      <div className="flex items-start gap-2">
        <div className="flex-1 min-w-0">
          <div className="text-sm text-gray-900">{r.tekst}</div>
          <div className="text-xs text-gray-500 mt-0.5 flex flex-wrap gap-x-2">
            <span>{fmtDay(r.datum)} {r.tijd}</span>
            <span className="capitalize">{r.soort}</span>
            {r.automatisch && <span>uit planner</span>}
            {r.gemist && <span className="text-red-600">niet verstuurd (te laat)</span>}
            {r.koppeling?.status === 'gekoppeld' && <span className="text-green-700">volgt de planning</span>}
            {r.koppeling?.status === 'vervallen' && <span className="text-amber-700">vervallen: {r.koppeling.notitie}</span>}
          </div>
          {r.koppeling?.notitie?.startsWith('verplaatst') && (
            <div className="text-[11px] text-gray-400 mt-0.5">{r.koppeling.notitie}</div>
          )}
        </div>
        <span className={`text-xs px-2 py-0.5 rounded-full shrink-0 ${STATUS_CLASS[r.status]}`}>{STATUS_LABEL[r.status]}</span>
      </div>
      {editable && (
        <div className="flex items-center gap-2 mt-2 flex-wrap">
          {open && (
            <>
              <button onClick={async () => { await api.setFreezerReminderStatus(r.id, 'gedaan', getUser()); onChanged() }}
                className="text-xs bg-sky-600 text-white px-2.5 py-1 rounded-md font-medium">Gedaan</button>
              <button onClick={async () => { await api.setFreezerReminderStatus(r.id, 'overgeslagen', getUser()); onChanged() }}
                className="text-xs border border-gray-300 px-2.5 py-1 rounded-md">Overslaan</button>
            </>
          )}
          {!open && (
            <button onClick={async () => { await api.setFreezerReminderStatus(r.id, 'gepland'); onChanged() }}
              className="text-xs border border-gray-300 px-2.5 py-1 rounded-md">Terugzetten</button>
          )}
          <button onClick={() => setEditing(true)} className="p-1 text-gray-400 hover:text-gray-600 ml-auto" aria-label="Bewerken">
            <Pencil size={13} />
          </button>
          <button onClick={() => setConfirming(true)} className="p-1 text-gray-400 hover:text-red-500" aria-label="Verwijderen">
            <Trash2 size={13} />
          </button>
        </div>
      )}
      {confirming && (
        <div className="mt-2">
          <InlineConfirm text="Deze herinnering verwijderen?" onCancel={() => setConfirming(false)}
            onConfirm={async () => { await api.deleteFreezerReminder(r.id); setConfirming(false); onChanged() }} />
        </div>
      )}
      {warnings.map((w, i) => <p key={i} className="text-xs text-amber-700 mt-1">{w}</p>)}
    </div>
  )
}

export function FreezerPlanBlock() {
  const [plan, setPlan] = useState(null)
  const [recipes, setRecipes] = useState([])
  const [adding, setAdding] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const [addWarnings, setAddWarnings] = useState([])

  function load() {
    return api.getFreezerPlan().then(setPlan).catch(() => {})
  }

  useEffect(() => {
    load()
    api.getRecipes().then(setRecipes).catch(() => {})
  }, [])

  return (
    <section className="mt-8" data-testid="freezer-plan">
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-lg font-bold text-gray-900 flex items-center gap-2">
          <Bell size={18} className="text-sky-600" /> Vriezerplan
        </h2>
        {!adding && (
          <button onClick={() => { setAdding(true); setAddWarnings([]) }}
            className="flex items-center gap-1 text-sm text-sky-700 font-medium">
            <Plus size={14} /> Herinnering
          </button>
        )}
      </div>
      {adding && plan && (
        <div className="mb-3">
          <ReminderForm isNew initial={emptyForm(plan.instellingen)} recipes={recipes} settings={plan.instellingen}
            onCancel={() => setAdding(false)}
            onSave={async payload => {
              const res = await api.addFreezerReminder(payload)
              setAddWarnings(res.waarschuwingen || [])
              setAdding(false)
              load()
            }} />
        </div>
      )}
      {addWarnings.map((w, i) => <p key={i} className="text-xs text-amber-700 mb-2">{w}</p>)}
      {!plan ? (
        <div className="text-center py-4 text-gray-400 text-sm">Laden...</div>
      ) : plan.komend.length === 0 ? (
        <p className="text-sm text-gray-400 italic">Geen komende herinneringen.</p>
      ) : (
        <div className="space-y-2">
          {plan.komend.map(r => (
            <ReminderRow key={r.id} r={r} recipes={recipes} settings={plan.instellingen} onChanged={load} />
          ))}
        </div>
      )}
      {plan && plan.vervallen?.length > 0 && (
        <div className="mt-3" data-testid="reminders-lapsed">
          <p className="text-xs text-gray-500 mb-1">
            Vervallen ({plan.vervallen.length}): het gerecht staat niet meer in de planning. Komt het terug, dan komt de herinnering ook terug.
          </p>
          <div className="space-y-2">
            {plan.vervallen.map(r => (
              <ReminderRow key={r.id} r={r} recipes={recipes} settings={plan.instellingen} onChanged={load} />
            ))}
          </div>
        </div>
      )}
      {plan && plan.geschiedenis.length > 0 && (
        <div className="mt-4">
          <button onClick={() => setShowHistory(v => !v)} className="flex items-center gap-1 text-sm text-gray-600">
            <SwapIcon icon={showHistory ? ChevronUp : ChevronDown} size={14} /> Laatste 2 weken ({plan.geschiedenis.length})
          </button>
          {showHistory && (
            <div className="space-y-2 mt-2">
              {plan.geschiedenis.map(r => (
                <ReminderRow key={r.id} r={r} recipes={recipes} settings={plan.instellingen} onChanged={load} />
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
