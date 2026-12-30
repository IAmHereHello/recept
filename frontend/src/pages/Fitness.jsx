import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { fmtKg, fmtDate, lostText } from '../lib/format'
import { Dumbbell, Scale, Trophy, ChevronRight, Play, History, Heart, Bike } from 'lucide-react'

const PEOPLE = ['michael', 'rachel']
const COLORS = { michael: '#16a34a', rachel: '#9333ea' }

export function Fitness() {
  const [data, setData] = useState(null)
  const [routines, setRoutines] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    Promise.all([api.getHome(), api.getFitnessOverview()])
      .then(([home, fit]) => { setData(home); setRoutines(fit.personen) })
      .catch(e => setError(e.message))
  }, [])

  if (error) return <div className="p-4 text-red-600">{error}</div>
  if (!data || !routines) return <div className="text-center py-8 text-gray-400">Laden...</div>

  const people = Object.fromEntries(data.fitness.personen.map(p => [p.persoon, p]))
  const pts = data.punten
  const next = pts.volgende_mijlpaal

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-4 flex items-center gap-2">
        <Dumbbell size={22} className="text-green-600" /> Fitness
      </h1>

      <div className="space-y-3 stagger">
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

        {routines.map(r => <RoutineCard key={r.persoon} routine={r} />)}

        <div className="grid grid-cols-2 gap-3">
          <Link to="/fitness/geschiedenis" className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm flex items-center gap-2 text-sm font-medium text-gray-800" data-testid="fitness-history-link">
            <History size={18} className="text-green-600 shrink-0" /> Geschiedenis
          </Link>
          <Link to="/fitness/oefenvoorkeuren" className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm flex items-center gap-2 text-sm font-medium text-gray-800" data-testid="fitness-prefs-link">
            <Heart size={18} className="text-green-600 shrink-0" /> Oefenvoorkeuren
          </Link>
        </div>
      </div>
    </div>
  )
}

// One card per person: active schema, next workout in short, start/continue.
function RoutineCard({ routine: r }) {
  const dot = <span className="w-2.5 h-2.5 rounded-full inline-block" style={{ background: COLORS[r.persoon] }} />
  if (!r.schema) {
    return (
      <div className="bg-white border border-gray-100 rounded-xl p-4 shadow-sm" data-testid={`routine-${r.persoon}`}>
        <h2 className="font-semibold text-gray-900 flex items-center gap-2">{dot} {r.naam}: nog geen schema</h2>
        <p className="text-xs text-gray-500 mt-1">
          Claude maakt het workoutschema en zet het via Importeren in de app. Daarna zie je hier de volgende workout.
        </p>
      </div>
    )
  }
  const next = r.volgende
  return (
    <div className="bg-white border border-gray-100 rounded-xl p-4 shadow-sm" data-testid={`routine-${r.persoon}`}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-semibold text-gray-900 flex items-center gap-2">{dot} {r.naam}</h2>
        <span className="text-xs text-gray-500 truncate">{r.schema.naam}</span>
      </div>
      {r.lopend ? (
        <>
          <div className="text-sm text-gray-700 mt-2">Workout {r.lopend.code} loopt: {r.lopend.sets_afgevinkt} van {r.lopend.sets_totaal} sets</div>
          <Link to={`/fitness/workout/${r.lopend.id}`} className="mt-3 flex items-center justify-center gap-2 bg-green-600 text-white py-3 rounded-xl font-semibold">
            <Play size={18} /> Ga verder met workout {r.lopend.code}
          </Link>
        </>
      ) : next && (
        <>
          <div className="text-sm font-medium text-gray-900 mt-2">Volgende: workout {next.code}{next.naam ? ` · ${next.naam}` : ''}</div>
          <ul className="mt-1 text-xs text-gray-600 space-y-0.5">
            {next.onderdelen.map((o, i) => (
              <li key={i} className="flex items-center gap-1.5">
                {o.soort === 'cardio' ? <Bike size={12} className="text-gray-400" /> : <Dumbbell size={12} className="text-gray-400" />}
                <span className="flex-1 truncate">{o.naam}</span><span className="text-gray-400">{o.kort}</span>
              </li>
            ))}
          </ul>
          <Link to={`/fitness/start?persoon=${r.persoon}`} className="mt-3 flex items-center justify-center gap-2 bg-green-600 text-white py-3 rounded-xl font-semibold">
            <Play size={18} /> Start workout
          </Link>
        </>
      )}
    </div>
  )
}
