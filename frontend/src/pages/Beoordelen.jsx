import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { StarRating } from '../components/StarRating'
import { QuickRatingCard } from '../components/QuickRating'
import { Utensils, Check } from 'lucide-react'
import { MorphText, Spinner } from '../components/motion'
import { saveLabel, useBusyPhase } from '../lib/motion'

const SLOT_LABEL = { ontbijt: 'ontbijt', lunch: 'lunch', diner: 'diner', snack: 'snack' }

// Rating screen opened from the push notification
// (/beoordelen?persoon=michael&datum=2026-11-30&vak=lunch). Shows every open
// question of that moment on one screen: stars per dish (1-5 in steps of
// 0,5) or "Niet gegeten". Without datum/vak it shows all open questions.
export function Beoordelen() {
  const [params] = useSearchParams()
  const persoon = params.get('persoon') || getUser()
  const datum = params.get('datum')
  const vak = params.get('vak')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [choice, setChoice] = useState({}) // id -> stars | 'niet'
  const [result, setResult] = useState({}) // id -> text after saving
  const [saving, setSaving] = useState(false)
  const savePhase = useBusyPhase(saving, !!error)

  useEffect(() => {
    if (!persoon) return
    api.getOpenRatings(persoon, datum, vak).then(setData).catch(e => setError(e.message))
  }, [persoon, datum, vak])

  if (!persoon) {
    return (
      <div className="max-w-lg mx-auto p-4 pb-24">
        <p className="text-sm text-gray-600">Kies eerst wie je bent bij <Link to="/settings" className="text-green-700 underline">Instellingen</Link>.</p>
      </div>
    )
  }

  const items = data?.items || []
  const open = items.filter(i => !result[i.id])
  const ready = open.some(i => choice[i.id] != null)

  async function save() {
    if (saving) return
    setSaving(true)
    setError(null)
    try {
      for (const item of open) {
        const c = choice[item.id]
        if (c == null) continue
        if (c === 'niet') {
          const out = await api.notEaten(item.id)
          setResult(r => ({
            ...r,
            [item.id]: out.status === 'vervallen'
              ? 'Niet gegeten. Geen volgend moment, dus de vraag vervalt.'
              : `Niet gegeten. We vragen het opnieuw na ${out.eetmoment}.`,
          }))
        } else {
          await api.rateRequest(item.id, c)
          setResult(r => ({ ...r, [item.id]: `Opgeslagen: ${String(c).replace('.', ',')} sterren` }))
        }
      }
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const who = persoon.charAt(0).toUpperCase() + persoon.slice(1)
  const momentText = datum && vak ? `${items[0]?.eetmoment || `${datum} ${SLOT_LABEL[vak] || vak}`}` : null

  return (
    <div className="max-w-lg mx-auto p-4 pb-24">
      <div className="flex items-center gap-2 text-green-600 mb-1">
        <Utensils size={18} />
        <span className="text-xs font-semibold uppercase tracking-wide">Beoordelen</span>
      </div>
      <h1 className="text-xl font-bold text-gray-900">Hoe was het eten, {who}?</h1>
      {momentText && <p className="text-sm text-gray-500 mt-0.5">{momentText}</p>}

      {error && <p className="text-sm text-red-600 mt-3" role="alert">{error}</p>}
      {data == null && !error && <p className="text-sm text-gray-400 mt-4">Laden…</p>}

      {data && items.length === 0 && (
        <div className="mt-6 bg-green-50 rounded-xl p-4 text-sm text-green-800">
          Er staat niets meer open{momentText ? ' voor dit moment' : ''}.
          {data.andere_open > 0 && (
            <> Er {data.andere_open === 1 ? 'is nog 1 andere vraag' : `zijn nog ${data.andere_open} andere vragen`}: <Link
              to={`/beoordelen?persoon=${persoon}`} className="underline">bekijk alles</Link>.</>
          )}
          <div className="mt-3"><Link to="/" className="font-medium underline">Naar Home</Link></div>
        </div>
      )}

      <ul className="mt-4 space-y-3">
        {items.map(item => (
          <li key={item.id} className="bg-white rounded-xl border border-gray-100 p-4" data-testid={`vraag-${item.id}`}>
            <div className="font-semibold text-gray-900">{item.recept}</div>
            {!momentText && item.eetmoment && <div className="text-xs text-gray-400">Gegeten: {item.eetmoment}</div>}
            {result[item.id] ? (
              <p className="text-sm text-green-700 mt-2 flex items-center gap-1"><Check size={14} /> {result[item.id]}</p>
            ) : (
              <div className="mt-2 flex items-center justify-between gap-3 flex-wrap">
                <StarRating
                  value={typeof choice[item.id] === 'number' ? choice[item.id] : 0}
                  onChange={v => setChoice(c => ({ ...c, [item.id]: v }))}
                  size={8}
                />
                <button
                  type="button"
                  onClick={() => setChoice(c => ({ ...c, [item.id]: c[item.id] === 'niet' ? undefined : 'niet' }))}
                  className={`px-3 py-2 rounded-lg text-sm font-medium border transition ${choice[item.id] === 'niet'
                    ? 'bg-gray-800 text-white border-gray-800' : 'border-gray-200 text-gray-600 hover:bg-gray-50'}`}
                  aria-pressed={choice[item.id] === 'niet'}
                >
                  Niet gegeten
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>

      {open.length > 0 && (
        <button
          onClick={save}
          disabled={!ready || saving}
          className="w-full mt-4 bg-green-600 text-white py-3 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 flex items-center justify-center gap-2"
        >
          {saving && <Spinner size={14} />}
          <MorphText text={saveLabel(savePhase)} />
        </button>
      )}
      {items.length > 0 && open.length === 0 && (
        <Link to="/" className="block text-center w-full mt-4 border border-gray-200 py-3 rounded-xl text-sm font-medium text-gray-700">
          Klaar, naar Home
        </Link>
      )}
      {!momentText && (
        <div className="mt-6">
          <QuickRatingCard user={persoon} />
        </div>
      )}
    </div>
  )
}
