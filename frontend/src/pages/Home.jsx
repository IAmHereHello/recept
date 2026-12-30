import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { fmtKg, fmtDate, lostText } from '../lib/format'
import { localTodayISO, parseKg } from './Gewicht'
import { PointEntrySheet } from '../components/PointEntrySheet'
import { CookMoment } from '../components/CookPlan'
import { SlotDishes, hasDeviation } from '../components/SlotPersons'
import { QuickRatingCard } from '../components/QuickRating'
import { Trophy, Plus, Scale, ChefHat, Play, Calendar, Dumbbell, ShoppingCart, ChevronRight, Snowflake, CookingPot, Moon } from 'lucide-react'
import { MorphText, Odometer } from '../components/motion'
import { saveLabel, useBusyPhase } from '../lib/motion'

const NAMES = { michael: 'Michael', rachel: 'Rachel' }
const COLORS = { michael: '#16a34a', rachel: '#9333ea' }
const SLOT_LABELS = { ontbijt: 'Ontbijt', lunch: 'Lunch', diner: 'Diner', snack: 'Snack' }
const card = 'bg-white border border-gray-100 rounded-xl p-4 shadow-sm'

function fmtNum(n) {
  return Number(n).toLocaleString('nl-NL', { maximumFractionDigits: 2 })
}

function Dot({ who }) {
  return <span className="w-2.5 h-2.5 rounded-full inline-block shrink-0" style={{ background: COLORS[who] }} />
}

export function Home() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [sportOpen, setSportOpen] = useState(false)
  const user = getUser()

  async function load() {
    try {
      setData(await api.getHome())
      setError(null)
    } catch (e) {
      setError(e.message)
    }
  }

  useEffect(() => { load() }, [])

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="mt-4 mb-4">
        <h1 className="text-2xl font-bold text-gray-900">
          {user ? `Hoi ${NAMES[user] || user}` : 'Hoi!'}
        </h1>
        {!user && (
          <p className="text-sm text-amber-700 mt-1">
            Kies bij <Link to="/settings" className="font-semibold underline">Instellingen</Link> wie je bent op dit apparaat.
          </p>
        )}
      </div>

      {error && <div className="text-red-600 text-sm mb-4">{error}</div>}
      {!data && !error && <div className="text-center py-8 text-gray-400">Laden...</div>}

      {data && (
        <div className="space-y-4 stagger">
          <PointsCard points={data.punten} onAddSport={() => setSportOpen(true)} />
          {data.weeg_herinnering && <WeighReminder reminder={data.weeg_herinnering} onSaved={load} />}
          {data.vriezer && <FreezerCard block={data.vriezer} user={user} onChanged={load} />}
          <TodayCard menu={data.menu} user={user} />
          {user && <QuickRatingCard user={user} />}
          {data.kookplan?.koken?.length > 0 && (
            <CookPlanCard title="Vandaag koken & preppen" icon={<CookingPot size={18} className="text-green-600" />}
              items={data.kookplan.koken} user={user} onChanged={load} testId="home-cookplan" />
          )}
          {data.kookplan?.klaarzetten?.length > 0 && (
            <CookPlanCard title="Klaarzetten voor morgen" icon={<Moon size={18} className="text-indigo-500" />}
              items={data.kookplan.klaarzetten} user={user} onChanged={load} testId="home-prep" showStart={false} />
          )}
          <FitnessCard fitness={data.fitness} />
          <Link to="/boodschappen" className={`${card} flex items-center gap-3 hover:shadow-md transition`} data-testid="home-shopping">
            <ShoppingCart size={20} className="text-green-600" />
            <span className="flex-1 font-semibold text-gray-900">Boodschappen</span>
            <span className={`text-sm font-medium px-2 py-0.5 rounded-full ${data.boodschappen.open ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-500'}`}>
              <Odometer value={data.boodschappen.open} /> open
            </span>
            <ChevronRight size={18} className="text-gray-300" />
          </Link>
        </div>
      )}

      {sportOpen && data && (
        <PointEntrySheet
          title="Sport invoeren"
          activities={data.punten.activiteiten}
          defaultPerson={user}
          onClose={() => setSportOpen(false)}
          onSaved={async () => { setSportOpen(false); await load() }}
        />
      )}
    </div>
  )
}

