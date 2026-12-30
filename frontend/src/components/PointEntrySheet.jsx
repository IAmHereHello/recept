import { useState } from 'react'
import { api } from '../lib/api'
import { localTodayISO } from '../pages/Gewicht'
import { X } from 'lucide-react'
import { MorphText } from './motion'
import { saveLabel, useBusyPhase } from '../lib/motion'

const NAMES = { michael: 'Michael', rachel: 'Rachel' }
const inputCls = 'w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500'

export function Sheet({ title, onClose, children }) {
  return (
    <div className="fixed inset-0 bg-black/40 z-[60] flex items-end sm:items-center" role="dialog" aria-label={title}>
      <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl sm:rounded-2xl p-4 max-h-[85vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-gray-900">{title}</h3>
          <button onClick={onClose} aria-label="Sluiten"><X size={20} className="text-gray-500" /></button>
        </div>
        {children}
      </div>
    </div>
  )
}

// Add one points entry (same endpoint and rules as the Punten page).
// activities: the active activities from the points settings.
export function PointEntrySheet({ title = 'Punten invoeren', activities, defaultPerson, onClose, onSaved }) {
  const [entry, setEntry] = useState({
    person: defaultPerson || 'michael', activity_id: activities[0]?.id ?? '', date: localTodayISO(),
    description: '', note: '', error: null, busy: false,
  })
  const savePhase = useBusyPhase(entry.busy, !!entry.error)
  const chosenAct = activities.find(a => a.id === Number(entry.activity_id))

  async function submit() {
    if (!chosenAct) return
    if (chosenAct.omschrijving_verplicht && !entry.description.trim()) {
      setEntry(e => ({ ...e, error: 'Vul een korte omschrijving in' }))
      return
    }
    if (!entry.date || entry.date > localTodayISO()) {
      setEntry(e => ({ ...e, error: 'Kies een datum vandaag of eerder' }))
      return
    }
    setEntry(e => ({ ...e, busy: true }))
    try {
      await api.addPointEntry({
        person: entry.person, activity_id: chosenAct.id, date: entry.date,
        note: entry.note.trim() || null, description: entry.description.trim() || null,
      })
      await onSaved()
    } catch (e) {
      setEntry(x => ({ ...x, error: e.message, busy: false }))
    }
  }

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="space-y-3">
        <div className="flex gap-2">
          {['michael', 'rachel'].map(k => (
            <button key={k} onClick={() => setEntry(e => ({ ...e, person: k }))} aria-pressed={entry.person === k}
              className={`flex-1 py-2 rounded-xl text-sm font-medium border transition ${entry.person === k ? 'bg-green-600 text-white border-green-600' : 'border-gray-200 text-gray-700'}`}>
              {NAMES[k]}
            </button>
          ))}
        </div>
        <div>
          <label htmlFor="pt-activity" className="block text-sm font-medium text-gray-700 mb-1">Activiteit</label>
          <select id="pt-activity" value={entry.activity_id} className={inputCls}
            onChange={e => setEntry(x => ({ ...x, activity_id: e.target.value, error: null }))}>
            {activities.map(a => <option key={a.id} value={a.id}>{a.naam} ({a.punten})</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="pt-date" className="block text-sm font-medium text-gray-700 mb-1">Datum</label>
          <input id="pt-date" type="date" max={localTodayISO()} value={entry.date} className={inputCls}
            onChange={e => setEntry(x => ({ ...x, date: e.target.value, error: null }))} />
        </div>
        {chosenAct?.omschrijving_verplicht && (
          <div>
            <label htmlFor="pt-desc" className="block text-sm font-medium text-gray-700 mb-1">Korte omschrijving (verplicht)</label>
            <input id="pt-desc" type="text" maxLength={200} value={entry.description} className={inputCls} placeholder="bv. trouwringen besteld"
              onChange={e => setEntry(x => ({ ...x, description: e.target.value, error: null }))} />
          </div>
        )}
        <div>
          <label htmlFor="pt-note" className="block text-sm font-medium text-gray-700 mb-1">Notitie (optioneel)</label>
          <input id="pt-note" type="text" maxLength={500} value={entry.note} className={inputCls}
            onChange={e => setEntry(x => ({ ...x, note: e.target.value }))} />
        </div>
        {entry.error && <p className="text-sm text-red-600">{entry.error}</p>}
        <button onClick={submit} disabled={!chosenAct || entry.busy}
          className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition">
          <MorphText text={saveLabel(savePhase)} />
        </button>
      </div>
    </Sheet>
  )
}
