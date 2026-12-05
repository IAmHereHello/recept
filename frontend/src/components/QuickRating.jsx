import { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import { api } from '../lib/api'
import { StarRating } from './StarRating'

const SLOT_LABELS = { ontbijt: 'Ontbijt', lunch: 'Lunch', diner: 'Diner', snack: 'Snack' }

// After the ask time of ontbijt, lunch and snack: one small card per dish of
// today for this person. One tap on a star saves; the cross hides it for today.
export function QuickRatingCard({ user }) {
  const [items, setItems] = useState([])
  const [done, setDone] = useState({}) // key -> stars just given
  const [error, setError] = useState(null)

  useEffect(() => {
    api.getQuickRatings(user).then(r => setItems(r.items || [])).catch(() => setItems([]))
  }, [user])

  const key = (i) => `${i.vak}-${i.recept_id}`

  async function rate(i, stars) {
    setError(null)
    try {
      await api.quickRate({ persoon: user, recept_id: i.recept_id, datum: i.datum, vak: i.vak, sterren: stars })
      setDone(d => ({ ...d, [key(i)]: stars }))
    } catch (e) {
      setError(e.message)
    }
  }

  async function hide(i) {
    await api.hideQuickRating(user, i.vak, i.datum).catch(() => {})
    setItems(list => list.filter(x => x.vak !== i.vak))
  }

  if (items.length === 0) return null
  return (
    <section className="bg-amber-50/60 border border-amber-100 rounded-xl px-3 py-2 space-y-1.5" data-testid="home-quick-rating">
      {items.map(i => (
        <div key={key(i)} className="flex items-center gap-2" data-testid={`quick-${i.vak}`}>
          <div className="flex-1 min-w-0 text-sm text-gray-800 truncate">
            <span className="text-xs text-gray-500">{SLOT_LABELS[i.vak]}:</span> {i.recept}
          </div>
          {done[key(i)] ? (
            <span className="text-xs text-green-700">Opgeslagen</span>
          ) : (
            <StarRating value={0} size={5} onChange={(n) => rate(i, Math.ceil(n))} />
          )}
          <button onClick={() => hide(i)} aria-label={`Verberg ${SLOT_LABELS[i.vak].toLowerCase()}`} className="p-1 text-gray-400 hover:text-gray-600">
            <X size={14} />
          </button>
        </div>
      ))}
      {error && <p className="text-xs text-red-600">{error}</p>}
    </section>
  )
}