function PointsCard({ points, onAddSport }) {
  const next = points.volgende_mijlpaal
  const wb = points.weekbonus
  return (
    <section className={card} data-testid="home-points">
      <div className="flex items-start justify-between gap-2">
        <Link to="/punten" className="min-w-0">
          <div className="text-xs text-gray-500 flex items-center gap-1"><Trophy size={12} /> Teamtotaal</div>
          <div className="text-3xl font-bold text-gray-900" data-testid="home-team-total"><Odometer value={points.teamtotaal} /></div>
        </Link>
        <button onClick={onAddSport}
          className="flex items-center gap-1 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 transition shrink-0">
          <Plus size={14} /> Sport
        </button>
      </div>
      {next ? (
        <div className="mt-3">
          <div className="flex justify-between text-xs text-gray-600 mb-1 gap-2">
            <span className="truncate">
              Naar {next.punten}: {next.beloning ? <strong>{next.beloning}</strong> : <em className="text-gray-400">Beloning nog invullen</em>}
            </span>
            <span className="shrink-0">nog {next.nog_nodig}</span>
          </div>
          <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden" role="progressbar" aria-valuenow={next.voortgang_procent} aria-valuemin={0} aria-valuemax={100}>
            <div className="h-full bg-green-500 rounded-full transition-all" style={{ width: `${next.voortgang_procent}%` }} />
          </div>
        </div>
      ) : (
        <div className="mt-3 text-xs text-green-700">Alle mijlpalen gehaald!</div>
      )}
      <div className="mt-3 flex items-center gap-3 text-sm text-gray-700 flex-wrap">
        <span className="text-xs text-gray-500">Sport deze week:</span>
        {['michael', 'rachel'].map(k => (
          <span key={k} className="flex items-center gap-1"><Dot who={k} /> {NAMES[k]} {points.sport_deze_week[k]}×</span>
        ))}
      </div>
      <div className={`mt-1 text-xs ${wb.behaald ? 'text-green-700 font-medium' : 'text-gray-600'}`} data-testid="home-weekbonus">
        {wb.tekst}
      </div>
    </section>
  )
}

function WeighReminder({ reminder, onSaved }) {
  return (
    <section className="bg-amber-50 border border-amber-200 rounded-xl p-4" data-testid="home-weigh">
      <h2 className="font-semibold text-amber-900 flex items-center gap-2 mb-2"><Scale size={18} /> Weegdag!</h2>
      <div className="space-y-2">
        {reminder.personen.map(p => <WeighRow key={p.persoon} person={p} onSaved={onSaved} />)}
      </div>
    </section>
  )
}

function WeighRow({ person, onSaved }) {
  const [kg, setKg] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const savePhase = useBusyPhase(busy, !!error)

  async function save() {
    const value = parseKg(kg)
    if (value == null) {
      setError('Vul een geldig gewicht in, bv. 82,4')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.addWeight(person.persoon, { measured_on: localTodayISO(), weight_kg: value, overwrite: false })
      await onSaved()
    } catch (e) {
      setError(e.status === 409 ? `${person.naam} heeft deze week al gewogen; pas het aan op de gewichtspagina.` : e.message)
      setBusy(false)
    }
  }

  const id = `weigh-${person.persoon}`
  return (
    <div>
      <div className="flex items-center gap-2">
        <label htmlFor={id} className="w-20 text-sm font-medium text-gray-800 flex items-center gap-1.5"><Dot who={person.persoon} /> {person.naam}</label>
        <div className="relative flex-1">
          <input id={id} type="text" inputMode="decimal" placeholder="kg" value={kg}
            onChange={e => { setKg(e.target.value); setError(null) }}
            onKeyDown={e => e.key === 'Enter' && save()}
            className="w-full border border-amber-200 bg-white rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
        </div>
        <button onClick={save} disabled={busy || !kg.trim()}
          className="bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition">
          <MorphText text={saveLabel(savePhase)} />
        </button>
      </div>
      {error && <p className="text-xs text-red-600 mt-1">{error}</p>}
    </div>
  )
}

