import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import {
  fmtClock, fmtNum, fmtSet, fmtWeight, loadRest, parseNum, restDoneSignal, roundHalf, saveRest, unlockAudio,
} from '../lib/fitness'
import { fmtDate } from '../lib/format'
import { InlineConfirm } from '../components/InlineConfirm'
import {
  ArrowLeft, Check, Minus, Plus, Repeat, Info, PlayCircle, Timer, ThumbsUp, ThumbsDown, Trash2, Bike, Trophy,
} from 'lucide-react'

// Live workout log. Every change is saved on the server right away, so the
// workout stays open when the app is closed or the phone locks. The same page
// shows a finished workout (sets, thumbs, delete) for the history.
export function WorkoutLog() {
  const { id } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const [session, setSession] = useState(null)
  const [error, setError] = useState(null)
  const [saveError, setSaveError] = useState(null)
  const [rest, setRest] = useState(() => loadRest(id))
  const [now, setNow] = useState(Date.now())
  const [finishAsk, setFinishAsk] = useState(null)
  const [finishResult, setFinishResult] = useState(location.state?.finishResult || null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [busy, setBusy] = useState(false)
  const wakeLock = useRef(null)

  const load = useCallback(async () => {
    try {
      setSession(await api.getWorkout(id))
      setError(null)
      setSaveError(null)
    } catch (e) {
      setError(e.message)
    }
  }, [id])

  useEffect(() => { load() }, [load])

  const open = session?.status === 'bezig'

  // Keep the screen on during a workout (also keeps the rest timer running).
  useEffect(() => {
    if (!open) return
    let cancelled = false
    async function acquire() {
      try {
        if (navigator.wakeLock && document.visibilityState === 'visible') {
          wakeLock.current = await navigator.wakeLock.request('screen')
          if (cancelled) wakeLock.current?.release?.()
        }
      } catch { /* not supported or refused: the screen may dim */ }
    }
    acquire()
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        acquire()
        setRest(loadRest(id))
      }
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      cancelled = true
      document.removeEventListener('visibilitychange', onVisible)
      wakeLock.current?.release?.()
    }
  }, [open, id])

  // Rest timer tick.
  useEffect(() => {
    if (!rest) return
    const t = setInterval(() => {
      const n = Date.now()
      setNow(n)
      if (n >= rest.endsAt) {
        if (document.visibilityState === 'visible') restDoneSignal()
        setRest(null)
        saveRest(id, null)
      }
    }, 250)
    return () => clearInterval(t)
  }, [rest, id])

  function startRest(seconds, label) {
    if (!seconds) return
    const t = { endsAt: Date.now() + seconds * 1000, total: seconds, label }
    setNow(Date.now())
    setRest(t)
    saveRest(id, t)
  }

  function stopRest() {
    setRest(null)
    saveRest(id, null)
  }

  async function save(fn) {
    try {
      const r = await fn()
      setSaveError(null)
      return r
    } catch (e) {
      setSaveError(e.message || 'Niet opgeslagen')
      return null
    }
  }

  function patchSet(partId, setId, values) {
    setSession(s => ({
      ...s,
      onderdelen: s.onderdelen.map(p => p.id !== partId ? p : {
        ...p, sets: p.sets.map(st => st.id === setId ? { ...st, ...values } : st),
      }),
    }))
  }

  function countDone(s) {
    return s.onderdelen.reduce((n, p) => n + (p.sets || []).filter(st => st.afgevinkt).length, 0)
  }

  async function changeSet(part, set, field, value) {
    // A new weight also goes to the later sets that still had the old weight.
    const followers = field === 'gewicht'
      ? part.sets.filter(st => st.set > set.set && !st.afgevinkt && st.gewicht === set.gewicht)
      : []
    patchSet(part.id, set.id, { [field]: value })
    followers.forEach(st => patchSet(part.id, st.id, { gewicht: value }))
    await save(() => api.updateWorkoutSet(set.id, { [field]: value }))
    for (const st of followers) await save(() => api.updateWorkoutSet(st.id, { gewicht: value }))
  }

  async function toggleSet(part, set) {
    unlockAudio()
    const done = !set.afgevinkt
    patchSet(part.id, set.id, { afgevinkt: done })
    const r = await save(() => api.updateWorkoutSet(set.id, { afgevinkt: done, gewicht: set.gewicht, herhalingen: set.herhalingen }))
    if (r) setSession(s => ({ ...s, sets_afgevinkt: r.sets_afgevinkt }))
    else setSession(s => ({ ...s, sets_afgevinkt: countDone(s) }))
    if (done) startRest(part.rust, part.naam)
  }

  async function switchTo(part, alternativeId) {
    const r = await save(() => api.switchExercise(part.id, alternativeId))
    if (r) setSession(r)
  }

  async function changePart(part, values) {
    setSession(s => ({ ...s, onderdelen: s.onderdelen.map(p => p.id === part.id ? { ...p, ...values } : p) }))
    await save(() => api.updateWorkoutPart(part.id, values))
  }

  async function finish(force = false) {
    setBusy(true)
    const r = await save(() => api.finishWorkout(id, force))
    setBusy(false)
    if (!r) return
    if (r.bevestigen) {
      setFinishAsk(r)
      return
    }
    stopRest()
    setFinishAsk(null)
    setFinishResult(r.punten)
    setSession(r.sessie)
    window.scrollTo?.(0, 0)
  }

  async function remove() {
    try {
      await api.deleteWorkout(id)
    } catch (e) {
      setSaveError(e.message)
      return
    }
    stopRest()
    navigate(open ? '/fitness' : `/fitness/geschiedenis?persoon=${session.persoon}`, { replace: true })
  }

  if (error) return <div className="p-4 text-red-600">{error}</div>
  if (!session) return <div className="text-center py-8 text-gray-400">Laden...</div>

  const remaining = rest ? (rest.endsAt - now) / 1000 : 0
  const title = `Workout ${session.workout.code}${session.workout.naam ? ` · ${session.workout.naam}` : ''}`

  return (
    <div className="w-full pb-32 max-w-lg mx-auto">
      <div className="sticky top-0 z-30 bg-gray-50/95 backdrop-blur px-3 pt-3 pb-2 border-b border-gray-100">
        <div className="flex items-center gap-2">
          <Link to={open ? '/fitness' : `/fitness/geschiedenis?persoon=${session.persoon}`} aria-label="Terug" className="p-2 -ml-2 text-gray-500">
            <ArrowLeft size={22} />
          </Link>
          <div className="flex-1 min-w-0">
            <h1 className="font-bold text-gray-900 truncate">{title}</h1>
            <div className="text-xs text-gray-500">
              {session.naam_persoon}{session.schema.naam ? ` · ${session.schema.naam}` : ''}
              {!open && ` · ${fmtDate(session.datum)}`}
            </div>
          </div>
          <div className="text-right" data-testid="set-progress">
            <div className="text-lg font-bold text-gray-900 leading-none">{session.sets_afgevinkt}/{session.sets_totaal}</div>
            <div className="text-[10px] text-gray-500">sets</div>
          </div>
        </div>
        {open && rest && (
          <div className="mt-2 flex items-center gap-3 bg-green-600 text-white rounded-xl px-3 py-2" role="timer" data-testid="rest-timer">
            <Timer size={20} />
            <div className="flex-1 min-w-0">
              <div className="text-2xl font-bold tabular-nums leading-none">{fmtClock(remaining)}</div>
              <div className="text-[11px] opacity-90 truncate">Rust na {rest.label}</div>
            </div>
            <button onClick={stopRest} className="bg-white/20 active:bg-white/30 px-4 py-2.5 rounded-lg text-sm font-semibold">
              Overslaan
            </button>
          </div>
        )}
      </div>

      <div className="px-3 pt-3 space-y-3">
        {saveError && (
          <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-xl p-3 flex items-center gap-2" role="alert">
            <span className="flex-1">Niet opgeslagen: {saveError}. Controleer je verbinding.</span>
            <button onClick={load} className="underline font-medium">Opnieuw laden</button>
          </div>
        )}

        {!open && (
          <FinishedHeader session={session} result={finishResult} />
        )}

        {session.onderdelen.map(part => part.soort === 'cardio'
          ? <CardioCard key={part.id} part={part} open={open} onChange={v => changePart(part, v)} />
          : <StrengthCard key={part.id} part={part} open={open} person={session.persoon}
              onChangeSet={(set, field, value) => changeSet(part, set, field, value)}
              onToggleSet={set => toggleSet(part, set)}
              onSwitch={altId => switchTo(part, altId)}
              onThumb={duim => changePart(part, { duim })} />)}

        {open && (
          <div className="pt-2 space-y-2">
            {finishAsk ? (
              <div className="bg-amber-50 border border-amber-200 rounded-xl p-3 text-sm text-amber-900" role="alertdialog" data-testid="finish-ask">
                <p className="font-semibold">Nog niet de helft van de sets gedaan</p>
                <p className="mt-1">
                  Je hebt {finishAsk.sets_afgevinkt} van de {finishAsk.sets_totaal} sets afgevinkt; voor "gedaan" zijn er {finishAsk.nodig} nodig.
                  Toch opslaan als "niet afgemaakt"? Die telt niet voor punten en niet als volgende in de rij.
                </p>
                <div className="flex gap-2 mt-3 flex-wrap">
                  <button onClick={() => finish(true)} disabled={busy} className="bg-amber-600 text-white px-4 py-3 rounded-xl font-semibold">
                    Opslaan als niet afgemaakt
                  </button>
                  <button onClick={() => setFinishAsk(null)} className="px-4 py-3 rounded-xl border border-amber-300 font-medium">
                    Terug naar workout
                  </button>
                </div>
              </div>
            ) : (
              <button onClick={() => finish(false)} disabled={busy}
                className="w-full bg-green-600 active:bg-green-700 text-white py-4 rounded-xl text-lg font-semibold disabled:opacity-50">
                Workout afronden
              </button>
            )}
          </div>
        )}

        <div className="pt-4">
          {confirmDelete ? (
            <InlineConfirm
              text={open ? 'Deze workout weggooien? Alles wat je gelogd hebt verdwijnt.' : 'Deze workout verwijderen? Punten die hij gaf verdwijnen ook.'}
              confirmLabel={open ? 'Ja, weggooien' : 'Ja, verwijder'}
              onConfirm={remove}
              onCancel={() => setConfirmDelete(false)}
            />
          ) : (
            <button onClick={() => setConfirmDelete(true)} className="flex items-center gap-1.5 text-sm text-gray-400 hover:text-red-600 mx-auto">
              <Trash2 size={14} /> {open ? 'Workout weggooien' : 'Workout verwijderen'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function FinishedHeader({ session, result }) {
  const done = session.status === 'gedaan'
  return (
    <div className={`rounded-xl border p-3 ${done ? 'bg-green-50 border-green-200 text-green-900' : 'bg-gray-100 border-gray-200 text-gray-700'}`} data-testid="finished-header">
      <div className="font-semibold flex items-center gap-2">
        {done ? <Trophy size={18} /> : null}
        {done ? 'Workout gedaan' : 'Opgeslagen als niet afgemaakt'}
        {session.duur_min != null && <span className="font-normal text-sm opacity-80">· {session.duur_min} min</span>}
      </div>
      {result?.uitleg && <div className="text-sm mt-0.5">{result.uitleg}</div>}
      {!result && session.punten_invoer_id && <div className="text-sm mt-0.5">Telt mee voor de punten (Sportschool)</div>}
      {result && (
        <>
          <div className="text-sm mt-2">Hoe was elke oefening? Geef gerust een duim, of sla het over.</div>
          <Link to="/fitness" className="mt-3 block text-center bg-green-600 text-white py-3 rounded-xl font-semibold">Klaar</Link>
        </>
      )}
    </div>
  )
}

function Stepper({ display, onMinus, onPlus, onType, label, unit, inputMode = 'decimal', width = 'w-14', disabled }) {
  const [text, setText] = useState(null) // non-null while typing
  return (
    <div className="flex items-stretch rounded-xl border border-gray-200 bg-white overflow-hidden">
      <button type="button" onClick={onMinus} disabled={disabled} aria-label={`${label} omlaag`}
        className="w-10 h-12 flex items-center justify-center text-gray-600 active:bg-gray-100 disabled:opacity-40">
        <Minus size={18} />
      </button>
      <label className={`${width} flex flex-col items-center justify-center border-x border-gray-100`}>
        <input
          aria-label={label}
          inputMode={inputMode}
          disabled={disabled}
          value={text ?? display}
          onFocus={e => { setText(display); e.target.select() }}
          onChange={e => setText(e.target.value)}
          onBlur={() => { if (text !== null && text !== display) onType(text); setText(null) }}
          onKeyDown={e => { if (e.key === 'Enter') e.target.blur() }}
          className="w-full text-center font-bold text-gray-900 bg-transparent focus:outline-none text-base leading-tight"
        />
        {unit && <span className="text-[10px] text-gray-400 leading-none">{unit}</span>}
      </label>
      <button type="button" onClick={onPlus} disabled={disabled} aria-label={`${label} omhoog`}
        className="w-10 h-12 flex items-center justify-center text-gray-600 active:bg-gray-100 disabled:opacity-40">
        <Plus size={18} />
      </button>
    </div>
  )
}

function Thumbs({ value, onChange, name }) {
  return (
    <div className="flex gap-2" aria-label={`Duim voor ${name}`}>
      <button onClick={() => onChange(value === 'omhoog' ? null : 'omhoog')} aria-pressed={value === 'omhoog'} aria-label="Duim omhoog"
        className={`p-2.5 rounded-xl border ${value === 'omhoog' ? 'bg-green-600 border-green-600 text-white' : 'border-gray-200 text-gray-500'}`}>
        <ThumbsUp size={18} />
      </button>
      <button onClick={() => onChange(value === 'omlaag' ? null : 'omlaag')} aria-pressed={value === 'omlaag'} aria-label="Duim omlaag"
        className={`p-2.5 rounded-xl border ${value === 'omlaag' ? 'bg-red-500 border-red-500 text-white' : 'border-gray-200 text-gray-500'}`}>
        <ThumbsDown size={18} />
      </button>
    </div>
  )
}

function StrengthCard({ part, open, person, onChangeSet, onToggleSet, onSwitch, onThumb }) {
  const [showInfo, setShowInfo] = useState(false)
  const [showSwitch, setShowSwitch] = useState(false)
  const done = part.sets.filter(s => s.afgevinkt).length
  const allDone = done === part.sets.length
  return (
    <section className={`bg-white border rounded-xl shadow-sm p-3 ${allDone && open ? 'border-green-200' : 'border-gray-100'}`} data-testid={`part-${part.gepland}`}>
      <div className="flex items-start gap-2">
        <div className="flex-1 min-w-0">
          <h2 className="font-semibold text-gray-900 leading-tight">{part.naam}</h2>
          <div className="text-xs text-gray-500 mt-0.5">
            {part.gewisseld && <span className="text-amber-700">i.p.v. {part.gepland} · </span>}
            {part.sets.length} × {part.herhalingen} · rust {part.rust} s
          </div>
        </div>
        {(part.uitleg || part.video) && (
          <button onClick={() => setShowInfo(v => !v)} aria-expanded={showInfo} className="p-2 rounded-lg text-gray-500 active:bg-gray-100" aria-label="Uitleg">
            <Info size={20} />
          </button>
        )}
        {open && part.keuzes.length > 1 && (
          <button onClick={() => setShowSwitch(v => !v)} aria-expanded={showSwitch}
            className="flex items-center gap-1 px-3 py-2 rounded-lg border border-gray-200 text-sm font-medium text-gray-700 active:bg-gray-100">
            <Repeat size={15} /> Wissel
          </button>
        )}
      </div>

      {showInfo && (
        <div className="mt-2 bg-gray-50 rounded-lg p-2.5 text-sm text-gray-700">
          {part.uitleg && <p className="whitespace-pre-line">{part.uitleg}</p>}
          {part.video && (
            <a href={part.video} target="_blank" rel="noopener noreferrer" className="mt-1.5 inline-flex items-center gap-1 text-green-700 font-medium">
              <PlayCircle size={16} /> Bekijk video
            </a>
          )}
        </div>
      )}

      {showSwitch && open && (
        <div className="mt-2 space-y-1.5" role="group" aria-label="Kies oefening">
          {part.keuzes.map(k => {
            const current = (k.alternatief_id ?? null) === (part.alternatief_id ?? null)
            return (
              <button key={k.alternatief_id ?? 'origineel'} onClick={() => { setShowSwitch(false); if (!current) onSwitch(k.alternatief_id) }}
                className={`w-full text-left px-3 py-3 rounded-xl border text-sm flex items-center justify-between ${current ? 'border-green-600 bg-green-50 text-green-900 font-semibold' : 'border-gray-200 text-gray-800'}`}>
                <span>{k.naam}{k.alternatief_id == null && ' (schema)'}</span>
                <span className="text-xs text-gray-500">start {fmtWeight(k.gewicht)}</span>
              </button>
            )
          })}
        </div>
      )}

      <div className="mt-3 space-y-2">
        {part.sets.map(set => (
          open ? (
            <div key={set.id} className={`rounded-xl p-1.5 ${set.afgevinkt ? 'bg-green-50' : ''}`} data-testid="set-row">
              <div className="text-[11px] text-gray-500 px-1 mb-1">Set {set.set}</div>
              <div className="flex items-center gap-2">
                <Stepper
                  label={`Gewicht set ${set.set}`} unit={set.gewicht == null ? 'lichaam' : 'kg'}
                  display={set.gewicht == null ? '–' : fmtNum(set.gewicht)}
                  onMinus={() => onChangeSet(set, 'gewicht', set.gewicht == null || set.gewicht <= 0.5 ? null : roundHalf(set.gewicht - 0.5))}
                  onPlus={() => onChangeSet(set, 'gewicht', roundHalf((set.gewicht ?? 0) + 0.5))}
                  onType={t => { const v = parseNum(t); onChangeSet(set, 'gewicht', v == null || v <= 0 ? null : roundHalf(Math.min(v, 500))) }}
                />
                <Stepper
                  label={`Herhalingen set ${set.set}`} unit="herh." inputMode="numeric" width="w-11"
                  display={set.herhalingen == null ? '–' : String(set.herhalingen)}
                  onMinus={() => onChangeSet(set, 'herhalingen', Math.max(0, (set.herhalingen ?? 1) - 1))}
                  onPlus={() => onChangeSet(set, 'herhalingen', Math.min(100, (set.herhalingen ?? 0) + 1))}
                  onType={t => { const v = parseInt(t, 10); if (Number.isFinite(v)) onChangeSet(set, 'herhalingen', Math.max(0, Math.min(100, v))) }}
                />
                <button onClick={() => onToggleSet(set)} aria-pressed={set.afgevinkt} aria-label={`Set ${set.set} afvinken`}
                  className={`ml-auto w-14 h-12 rounded-xl flex items-center justify-center border-2 transition ${set.afgevinkt ? 'bg-green-600 border-green-600 text-white' : 'border-gray-300 text-gray-300 active:bg-gray-100'}`}>
                  <Check size={26} strokeWidth={3} />
                </button>
              </div>
            </div>
          ) : (
            <div key={set.id} className={`flex items-center gap-2 text-sm ${set.afgevinkt ? 'text-gray-900' : 'text-gray-400 line-through'}`}>
              <span className="w-12 text-xs text-gray-500">Set {set.set}</span>
              <span className="font-medium">{fmtSet(set)}</span>
              {set.afgevinkt && <Check size={14} className="text-green-600" />}
            </div>
          )
        ))}
      </div>

      {!open && (
        <div className="mt-3 flex items-center justify-between gap-2">
          <Link to={`/fitness/oefening?persoon=${person}&naam=${encodeURIComponent(part.naam)}`} className="text-sm text-green-700 underline">
            Eerdere keren
          </Link>
          <Thumbs value={part.duim} onChange={onThumb} name={part.naam} />
        </div>
      )}
    </section>
  )
}

function CardioCard({ part, open, onChange }) {
  const [dist, setDist] = useState(null)
  return (
    <section className={`bg-white border rounded-xl shadow-sm p-3 ${part.afgevinkt && open ? 'border-green-200' : 'border-gray-100'}`} data-testid={`part-${part.gepland}`}>
      <div className="flex items-start gap-2">
        <Bike size={18} className="text-green-600 mt-0.5" />
        <div className="flex-1 min-w-0">
          <h2 className="font-semibold text-gray-900 leading-tight">{part.naam}</h2>
          <div className="text-xs text-gray-500 mt-0.5">
            {part.rol === 'warming-up' ? 'Warming-up' : 'Afsluiter'} · gepland {fmtNum(part.gepland_minuten)} min
          </div>
        </div>
      </div>
      {open ? (
        <div className="mt-3 flex items-center gap-2">
          <Stepper
            label="Minuten" unit="min" inputMode="numeric"
            display={part.minuten == null ? '–' : fmtNum(part.minuten)}
            onMinus={() => onChange({ minuten: Math.max(0, (part.minuten ?? 1) - 1) })}
            onPlus={() => onChange({ minuten: Math.min(300, (part.minuten ?? 0) + 1) })}
            onType={t => { const v = parseNum(t); onChange({ minuten: v == null ? null : Math.max(0, Math.min(300, v)) }) }}
          />
          <label className="flex flex-col items-center rounded-xl border border-gray-200 bg-white h-12 justify-center w-20">
            <input
              aria-label="Afstand in km"
              inputMode="decimal"
              placeholder="–"
              value={dist ?? (part.afstand == null ? '' : fmtNum(part.afstand))}
              onChange={e => setDist(e.target.value)}
              onBlur={() => { if (dist !== null) { const v = parseNum(dist); onChange({ afstand: v == null ? null : Math.max(0, Math.min(200, v)) }) } setDist(null) }}
              className="w-full text-center font-bold text-gray-900 bg-transparent focus:outline-none"
            />
            <span className="text-[10px] text-gray-400 leading-none">km (optie)</span>
          </label>
          <button onClick={() => onChange({ afgevinkt: !part.afgevinkt })} aria-pressed={part.afgevinkt} aria-label={`${part.naam} afvinken`}
            className={`ml-auto w-14 h-12 rounded-xl flex items-center justify-center border-2 transition ${part.afgevinkt ? 'bg-green-600 border-green-600 text-white' : 'border-gray-300 text-gray-300 active:bg-gray-100'}`}>
            <Check size={26} strokeWidth={3} />
          </button>
        </div>
      ) : (
        <div className="mt-2 flex items-center justify-between gap-2">
          <span className={`text-sm ${part.afgevinkt ? 'text-gray-900' : 'text-gray-400 line-through'}`}>
            {fmtNum(part.minuten)} min{part.afstand != null && ` · ${fmtNum(part.afstand)} km`}
          </span>
          <Thumbs value={part.duim} onChange={duim => onChange({ duim })} name={part.naam} />
        </div>
      )}
    </section>
  )
}

