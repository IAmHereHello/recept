import { useState, useEffect } from 'react'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { InlineConfirm } from '../components/InlineConfirm'
import { Scale, X, Pencil, Trash2, Plus, UserCog, TriangleAlert, Check } from 'lucide-react'
import { Odometer } from '../components/motion'

// Fixed colors per person, used in the chart and the person cards.
const COLORS = { michael: '#16a34a', rachel: '#9333ea' }
const WEIGHT_MIN = 30
const WEIGHT_MAX = 300

const ACTIVITY_LABELS = {
  zittend: 'Zittend',
  licht_actief: 'Licht actief',
  matig_actief: 'Matig actief',
  zeer_actief: 'Zeer actief',
}

// Local calendar date (not toISOString, which is UTC and gives "yesterday"
// shortly after midnight in the Netherlands).
export function localTodayISO() {
  const d = new Date()
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function parseKg(text) {
  const n = Number(String(text).trim().replace(',', '.'))
  if (!Number.isFinite(n) || n <= 0) return null
  return Math.round(n * 10) / 10
}

function fmtKg(v, digits = 1) {
  if (v == null) return '–'
  return v.toLocaleString('nl-NL', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtDate(iso, opts = { weekday: 'short', day: 'numeric', month: 'short' }) {
  return new Date(iso + 'T12:00:00').toLocaleDateString('nl-NL', opts)
}

function fmtPace(v) {
  if (v == null) return '–'
  const sign = v > 0 ? '+' : ''
  return `${sign}${fmtKg(v, 2)} kg/wk`
}

// ---------- Chart ----------

const W = 340
const H = 200
const PAD = { l: 34, r: 8, t: 10, b: 24 }

function toDay(iso) {
  return Math.round(new Date(iso + 'T12:00:00').getTime() / 86400000)
}

function niceStep(range) {
  const raw = range / 4
  const pow = 10 ** Math.floor(Math.log10(raw))
  for (const m of [1, 2, 5, 10]) if (raw <= m * pow) return m * pow
  return 10 * pow
}

export function WeightChart({ people }) {
  const series = people.filter(p => p.measurements.length > 0)
  if (series.length === 0) {
    return <div className="text-center py-10 text-gray-400 text-sm italic">Nog geen metingen</div>
  }
  const single = people.length === 1
  const days = series.flatMap(p => p.measurements.map(m => toDay(m.measured_on)))
  let x0 = Math.min(...days)
  let x1 = Math.max(...days)
  if (x1 - x0 < 14) { x0 -= 7; x1 += 7 }
  const kgs = series.flatMap(p => p.measurements.map(m => m.weight_kg))
  if (single && people[0].profile.goal_weight_kg) kgs.push(people[0].profile.goal_weight_kg)
  const step = niceStep(Math.max(Math.max(...kgs) - Math.min(...kgs), 2))
  const y0 = Math.floor((Math.min(...kgs) - step / 2) / step) * step
  const y1 = Math.ceil((Math.max(...kgs) + step / 2) / step) * step

  const sx = d => PAD.l + ((d - x0) / (x1 - x0)) * (W - PAD.l - PAD.r)
  const sy = kg => PAD.t + (1 - (kg - y0) / (y1 - y0)) * (H - PAD.t - PAD.b)

  const yTicks = []
  for (let v = y0; v <= y1 + 1e-9; v += step) yTicks.push(Math.round(v * 10) / 10)
  const xTicks = [0, 1, 2, 3].map(i => Math.round(x0 + (i / 3) * (x1 - x0)))

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label="Gewichtsgrafiek">
      {yTicks.map(v => (
        <g key={v}>
          <line x1={PAD.l} x2={W - PAD.r} y1={sy(v)} y2={sy(v)} stroke="#f3f4f6" />
          <text x={PAD.l - 4} y={sy(v) + 3} textAnchor="end" fontSize="9" fill="#9ca3af">{v}</text>
        </g>
      ))}
      {xTicks.map((d, i) => (
        <text key={i} x={sx(d)} y={H - 6} textAnchor={i === 0 ? 'start' : i === 3 ? 'end' : 'middle'} fontSize="9" fill="#9ca3af">
          {new Date(d * 86400000).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })}
        </text>
      ))}
      {single && people[0].profile.goal_weight_kg && (
        <g>
          <line x1={PAD.l} x2={W - PAD.r} y1={sy(people[0].profile.goal_weight_kg)} y2={sy(people[0].profile.goal_weight_kg)}
            stroke="#f59e0b" strokeDasharray="2 3" />
          <text x={W - PAD.r} y={sy(people[0].profile.goal_weight_kg) - 3} textAnchor="end" fontSize="9" fill="#d97706">doel</text>
        </g>
      )}
      {series.map(p => {
        const color = COLORS[p.person]
        const pts = p.measurements.map(m => [sx(toDay(m.measured_on)), sy(m.weight_kg)])
        const t = p.stats.trend_line
        return (
          <g key={p.person}>
            {t && (
              <line
                data-testid={`trend-${p.person}`}
                x1={sx(toDay(t.from_date))} y1={sy(t.from_kg)} x2={sx(toDay(t.to_date))} y2={sy(t.to_kg)}
                stroke={color} strokeOpacity="0.45" strokeWidth="2" strokeDasharray="5 4"
              />
            )}
            <polyline points={pts.map(q => q.join(',')).join(' ')} fill="none" stroke={color} strokeWidth="2" />
            {pts.map((q, i) => <circle key={i} cx={q[0]} cy={q[1]} r="2.5" fill={color} />)}
          </g>
        )
      })}
    </svg>
  )
}