function TodayCard({ menu, user }) {
  const navigate = useNavigate()
  const [error, setError] = useState(null)
  const [starting, setStarting] = useState(null)

  async function startCooking(recipeId) {
    setStarting(recipeId)
    setError(null)
    try {
      const session = await api.createSession({ recipe_id: recipeId, cooked_by: user, cooking_mode: true })
      navigate(`/recipes/${recipeId}/cook?session=${session.id}`)
    } catch (e) {
      setError(e.message)
      setStarting(null)
    }
  }

  const dateLabel = fmtDate(menu.datum, { weekday: 'long', day: 'numeric', month: 'long' })
  return (
    <section className={card} data-testid="home-today">
      <h2 className="font-semibold text-gray-900 mb-2">Vandaag <span className="font-normal text-gray-500">· {dateLabel}</span></h2>
      {menu.vakken.length === 0 ? (
        <div className="text-center py-4">
          <p className="text-gray-500 text-sm mb-3">Niets gepland</p>
          <Link to="/plan" className="inline-flex items-center gap-1.5 border border-green-600 text-green-700 px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-50 transition">
            <Calendar size={14} /> Naar de planner
          </Link>
        </div>
      ) : (
        <>
          <ul className="divide-y divide-gray-100">
            {menu.vakken.map(v => {
              const dinner = v.vak === 'diner'
              return (
                <li key={v.vak} className="py-2.5" data-testid={`today-${v.vak}`}>
                  <div className="text-[11px] font-semibold text-gray-500 uppercase tracking-wide">{SLOT_LABELS[v.vak]}</div>
                  <div className="flex items-center gap-2">
                    <div className="flex-1 min-w-0">
                      {v.recept_id ? (
                        <Link to={`/recipes/${v.recept_id}`} className={`block font-medium text-gray-900 hover:text-green-700 ${dinner ? 'text-base' : 'text-sm'}`}>
                          {v.recept}
                          {v.uit_vriezer && <Snowflake size={12} className="inline ml-1 text-sky-500" aria-label="uit de vriezer" />}
                        </Link>
                      ) : v.recept ? (
                        <span className={`block font-medium text-gray-900 ${dinner ? 'text-base' : 'text-sm'}`}>
                          {v.recept}
                          {v.uit_vriezer && <Snowflake size={12} className="inline ml-1 text-sky-500" aria-label="uit de vriezer" />}
                        </span>
                      ) : null}
                      {v.bijgerechten.length > 0 && <div className="text-xs text-gray-500 truncate">met {v.bijgerechten.join(', ')}</div>}
                      {hasDeviation(v) ? <SlotDishes entry={v} className="mt-0.5" /> : (
                      <div className="text-xs text-gray-500">
                        Michael {fmtNum(v.porties_michael)}{v.kcal_michael != null && v.porties_michael ? ` (${v.kcal_michael} kcal)` : ''}
                        {' · '}
                        Rachel {fmtNum(v.porties_rachel)}{v.kcal_rachel != null && v.porties_rachel ? ` (${v.kcal_rachel} kcal)` : ''}
                      </div>
                      )}
                    </div>
                    {!dinner && v.recept_id && (
                      <button onClick={() => startCooking(v.recept_id)} disabled={starting != null}
                        className="flex items-center gap-1 border border-green-600 text-green-700 px-2.5 py-1.5 rounded-lg text-xs font-medium hover:bg-green-50 disabled:opacity-50 transition shrink-0">
                        <Play size={12} /> Start koken
                      </button>
                    )}
                  </div>
                  {dinner && v.recept_id && (
                    <button onClick={() => startCooking(v.recept_id)} disabled={starting != null}
                      className="mt-2 w-full flex items-center justify-center gap-2 bg-green-600 text-white py-3 rounded-xl text-base font-semibold hover:bg-green-700 disabled:opacity-50 transition">
                      <ChefHat size={18} /> Start koken
                    </button>
                  )}
                </li>
              )
            })}
          </ul>
          {menu.totaal && (
            <div className="border-t border-gray-100 pt-2 mt-1 text-xs text-gray-600" data-testid="today-total">
              Totaal: Michael <Odometer value={menu.totaal.kcal_michael} /> kcal · Rachel <Odometer value={menu.totaal.kcal_rachel} /> kcal
              {menu.totaal.onvolledig && <span className="text-amber-700"> (onvolledig)</span>}
              {menu.totalen?.tekst && ['michael', 'rachel'].some(p => menu.totalen[p]?.kcal_geschat || menu.totalen[p]?.onbekend?.length) && (
                <div className="text-gray-500 mt-0.5" data-testid="today-total-detail">{menu.totalen.tekst}</div>
              )}
            </div>
          )}
          {error && <p className="text-xs text-red-600 mt-2">{error}</p>}
        </>
      )}
    </section>
  )
}

