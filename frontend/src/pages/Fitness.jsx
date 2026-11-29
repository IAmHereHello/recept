import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { fmtKg, fmtDate, lostText } from '../lib/format'
import { Dumbbell, Scale, Trophy, ChevronRight } from 'lucide-react'

const PEOPLE = ['michael', 'rachel']
const COLORS = { michael: '#16a34a', rachel: '#9333ea' }

export function Fitness() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    api.getHome().then(setData).catch(e => setError(e.message))
  }, [])

  if (error) return <div className="p-4 text-red-600">{error}</div>
  if (!data) return <div className="text-center py-8 text-gray-400">Laden...</div>

  const people = Object.fromEntries(data.fitness.personen.map(p => [p.persoon, p]))
  const pts = data.punten
  const next = pts.volgende_mijlpaal

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-4 flex items-center gap-2">
        <Dumbbell size={22} className="text-green-600" /> Fitness
      </h1>

      <div className="space-y-3">
        <Link to="/gewicht" className="block bg-white border border-gray-100 rounded-xl p-4 shadow-sm hover:shadow-md transition" data-testid="fitness-weight">
          <div className="flex items-center justify-between mb-2">
            <h2 className="font-semibold text-gray-900 flex items-center gap-2"><Scale size={18} className="text-green-600" /> Gewicht</h2>
            <ChevronRight size={18} className="text-gray-300" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            {PEOPLE.map(k => {
              const p = people[k]
              return (
                <div key={k}>
                  <div className="text-xs text-gray-500 flex items-center gap-1">
                    <span className="w-2 h-2 rounded-full" style={{ background: COLORS[k] }} /> {p.naam}
                  </div>
                  <div className="text-xl font-bold text-gray-900">{p.huidig_kg != null ? `${fmtKg(p.huidig_kg)} kg` : '–'}</div>
                  <div className="text-[11px] text-gray-500">{lostText(p)}</div>
                  {p.laatste_weging && <div className="text-[11px] text-gray-400">laatst {fmtDate(p.laatste_weging)}</div>}
                </div>
              )
            })}
          </div>
        </Link>

        <Link to="/punten" className="block bg-white border border-gray-100 rounded-xl p-4 shadow-sm hover:shadow-md transition" data-testid="fitness-points">
          <div className="flex items-center justify-between mb-1">
            <h2 className="font-semibold text-gray-900 flex items-center gap-2"><Trophy size={18} className="text-green-600" /> Punten</h2>
            <ChevronRight size={18} className="text-gray-300" />
          </div>
          <div className="text-3xl font-bold text-gray-900">{pts.teamtotaal}</div>
          <div className="text-xs text-gray-500">
            {next
              ? <>Volgende mijlpaal: {next.punten} ({next.beloning || 'beloning nog invullen'}), nog {next.nog_nodig}</>
              : 'Alle mijlpalen gehaald'}
          </div>
        </Link>

        {/* Later: one routine card per person (PEOPLE.map) instead of this placeholder. */}
        <div className="bg-gray-50 border border-dashed border-gray-200 rounded-xl p-4 text-gray-400" aria-disabled="true" data-testid="fitness-routine">
          <h2 className="font-semibold flex items-center gap-2"><Dumbbell size={18} /> Workout-routine</h2>
          <div className="text-xs mt-0.5">komt eraan</div>
        </div>
      </div>
    </div>
  )
}
