import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { NAMES, devicePerson } from '../lib/fitness'
import { ArrowLeft, Pencil, Trash2, Check, X } from 'lucide-react'

const SECTIONS = [
  { kind: 'fijn', title: 'Fijn', help: 'Oefeningen of materiaal die goed bevallen.' },
  { kind: 'liever_niet', title: 'Liever niet', help: 'Wat Claude liever vermijdt in een schema.' },
]

function today() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function fmtDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short', year: 'numeric' })
}

function PrefForm({ initial, onSave, onCancel, submitLabel }) {
  const [text, setText] = useState(initial.tekst || '')
  const [who, setWho] = useState(initial.wie || devicePerson())
  const [date, setDate] = useState(initial.datum || today())
  return (
    <form onSubmit={e => { e.preventDefault(); if (text.trim()) onSave({ tekst: text.trim(), wie: who, datum: date }) }} className="flex flex-col gap-2">
      <input aria-label="Tekst" value={text} onChange={e => setText(e.target.value)}
        placeholder="Bijv. Rachel: vindt het kabelstation fijn"
        className="border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
      <div className="flex gap-2">
        <select aria-label="Wie" value={who} onChange={e => setWho(e.target.value)} className="border border-gray-200 rounded-lg px-2 py-2 text-sm flex-1">
          <option value="michael">Michael</option>
          <option value="rachel">Rachel</option>
        </select>
        <input aria-label="Datum" type="date" value={date} onChange={e => setDate(e.target.value)} className="border border-gray-200 rounded-lg px-2 py-2 text-sm" />
      </div>
      <div className="flex gap-2">
        <button type="submit" disabled={!text.trim()} className="bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium disabled:opacity-50">{submitLabel}</button>
        {onCancel && <button type="button" onClick={onCancel} className="px-3 py-2 rounded-lg text-sm text-gray-600 border border-gray-200">Annuleren</button>}
      </div>
    </form>
  )
}

export function Oefenvoorkeuren() {
  const [prefs, setPrefs] = useState(null)
  const [editing, setEditing] = useState(null)
  const [confirmDelete, setConfirmDelete] = useState(null)
  const [error, setError] = useState('')

  const load = () => api.getFitPreferences().then(setPrefs).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  async function run(fn) {
    setError('')
    try { await fn(); await load() } catch (e) { setError(e.message) }
  }

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center gap-2 mt-2 mb-1">
        <Link to="/fitness" aria-label="Terug" className="p-2 -ml-2 text-gray-500"><ArrowLeft size={22} /></Link>
        <h1 className="text-2xl font-bold text-gray-900">Oefenvoorkeuren</h1>
      </div>
      <p className="text-sm text-gray-500 mb-4">
        Hier houdt Claude rekening mee bij een nieuw schema. Claude kan dit ook aanvullen via{' '}
        <Link to="/importeren/oefenvoorkeuren" className="underline">Importeren</Link>.
      </p>
      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3">{error}</div>}
      {!prefs ? <div className="text-center py-8 text-gray-400">Laden...</div> : SECTIONS.map(section => (
        <section key={section.kind} className="mb-6" data-testid={`oefenvoorkeuren-${section.kind}`}>
          <h2 className="text-base font-semibold text-gray-900">{section.title}</h2>
          <p className="text-xs text-gray-500 mb-2">{section.help}</p>
          <ul className="space-y-2 mb-3">
            {prefs[section.kind].length === 0 && <li className="text-sm text-gray-400">Nog niets.</li>}
            {prefs[section.kind].map(p => (
              <li key={p.id} className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
                {editing === p.id ? (
                  <PrefForm initial={p} submitLabel="Opslaan" onCancel={() => setEditing(null)}
                    onSave={data => run(async () => { await api.updateFitPreference(p.id, { soort: p.soort, ...data }); setEditing(null) })} />
                ) : (
                  <div className="flex items-start gap-2">
                    <div className="flex-1">
                      <div className="text-sm text-gray-900">{p.tekst}</div>
                      <div className="text-xs text-gray-400">{NAMES[p.wie]} · {fmtDate(p.datum)}</div>
                    </div>
                    {confirmDelete === p.id ? (
                      <div className="flex items-center gap-1 text-xs">
                        <span className="text-gray-500">Verwijderen?</span>
                        <button onClick={() => run(async () => { await api.deleteFitPreference(p.id); setConfirmDelete(null) })} aria-label="Ja, verwijderen" className="p-1.5 text-red-600"><Check size={16} /></button>
                        <button onClick={() => setConfirmDelete(null)} aria-label="Nee" className="p-1.5 text-gray-400"><X size={16} /></button>
                      </div>
                    ) : (
                      <>
                        <button onClick={() => setEditing(p.id)} aria-label="Bewerken" className="p-1.5 text-gray-400"><Pencil size={14} /></button>
                        <button onClick={() => setConfirmDelete(p.id)} aria-label="Verwijderen" className="p-1.5 text-gray-400 hover:text-red-500"><Trash2 size={14} /></button>
                      </>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
          <details className="bg-gray-50 rounded-xl p-3">
            <summary className="text-sm text-green-700 font-medium cursor-pointer">+ Toevoegen aan {section.title.toLowerCase()}</summary>
            <div className="mt-2">
              <PrefForm key={prefs[section.kind].length} initial={{}} submitLabel="Toevoegen"
                onSave={data => run(() => api.createFitPreference({ soort: section.kind, ...data }))} />
            </div>
          </details>
        </section>
      ))}
    </div>
  )
}