function FitnessCard({ fitness }) {
  return (
    <section className={card} data-testid="home-fitness">
      <h2 className="font-semibold text-gray-900 mb-2 flex items-center gap-2"><Dumbbell size={18} className="text-green-600" /> Fitness</h2>
      <div className="grid grid-cols-2 gap-3">
        {fitness.personen.map(p => (
          <div key={p.persoon}>
            <div className="text-xs text-gray-500 flex items-center gap-1"><Dot who={p.persoon} /> {p.naam}</div>
            <div className="text-lg font-bold text-gray-900">{p.huidig_kg != null ? `${fmtKg(p.huidig_kg)} kg` : '–'}</div>
            <div className="text-[11px] text-gray-500">{lostText(p)}</div>
            <WorkoutRow person={p} />
          </div>
        ))}
      </div>
      <Link to="/fitness" className="mt-3 flex items-center justify-center gap-1 border border-gray-200 text-gray-700 py-2 rounded-lg text-sm font-medium hover:bg-gray-50 transition">
        Naar fitness <ChevronRight size={14} />
      </Link>
    </section>
  )
}

// "Volgende workout: B" with a small start button, or "Ga verder" for an open one.
function WorkoutRow({ person }) {
  const w = person.workout
  if (!w || (!w.volgende && !w.lopend)) return null
  return (
    <div className="mt-2" data-testid={`home-workout-${person.persoon}`}>
      {w.lopend ? (
        <Link to={`/fitness/workout/${w.lopend.id}`} className="inline-flex items-center gap-1 bg-green-600 text-white px-2.5 py-1.5 rounded-lg text-xs font-semibold">
          <Play size={12} /> Ga verder ({w.lopend.code})
        </Link>
      ) : (
        <>
          <div className="text-xs text-gray-700">Volgende workout: <span className="font-semibold">{w.volgende.code}</span></div>
          <Link to={`/fitness/start?persoon=${person.persoon}`} className="mt-1 inline-flex items-center gap-1 bg-green-600 text-white px-2.5 py-1.5 rounded-lg text-xs font-semibold">
            <Play size={12} /> Start
          </Link>
        </>
      )}
    </div>
  )
}

const WHEN_LABEL = { vandaag: 'Vandaag', morgen: 'Morgen', gemist: 'Gemist' }

// Vriezerplan reminders of today and tomorrow (plus missed ones). Gedaan /
// Overslaan stop the push notification and hide the line.
function FreezerCard({ block, user, onChanged }) {
  const [busy, setBusy] = useState(null)

  async function mark(id, status) {
    setBusy(id)
    try {
      await api.setFreezerReminderStatus(id, status, user)
      await onChanged()
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="bg-sky-50 border border-sky-200 rounded-xl p-4" data-testid="home-freezer">
      <Link to="/vriezer" className="flex items-center gap-2 font-semibold text-gray-900 mb-2">
        <Snowflake size={18} className="text-sky-600" /> Vriezer
      </Link>
      <ul className="space-y-3">
        {block.herinneringen.map(h => (
          <li key={h.id} className="text-sm">
            <div className="text-gray-900">{h.tekst}</div>
            <div className="text-xs text-gray-500 mt-0.5">
              {WHEN_LABEL[h.wanneer] || h.datum} {h.tijd}
              {h.gemist ? ' · niet verstuurd' : h.status === 'verstuurd' ? ' · melding verstuurd' : ''}
            </div>
            <div className="flex gap-2 mt-1.5">
              <button onClick={() => mark(h.id, 'gedaan')} disabled={busy === h.id}
                className="bg-sky-600 text-white px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-50">
                Gedaan
              </button>
              <button onClick={() => mark(h.id, 'overgeslagen')} disabled={busy === h.id}
                className="border border-sky-300 text-sky-800 px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-50">
                Overslaan
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

function CookPlanCard({ title, icon, items, user, onChanged, testId, showStart = true }) {
  return (
    <section className={card} data-testid={testId}>
      <h2 className="font-semibold text-gray-900 flex items-center gap-2">{icon} {title}</h2>
      <ul className="divide-y divide-gray-100">
        {items.map(i => <CookMoment key={i.id} item={i} user={user} onChanged={onChanged} showStart={showStart} />)}
      </ul>
    </section>
  )
}
