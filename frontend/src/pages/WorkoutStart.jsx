import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { PEOPLE, NAMES, COLORS, devicePerson, fmtNum } from '../lib/fitness'
import { ArrowLeft, Play, Bike, Dumbbell } from 'lucide-react'

// Choose who trains (default: the person picked on this device) and which
// workout (default: the next one in the rotation), then start.
export function WorkoutStart() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const initial = PEOPLE.includes(params.get('persoon')) ? params.get('persoon') : devicePerson()
  const [person, setPerson] = useState(initial)
  const [overview, setOverview] = useState(null)
  const [schema, setSchema] = useState(undefined)
  const [workoutId, setWorkoutId] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    setSchema(undefined)
    Promise.all([api.getFitnessOverview(), api.getFitnessSchema(person)]).then(([ov, sc]) => {
      if (cancelled) return
      setOverview(ov)
      setSchema(sc.schema)
      const me = ov.personen.find(p => p.persoon === person)
      setWorkoutId(me?.volgende?.id ?? null)
    }).catch(e => !cancelled && setError(e.message))
    return () => { cancelled = true }
  }, [person])

  async function start() {
    setBusy(true)
    setError(null)
    try {
      const s = await api.startWorkout(person, workoutId)
      navigate(`/fitness/workout/${s.id}`, { replace: true })
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  const me = overview?.personen.find(p => p.persoon === person)
  const chosen = schema?.workouts.find(w => w.id === workoutId)

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center gap-2 mt-2 mb-4">
        <Link to="/fitness" aria-label="Terug" className="p-2 -ml-2 text-gray-500"><ArrowLeft size={22} /></Link>
        <h1 className="text-2xl font-bold text-gray-900">Start workout</h1>
      </div>

      <div className="text-sm text-gray-600 mb-2">Wie traint er?</div>
      <div className="grid grid-cols-2 gap-2 mb-5" role="radiogroup" aria-label="Wie traint er">
        {PEOPLE.map(p => (
          <button key={p} role="radio" aria-checked={person === p} onClick={() => setPerson(p)}
            className={`py-3 rounded-xl border-2 font-semibold flex items-center justify-center gap-2 ${person === p ? 'text-white' : 'border-gray-200 text-gray-700 bg-white'}`}
            style={person === p ? { background: COLORS[p], borderColor: COLORS[p] } : undefined}>
            {NAMES[p]}
          </button>
        ))}
      </div>

      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-xl p-3 mb-3">{error}</div>}
      {schema === undefined && !error && <div className="text-center py-8 text-gray-400">Laden...</div>}

      {schema === null && (
        <div className="bg-white border border-gray-100 rounded-xl p-4 text-sm text-gray-600">
          {NAMES[person]} heeft nog geen schema. Claude maakt het schema en zet het via Importeren in de app.
        </div>
      )}

      {schema && me?.lopend && (
        <div className="bg-white border border-green-200 rounded-xl p-4">
          <div className="font-semibold text-gray-900">Workout {me.lopend.code} loopt nog</div>
          <div className="text-sm text-gray-500 mb-3">{me.lopend.sets_afgevinkt} van {me.lopend.sets_totaal} sets gedaan</div>
          <Link to={`/fitness/workout/${me.lopend.id}`} className="block text-center bg-green-600 text-white py-4 rounded-xl text-lg font-semibold">
            Ga verder met workout {me.lopend.code}
          </Link>
        </div>
      )}

      {schema && !me?.lopend && (
        <>
          <div className="text-sm text-gray-600 mb-2">{schema.naam} · welke workout?</div>
          <div className="flex gap-2 flex-wrap mb-3" role="radiogroup" aria-label="Welke workout">
            {schema.workouts.map(w => (
              <button key={w.id} role="radio" aria-checked={workoutId === w.id} onClick={() => setWorkoutId(w.id)}
                className={`min-w-14 px-4 py-3 rounded-xl border-2 font-bold ${workoutId === w.id ? 'bg-green-600 border-green-600 text-white' : 'border-gray-200 text-gray-700 bg-white'}`}>
                {w.code}
                {me?.volgende?.id === w.id && <span className="block text-[10px] font-medium">volgende</span>}
              </button>
            ))}
          </div>
          {chosen && (
            <div className="bg-white border border-gray-100 rounded-xl p-3 mb-4">
              <div className="font-semibold text-gray-900 mb-1">Workout {chosen.code}{chosen.naam ? ` · ${chosen.naam}` : ''}</div>
              <ul className="text-sm text-gray-700 space-y-1">
                {chosen.onderdelen.map(o => (
                  <li key={o.id} className="flex items-center gap-2">
                    {o.soort === 'cardio' ? <Bike size={14} className="text-gray-400" /> : <Dumbbell size={14} className="text-gray-400" />}
                    <span className="flex-1">{o.naam}</span>
                    <span className="text-xs text-gray-500">
                      {o.soort === 'cardio' ? `${fmtNum(o.minuten)} min` : `${o.sets} × ${o.herhalingen}`}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <button onClick={start} disabled={busy || !workoutId}
            className="w-full flex items-center justify-center gap-2 bg-green-600 active:bg-green-700 text-white py-4 rounded-xl text-lg font-semibold disabled:opacity-50">
            <Play size={20} /> Start workout {chosen?.code}
          </button>
        </>
      )}
    </div>
  )
}
