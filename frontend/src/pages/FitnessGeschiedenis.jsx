import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { PEOPLE, NAMES, COLORS, devicePerson, fmtSet, fmtWeight } from '../lib/fitness'
import { fmtDate } from '../lib/format'
import { ArrowLeft, ChevronRight, Trophy } from 'lucide-react'

function PersonTabs({ person, onChange }) {
  return (
    <div className="grid grid-cols-2 gap-2 mb-4" role="tablist">
      {PEOPLE.map(p => (
        <button key={p} role="tab" aria-selected={person === p} onClick={() => onChange(p)}
          className={`py-2 rounded-xl border-2 font-semibold text-sm ${person === p ? 'text-white' : 'border-gray-200 text-gray-700 bg-white'}`}
          style={person === p ? { background: COLORS[p], borderColor: COLORS[p] } : undefined}>
          {NAMES[p]}
        </button>
      ))}
    </div>
  )
}

function usePerson() {
  const [params, setParams] = useSearchParams()
  const person = PEOPLE.includes(params.get('persoon')) ? params.get('persoon') : devicePerson()
  const setPerson = p => setParams(prev => { const n = new URLSearchParams(prev); n.set('persoon', p); return n }, { replace: true })
  return [person, setPerson, params]
}

// List of finished workouts per person, plus all exercises done.
export function FitnessGeschiedenis() {
  const [person, setPerson] = usePerson()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    setData(null)
    api.getWorkoutHistory(person).then(setData).catch(e => setError(e.message))
  }, [person])

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center gap-2 mt-2 mb-4">
        <Link to="/fitness" aria-label="Terug" className="p-2 -ml-2 text-gray-500"><ArrowLeft size={22} /></Link>
        <h1 className="text-2xl font-bold text-gray-900">Geschiedenis</h1>
      </div>
      <PersonTabs person={person} onChange={setPerson} />
      {error && <div className="text-red-600 text-sm">{error}</div>}
      {!data && !error && <div className="text-center py-8 text-gray-400">Laden...</div>}
      {data && (
        <>
          {data.workouts.length === 0 && <p className="text-sm text-gray-500">Nog geen afgeronde workouts.</p>}
          <ul className="space-y-2" data-testid="history-list">
            {data.workouts.map(w => (
              <li key={w.id}>
                <Link to={`/fitness/workout/${w.id}`} className="flex items-center gap-3 bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
                  <div className="w-11 h-11 rounded-lg bg-green-50 text-green-700 font-bold flex items-center justify-center text-lg">{w.code}</div>
                  <div className="flex-1 min-w-0">
                    <div className="font-medium text-gray-900 truncate">{fmtDate(w.datum)} · {w.naam || `Workout ${w.code}`}</div>
                    <div className="text-xs text-gray-500">
                      {w.sets_afgevinkt}/{w.sets_totaal} sets{w.duur_min != null && ` · ${w.duur_min} min`}
                      {w.status === 'niet_afgemaakt' && <span className="ml-1 text-amber-700">· niet afgemaakt</span>}
                    </div>
                  </div>
                  <ChevronRight size={18} className="text-gray-300" />
                </Link>
              </li>
            ))}
          </ul>
          {data.oefeningen.length > 0 && (
            <>
              <h2 className="font-semibold text-gray-900 mt-6 mb-2">Per oefening</h2>
              <ul className="bg-white border border-gray-100 rounded-xl shadow-sm divide-y divide-gray-100">
                {data.oefeningen.map(n => (
                  <li key={n}>
                    <Link to={`/fitness/oefening?persoon=${person}&naam=${encodeURIComponent(n)}`} className="flex items-center px-3 py-3 text-sm text-gray-800">
                      <span className="flex-1">{n}</span>
                      <ChevronRight size={16} className="text-gray-300" />
                    </Link>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  )
}

// One exercise: best set and the last times (weight × reps per set).
export function FitnessOefening() {
  const [person, , params] = usePerson()
  const name = params.get('naam') || ''
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    api.getExerciseDetail(person, name).then(setData).catch(e => setError(e.message))
  }, [person, name])

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center gap-2 mt-2 mb-4">
        <Link to={`/fitness/geschiedenis?persoon=${person}`} aria-label="Terug" className="p-2 -ml-2 text-gray-500"><ArrowLeft size={22} /></Link>
        <div>
          <h1 className="text-xl font-bold text-gray-900 leading-tight">{data?.naam || name}</h1>
          <div className="text-xs text-gray-500">{NAMES[person]}</div>
        </div>
      </div>
      {error && <div className="text-red-600 text-sm">{error}</div>}
      {!data && !error && <div className="text-center py-8 text-gray-400">Laden...</div>}
      {data && (
        <>
          {data.beste_set ? (
            <div className="bg-green-50 border border-green-200 rounded-xl p-3 mb-4 flex items-center gap-3" data-testid="best-set">
              <Trophy size={22} className="text-green-700" />
              <div>
                <div className="text-xs text-green-800">Beste set</div>
                <div className="text-lg font-bold text-green-900">
                  {data.beste_set.gewicht == null ? `${data.beste_set.herhalingen} herhalingen (lichaamsgewicht)` : `${fmtWeight(data.beste_set.gewicht)} × ${data.beste_set.herhalingen}`}
                </div>
                <div className="text-xs text-green-800">{fmtDate(data.beste_set.datum)}</div>
              </div>
            </div>
          ) : <p className="text-sm text-gray-500">Nog geen afgevinkte sets van deze oefening.</p>}
          <ul className="space-y-2">
            {data.keren.map(k => (
              <li key={k.sessie_id}>
                <Link to={`/fitness/workout/${k.sessie_id}`} className="block bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
                  <div className="text-sm font-medium text-gray-900">
                    {fmtDate(k.datum)} · workout {k.workout}
                    {k.als_alternatief_voor && <span className="text-xs text-amber-700"> (i.p.v. {k.als_alternatief_voor})</span>}
                  </div>
                  <div className="text-sm text-gray-600 mt-0.5">{k.sets.map(fmtSet).join(', ')}</div>
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