// ---------- Page ----------

function Stat({ label, value, sub }) {
  return (
    <div className="bg-gray-50 rounded-lg px-2 py-1.5">
      <div className="text-[11px] text-gray-500">{label}</div>
      <div className="text-sm font-semibold text-gray-900">{typeof value === 'string' || typeof value === 'number' ? <Odometer value={value} /> : value}</div>
      {sub && <div className="text-[10px] text-gray-400">{sub}</div>}
    </div>
  )
}

function Sheet({ title, onClose, children }) {
  // z-[60] so the fixed Nav (z-50) can't swallow clicks near the bottom edge.
  return (
    <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
      <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[85vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-gray-900">{title}</h3>
          <button onClick={onClose} aria-label="Sluiten"><X size={20} className="text-gray-500" /></button>
        </div>
        {children}
      </div>
    </div>
  )
}

const inputCls = 'w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500'

export function Gewicht() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [view, setView] = useState('beide') // 'beide' | 'michael' | 'rachel'
  const [weighModal, setWeighModal] = useState(null) // { id?, person, date, kg, error }
  const [profileModal, setProfileModal] = useState(null) // { person, ...fields }
  const [deleteId, setDeleteId] = useState(null) // measurement asking "verwijderen?"

  useEffect(() => { load() }, [])

  function load() {
    return api.getWeightOverview().then(setData).finally(() => setLoading(false))
  }

  const nameOf = person => data?.people.find(p => p.person === person)?.name ?? person

  function openWeigh(person) {
    setWeighModal({ person: person || getUser() || 'michael', date: localTodayISO(), kg: '', error: null, conflict: null })
  }

  function openEdit(person, m) {
    setWeighModal({ id: m.id, person, date: m.measured_on, kg: String(m.weight_kg).replace('.', ','), error: null, conflict: null })
  }

  // overwrite=true is only sent after the in-page "overschrijven?" question
  // (no browser confirm(): Claude in Chrome gets stuck on native dialogs).
  async function submitWeigh(overwrite = false) {
    const kg = parseKg(weighModal.kg)
    if (kg == null || kg < WEIGHT_MIN || kg > WEIGHT_MAX) {
      setWeighModal(w => ({ ...w, error: `Vul een gewicht in tussen ${WEIGHT_MIN} en ${WEIGHT_MAX} kg`, conflict: null }))
      return
    }
    if (!weighModal.date || weighModal.date > localTodayISO()) {
      setWeighModal(w => ({ ...w, error: 'Kies een datum vandaag of eerder', conflict: null }))
      return
    }
    const body = { measured_on: weighModal.date, weight_kg: kg, overwrite }
    try {
      if (weighModal.id) await api.updateWeight(weighModal.id, body)
      else await api.addWeight(weighModal.person, body)
      setWeighModal(null)
      await load()
    } catch (e) {
      if (e.status === 409 && !overwrite) {
        setWeighModal(w => ({ ...w, error: null, conflict: { existing: e.detail.existing, kg } }))
        return
      }
      setWeighModal(w => ({ ...w, error: e.message, conflict: null }))
    }
  }

  async function deleteMeasurement(m) {
    setDeleteId(null)
    await api.deleteWeight(m.id)
    await load()
  }

  function openProfile(p) {
    const f = p.profile
    const s = v => (v == null ? '' : String(v))
    setProfileModal({
      person: p.person,
      height_cm: s(f.height_cm),
      birth_year: s(f.birth_year),
      sex: f.sex || '',
      activity_level: f.activity_level || '',
      goal_weight_kg: s(f.goal_weight_kg).replace('.', ','),
      kcal_target: s(f.kcal_target),
      error: null,
    })
  }

  async function submitProfile() {
    const m = profileModal
    const num = v => (String(v).trim() === '' ? null : Number(v))
    const body = {
      height_cm: num(m.height_cm),
      birth_year: num(m.birth_year),
      sex: m.sex || null,
      activity_level: m.activity_level || null,
      goal_weight_kg: String(m.goal_weight_kg).trim() === '' ? null : parseKg(m.goal_weight_kg),
      kcal_target: num(m.kcal_target),
    }
    try {
      await api.updateWeightProfile(m.person, body)
      setProfileModal(null)
      await load()
    } catch {
      setProfileModal(p => ({ ...p, error: 'Controleer de velden: lengte 100 tot 250 cm, doelgewicht 30 tot 300 kg, kcal 800 tot 6000.' }))
    }
  }

  const chartPeople = data ? data.people.filter(p => view === 'beide' || p.person === view) : []

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-4 mb-6">
        <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
          <Scale size={22} className="text-green-600" /> Gewicht
        </h1>
        <button
          onClick={() => openWeigh()}
          className="flex items-center gap-1.5 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 transition"
        >
          <Plus size={14} /> Wegen
        </button>
      </div>

      {loading || !data ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : (
        <>
          <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4">
            <div className="flex gap-1 mb-2">
              {[['beide', 'Beide'], ['michael', 'Michael'], ['rachel', 'Rachel']].map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setView(key)}
                  className={`text-xs px-3 py-1 rounded-full font-medium transition ${view === key ? 'bg-green-600 text-white' : 'bg-gray-100 text-gray-600'}`}
                >
                  {label}
                </button>
              ))}
            </div>
            <WeightChart people={chartPeople} />
            <div className="flex gap-3 text-[11px] text-gray-500 mt-1">
              {chartPeople.map(p => (
                <span key={p.person} className="flex items-center gap-1">
                  <span className="w-3 h-0.5 inline-block" style={{ background: COLORS[p.person] }} /> {p.name}
                </span>
              ))}
              <span>stippellijn = trend laatste 8 weken</span>
            </div>
          </div>

          <div className="space-y-4">
            {data.people.map(p => {
              const s = p.stats
              const toGo = s.to_go_kg == null ? '–' : s.to_go_kg <= 0 ? 'Doel bereikt' : `${fmtKg(s.to_go_kg)} kg`
              return (
                <div key={p.person} className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
                  <div className="flex items-center justify-between">
                    <h2 className="font-semibold text-gray-900 flex items-center gap-2">
                      <span className="w-2.5 h-2.5 rounded-full inline-block" style={{ background: COLORS[p.person] }} />
                      {p.name}
                    </h2>
                    <div className="flex gap-1">
                      <button onClick={() => openProfile(p)} className="p-1.5 text-gray-400 hover:text-gray-600" aria-label={`Profiel ${p.name}`}>
                        <UserCog size={16} />
                      </button>
                      <button onClick={() => openWeigh(p.person)} className="text-xs text-green-600 font-medium px-2">
                        + Wegen
                      </button>
                    </div>
                  </div>

                  {p.weighed_this_week ? (
                    <div className="mt-2 text-xs flex items-center gap-1 text-green-700 bg-green-50 rounded-lg px-2 py-1">
                      <Check size={12} /> Deze week gewogen: {fmtKg(p.this_week_measurement.weight_kg)} kg op {fmtDate(p.this_week_measurement.measured_on)}
                    </div>
                  ) : (
                    <div className="mt-2 text-xs flex items-center gap-1 text-amber-700 bg-amber-50 rounded-lg px-2 py-1">
                      <TriangleAlert size={12} /> Deze week nog niet gewogen
                    </div>
                  )}

                  <div className="grid grid-cols-3 gap-2 mt-3">
                    <Stat label="Start" value={s.start_weight_kg != null ? `${fmtKg(s.start_weight_kg)} kg` : '–'} sub={s.start_date && fmtDate(s.start_date, { day: 'numeric', month: 'short', year: '2-digit' })} />
                    <Stat label="Huidig" value={s.current_weight_kg != null ? `${fmtKg(s.current_weight_kg)} kg` : '–'} sub={s.current_date && fmtDate(s.current_date, { day: 'numeric', month: 'short' })} />
                    <Stat label="Doel" value={p.profile.goal_weight_kg != null ? `${fmtKg(p.profile.goal_weight_kg)} kg` : '–'} />
                    <Stat label="Nog te gaan" value={toGo} />
                    <Stat label="Tempo (4 wk)" value={fmtPace(s.pace_kg_per_week_4w)} />
                    <Stat
                      label="Kcal-doel"
                      value={p.profile.kcal_target ? `${p.profile.kcal_target} kcal` : '–'}
                      sub={p.profile.kcal_target_updated_at && `sinds ${fmtDate(p.profile.kcal_target_updated_at.slice(0, 10), { day: 'numeric', month: 'short' })}`}
                    />
                  </div>
                  {p.profile.kcal_target_note && (
                    <p className="text-[11px] text-gray-500 mt-2 italic">{p.profile.kcal_target_note}</p>
                  )}

                  {p.measurements.length > 0 && (
                    <details className="mt-3">
                      <summary className="text-xs text-gray-500 cursor-pointer">Alle metingen ({p.measurements.length})</summary>
                      <ul className="mt-2 divide-y divide-gray-100">
                        {[...p.measurements].reverse().map(m => (
                          deleteId === m.id ? (
                            <li key={m.id} className="py-1.5">
                              <InlineConfirm
                                text={`Meting van ${p.name} op ${fmtDate(m.measured_on)} (${fmtKg(m.weight_kg)} kg) verwijderen?`}
                                onConfirm={() => deleteMeasurement(m)}
                                onCancel={() => setDeleteId(null)}
                              />
                            </li>
                          ) : (
                          <li key={m.id} className="flex items-center justify-between py-1.5 text-sm">
                            <span className="text-gray-600">{fmtDate(m.measured_on, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}</span>
                            <span className="flex items-center gap-1">
                              <span className="font-medium text-gray-900 mr-1">{fmtKg(m.weight_kg)} kg</span>
                              <button onClick={() => openEdit(p.person, m)} className="p-1 text-gray-400 hover:text-gray-600" aria-label="Meting corrigeren">
                                <Pencil size={12} />
                              </button>
                              <button onClick={() => setDeleteId(m.id)} className="p-1 text-gray-400 hover:text-red-500" aria-label="Meting verwijderen">
                                <Trash2 size={12} />
                              </button>
                            </span>
                          </li>
                          )
                        ))}
                      </ul>
                    </details>
                  )}
                </div>
              )
            })}
          </div>
        </>
      )}

      {weighModal && (
        <Sheet title={weighModal.id ? 'Meting corrigeren' : 'Wegen'} onClose={() => setWeighModal(null)}>
          <div className="space-y-3">
            {!weighModal.id && (
              <div className="flex gap-2">
                {data.people.map(p => (
                  <button
                    key={p.person}
                    onClick={() => setWeighModal(w => ({ ...w, person: p.person }))}
                    className={`flex-1 py-2 rounded-xl text-sm font-medium border transition ${weighModal.person === p.person ? 'bg-green-600 text-white border-green-600' : 'border-gray-200 text-gray-700'}`}
                  >
                    {p.name}
                  </button>
                ))}
              </div>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="weigh-date" className="block text-sm font-medium text-gray-700 mb-1">Datum</label>
                <input id="weigh-date" type="date" max={localTodayISO()} value={weighModal.date}
                  onChange={e => setWeighModal(w => ({ ...w, date: e.target.value, error: null, conflict: null }))} className={inputCls} />
              </div>
              <div>
                <label htmlFor="weigh-kg" className="block text-sm font-medium text-gray-700 mb-1">Gewicht (kg)</label>
                <input id="weigh-kg" type="text" inputMode="decimal" placeholder="bv. 82,4" value={weighModal.kg}
                  onChange={e => setWeighModal(w => ({ ...w, kg: e.target.value, error: null, conflict: null }))} className={inputCls} autoFocus />
              </div>
            </div>
            <p className="text-[11px] text-gray-400">Eén meting per week (zondag t/m zaterdag). Vergeten? Kies de juiste datum.</p>
            {weighModal.error && <p className="text-sm text-red-600">{weighModal.error}</p>}
            {weighModal.conflict && (
              <InlineConfirm
                text={`${nameOf(weighModal.person)} heeft deze week al een meting: ${fmtKg(weighModal.conflict.existing.weight_kg)} kg op ${fmtDate(weighModal.conflict.existing.measured_on)}. Overschrijven met ${fmtKg(weighModal.conflict.kg)} kg?`}
                confirmLabel="Ja, overschrijven"
                onConfirm={() => submitWeigh(true)}
                onCancel={() => setWeighModal(w => ({ ...w, conflict: null }))}
              />
            )}
            <button onClick={() => submitWeigh(false)} disabled={!weighModal.kg}
              className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition">
              Opslaan
            </button>
          </div>
        </Sheet>
      )}

      {profileModal && (
        <Sheet title={`Profiel ${nameOf(profileModal.person)}`} onClose={() => setProfileModal(null)}>
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="p-height" className="block text-sm font-medium text-gray-700 mb-1">Lengte (cm)</label>
                <input id="p-height" type="number" inputMode="numeric" value={profileModal.height_cm}
                  onChange={e => setProfileModal(p => ({ ...p, height_cm: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label htmlFor="p-birth" className="block text-sm font-medium text-gray-700 mb-1">Geboortejaar</label>
                <input id="p-birth" type="number" inputMode="numeric" value={profileModal.birth_year}
                  onChange={e => setProfileModal(p => ({ ...p, birth_year: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label htmlFor="p-sex" className="block text-sm font-medium text-gray-700 mb-1">Geslacht</label>
                <select id="p-sex" value={profileModal.sex}
                  onChange={e => setProfileModal(p => ({ ...p, sex: e.target.value }))} className={inputCls}>
                  <option value="">Kies...</option>
                  <option value="man">Man</option>
                  <option value="vrouw">Vrouw</option>
                </select>
              </div>
              <div>
                <label htmlFor="p-goal" className="block text-sm font-medium text-gray-700 mb-1">Doelgewicht (kg)</label>
                <input id="p-goal" type="text" inputMode="decimal" value={profileModal.goal_weight_kg}
                  onChange={e => setProfileModal(p => ({ ...p, goal_weight_kg: e.target.value }))} className={inputCls} />
              </div>
            </div>
            <div>
              <label htmlFor="p-activity" className="block text-sm font-medium text-gray-700 mb-1">Activiteitsniveau</label>
              <select id="p-activity" value={profileModal.activity_level}
                onChange={e => setProfileModal(p => ({ ...p, activity_level: e.target.value }))} className={inputCls}>
                <option value="">Kies...</option>
                {Object.entries(ACTIVITY_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="p-kcal" className="block text-sm font-medium text-gray-700 mb-1">Huidig kcal-doel</label>
              <input id="p-kcal" type="number" inputMode="numeric" value={profileModal.kcal_target}
                onChange={e => setProfileModal(p => ({ ...p, kcal_target: e.target.value }))} className={inputCls} />
              <p className="text-[11px] text-gray-400 mt-1">Wordt normaal wekelijks door Claude bijgewerkt.</p>
            </div>
            {profileModal.error && <p className="text-sm text-red-600">{profileModal.error}</p>}
            <button onClick={submitProfile}
              className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 transition">
              Opslaan
            </button>
          </div>
        </Sheet>
      )}
    </div>
  )
}
