import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { Pencil, Trash2, Check, X } from 'lucide-react'

const SECTIONS = [
  { kind: 'niet_eten', title: 'Niet eten', help: 'Harde regels. Die volgt het weekmenu altijd.' },
  { kind: 'geleerd', title: 'Geleerd', help: 'Zachte voorkeuren, met datum en wie.' },
]
const WHO = [
  { value: '', label: 'Niemand specifiek' },
  { value: 'beiden', label: 'Beiden' },
  { value: 'michael', label: 'Michael' },
  { value: 'rachel', label: 'Rachel' },
]
const WHO_LABEL = { beiden: 'Beiden', michael: 'Michael', rachel: 'Rachel' }

function today() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function fmtDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short', year: 'numeric' })
}

function PrefForm({ initial, onSave, onCancel, submitLabel }) {
  const [text, setText] = useState(initial.text || '')
  const [who, setWho] = useState(initial.who || '')
  const [notedOn, setNotedOn] = useState(initial.noted_on || today())
  return (
    <form
      onSubmit={e => { e.preventDefault(); if (text.trim()) onSave({ text: text.trim(), who: who || null, noted_on: notedOn }) }}
      className="flex flex-col gap-2"
    >
      <input
        aria-label="Tekst"
        value={text}
        onChange={e => setText(e.target.value)}
        placeholder="Bijv. Rachel: vindt koriander te overheersend"
        className="border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
      />
      <div className="flex gap-2">
        <select aria-label="Wie" value={who} onChange={e => setWho(e.target.value)}
          className="border border-gray-200 rounded-lg px-2 py-2 text-sm flex-1">
          {WHO.map(w => <option key={w.value} value={w.value}>{w.label}</option>)}
        </select>
        <input aria-label="Datum" type="date" value={notedOn} onChange={e => setNotedOn(e.target.value)}
          className="border border-gray-200 rounded-lg px-2 py-2 text-sm" />
      </div>
      <div className="flex gap-2">
        <button type="submit" disabled={!text.trim()}
          className="bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-50">
          {submitLabel}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel} className="px-3 py-2 rounded-lg text-sm text-gray-600 border border-gray-200">
            Annuleren
          </button>
        )}
      </div>
    </form>
  )
}

export function Voorkeuren() {
  const [prefs, setPrefs] = useState(null)
  const [editing, setEditing] = useState(null) // pref id
  const [confirmDelete, setConfirmDelete] = useState(null) // pref id
  const [error, setError] = useState('')

  const load = () => api.getPreferences().then(setPrefs).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  async function add(kind, data) {
    setError('')
    try { await api.createPreference({ kind, ...data }); await load() } catch (e) { setError(e.message) }
  }

  async function save(pref, data) {
    setError('')
    try { await api.updatePreference(pref.id, { kind: pref.kind, ...data }); setEditing(null); await load() } catch (e) { setError(e.message) }
  }

  async function remove(pref) {
    setError('')
    try { await api.deletePreference(pref.id); setConfirmDelete(null); await load() } catch (e) { setError(e.message) }
  }

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-1">Voorkeuren</h1>
      <p className="text-sm text-gray-500 mb-4">
        Smaakgeheugen voor het weekmenu. Claude kan dit ook aanvullen via{' '}
        <Link to="/importeren/voorkeuren" className="underline">Importeren</Link>.
      </p>
      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3">{error}</div>}
      {!prefs ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : SECTIONS.map(section => (
        <section key={section.kind} className="mb-6" data-testid={`voorkeuren-${section.kind}`}>
          <h2 className="text-base font-semibold text-gray-900">{section.title}</h2>
          <p className="text-xs text-gray-500 mb-2">{section.help}</p>
          <ul className="space-y-2 mb-3">
            {prefs[section.kind].length === 0 && <li className="text-sm text-gray-400">Nog niets.</li>}
            {prefs[section.kind].map(p => (
              <li key={p.id} className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
                {editing === p.id ? (
                  <PrefForm initial={p} onSave={data => save(p, data)} onCancel={() => setEditing(null)} submitLabel="Opslaan" />
                ) : (
                  <div className="flex items-start gap-2">
                    <div className="flex-1">
                      <div className="text-sm text-gray-900">{p.text}</div>
                      <div className="text-xs text-gray-400">
                        {[p.who && WHO_LABEL[p.who], fmtDate(p.noted_on)].filter(Boolean).join(' · ')}
                      </div>
                    </div>
                    {confirmDelete === p.id ? (
                      <div className="flex items-center gap-1 text-xs">
                        <span className="text-gray-500">Verwijderen?</span>
                        <button onClick={() => remove(p)} aria-label="Ja, verwijderen" className="p-1 text-red-600"><Check size={14} /></button>
                        <button onClick={() => setConfirmDelete(null)} aria-label="Nee" className="p-1 text-gray-400"><X size={14} /></button>
                      </div>
                    ) : (
                      <>
                        <button onClick={() => setEditing(p.id)} aria-label="Bewerken" className="p-1 text-gray-400 hover:text-gray-600"><Pencil size={13} /></button>
                        <button onClick={() => setConfirmDelete(p.id)} aria-label="Verwijderen" className="p-1 text-gray-400 hover:text-red-500"><Trash2 size={13} /></button>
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
              <PrefForm key={JSON.stringify(prefs[section.kind].length)} initial={{}} onSave={data => add(section.kind, data)} submitLabel="Toevoegen" />
            </div>
          </details>
        </section>
      ))}
    </div>
  )
}
