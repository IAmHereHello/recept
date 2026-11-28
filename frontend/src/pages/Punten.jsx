import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { localTodayISO } from './Gewicht'
import { Trophy, Flame, PartyPopper, Settings2, Trash2, Plus, X, Check, Gift, Bot } from 'lucide-react'

// Same person colors as the Gewicht page; team bonuses in amber.
const COLORS = { michael: '#16a34a', rachel: '#9333ea', team: '#d97706' }
const NAMES = { michael: 'Michael', rachel: 'Rachel', team: 'Team' }

function fmtDate(iso, opts = { weekday: 'short', day: 'numeric', month: 'short' }) {
  return new Date(iso + 'T12:00:00').toLocaleDateString('nl-NL', opts)
}

// No browser confirm(): Claude in Chrome gets stuck on native dialogs, so every
// "are you sure" is asked inside the page.
export function InlineConfirm({ text, confirmLabel = 'Ja, verwijder', onConfirm, onCancel }) {
  return (
    <div className="flex items-center gap-2 flex-wrap bg-red-50 border border-red-200 rounded-lg px-2 py-1.5 text-xs text-red-800" role="alertdialog">
      <span className="flex-1 min-w-0">{text}</span>
      <button onClick={onConfirm} className="bg-red-600 text-white px-2 py-1 rounded-md font-medium">{confirmLabel}</button>
      <button onClick={onCancel} className="px-2 py-1 rounded-md border border-red-200">Annuleer</button>
    </div>
  )
}

function Sheet({ title, onClose, children }) {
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

function Dot({ who }) {
  return <span className="w-2.5 h-2.5 rounded-full inline-block shrink-0" style={{ background: COLORS[who] }} />
}

function Celebration({ milestones, onDismiss }) {
  if (!milestones.length) return null
  return (
    <div className="space-y-2 mb-4" data-testid="celebration">
      {milestones.map(m => (
        <div key={m.id} className="rounded-xl p-3 bg-gradient-to-r from-amber-100 via-pink-100 to-green-100 border border-amber-200" role="status">
          <div className="flex items-start gap-2">
            <PartyPopper size={22} className="text-amber-600 shrink-0" />
            <div className="flex-1">
              <div className="font-bold text-gray-900">Mijlpaal bereikt: {m.punten} punten!</div>
              <div className="text-sm text-gray-700">
                {m.beloning ? <>Jullie beloning: <strong>{m.beloning}</strong>. Goed gedaan, team!</> : 'Goed gedaan, team! Vul de beloning in bij de instellingen.'}
              </div>
            </div>
          </div>
          <button onClick={() => onDismiss(m)} className="mt-2 w-full bg-white/80 rounded-lg py-1.5 text-sm font-medium text-amber-800">
            Hoera!
          </button>
        </div>
      ))}
    </div>
  )
}

export function Punten() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [entry, setEntry] = useState(null) // add-entry sheet state
  const [confirmId, setConfirmId] = useState(null) // timeline row asking "verwijderen?"
  const [celebrate, setCelebrate] = useState([])
  const user = getUser()

  useEffect(() => { load() }, [])

  async function load() {
    try {
      const d = await api.getPointsOverview()
      setData(d)
      // Unlocked and not yet dismissed by whoever is using the app (or by
      // nobody, when no user is chosen).
      setCelebrate(d.mijlpalen.filter(m => m.ontgrendeld && (user
        ? !m[`gezien_${user}`]
        : !m.gezien_michael && !m.gezien_rachel)))
    } catch (e) {
      setError(e.message)
    }
  }

  async function dismiss(m) {
    setCelebrate(c => c.filter(x => x.id !== m.id))
    await api.markMilestoneSeen(m.id, user || null)
  }

  const activeActs = data ? data.instellingen.activiteiten.filter(a => a.actief) : []

  function openEntry() {
    setEntry({ person: user || 'michael', activity_id: activeActs[0]?.id ?? '', date: localTodayISO(), description: '', note: '', error: null })
  }

  const chosenAct = entry && activeActs.find(a => a.id === Number(entry.activity_id))

  async function submitEntry() {
    if (!chosenAct) return
    if (chosenAct.omschrijving_verplicht && !entry.description.trim()) {
      setEntry(e => ({ ...e, error: 'Vul een korte omschrijving in' }))
      return
    }
    if (!entry.date || entry.date > localTodayISO()) {
      setEntry(e => ({ ...e, error: 'Kies een datum vandaag of eerder' }))
      return
    }
    try {
      await api.addPointEntry({
        person: entry.person, activity_id: chosenAct.id, date: entry.date,
        note: entry.note.trim() || null, description: entry.description.trim() || null,
      })
      setEntry(null)
      await load()
    } catch (e) {
      setEntry(x => ({ ...x, error: e.message }))
    }
  }

  async function deleteEntry(item) {
    setConfirmId(null)
    await api.deletePointEntry(item.id)
    await load()
  }

  async function toggleDone(m, done, date) {
    await api.setMilestoneDone(m.id, { done, date: date || localTodayISO() })
    await load()
  }

  if (error) return <div className="p-4 text-red-600">{error}</div>
  if (!data) return <div className="text-center py-8 text-gray-400">Laden...</div>

  const p = data.personen
  const w = data.week
  const next = data.volgende_mijlpaal
  const streak = data.streak

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-4 mb-6">
        <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
          <Trophy size={22} className="text-green-600" /> Punten
        </h1>
        <div className="flex items-center gap-2">
          <Link to="/punten/instellingen" aria-label="Puntinstellingen" className="p-2 text-gray-500 hover:text-gray-700">
            <Settings2 size={18} />
          </Link>
          <button id="points-add" onClick={openEntry}
            className="flex items-center gap-1.5 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 transition">
            <Plus size={14} /> Invoeren
          </button>
        </div>
      </div>

      <Celebration milestones={celebrate} onDismiss={dismiss} />

      {/* Team pot */}
      <div className="bg-white border border-gray-100 rounded-xl p-4 shadow-sm mb-4">
        <div className="text-xs text-gray-500">Teamtotaal</div>
        <div className="text-4xl font-bold text-gray-900" data-testid="team-total">{data.teamtotaal}</div>
        <div className="flex gap-3 text-xs text-gray-600 mt-1 flex-wrap">
          {['michael', 'rachel', 'team'].map(k => (
            <span key={k} className="flex items-center gap-1"><Dot who={k} /> {k === 'team' ? 'Teambonus' : NAMES[k]} {p[k].totaal}</span>
          ))}
        </div>
        <div className="mt-4">
          {next ? (
            <>
              <div className="flex justify-between text-xs text-gray-600 mb-1">
                <span>Volgende mijlpaal: <strong>{next.punten}</strong>{next.beloning ? ` (${next.beloning})` : ''}</span>
                <span>nog {next.nog_nodig}</span>
              </div>
              <div className="h-3 bg-gray-100 rounded-full overflow-hidden" role="progressbar" aria-valuenow={next.voortgang_procent} aria-valuemin={0} aria-valuemax={100}>
                <div className="h-full bg-green-500 rounded-full transition-all" style={{ width: `${next.voortgang_procent}%` }} />
              </div>
            </>
          ) : (
            <div className="text-sm text-green-700">Alle mijlpalen gehaald! Voeg een nieuwe toe bij de instellingen.</div>
          )}
        </div>
      </div>

      {/* This week + streak */}
      <div className="grid grid-cols-2 gap-3 mb-4">
        <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
          <div className="text-xs text-gray-500 mb-1">Deze week ({fmtDate(w.start, { day: 'numeric', month: 'short' })} t/m {fmtDate(w.eind, { day: 'numeric', month: 'short' })})</div>
          <div className="space-y-0.5 text-sm">
            <div className="flex justify-between"><span className="flex items-center gap-1"><Dot who="michael" /> Michael</span><strong>{w.punten.michael}</strong></div>
            <div className="flex justify-between"><span className="flex items-center gap-1"><Dot who="rachel" /> Rachel</span><strong>{w.punten.rachel}</strong></div>
            {w.punten.team > 0 && <div className="flex justify-between"><span className="flex items-center gap-1"><Dot who="team" /> Bonus</span><strong>{w.punten.team}</strong></div>}
            <div className="flex justify-between border-t border-gray-100 pt-0.5"><span>Samen</span><strong>{w.punten.samen}</strong></div>
          </div>
        </div>
        <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
          <div className="text-xs text-gray-500 mb-1">Streak</div>
          <div className="text-2xl font-bold text-gray-900 flex items-center gap-1" data-testid="streak">
            <Flame size={20} className={streak.huidig_weken > 0 ? 'text-orange-500' : 'text-gray-300'} />
            {streak.huidig_weken} {streak.huidig_weken === 1 ? 'week' : 'weken'}
          </div>
          <div className="text-[11px] text-gray-500">
            Nog {streak.weken_tot_volgende_bonus} {streak.weken_tot_volgende_bonus === 1 ? 'week' : 'weken'} tot +{streak.bonus_punten}
            {!streak.huidige_week_telt_al_mee && ' (deze week telt mee zodra jullie allebei gewogen en gesport hebben)'}
          </div>
        </div>
      </div>

      <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4 text-xs text-gray-600 space-y-1">
        <div className="flex items-center gap-1">
          {w.weekbonus_behaald ? <Check size={12} className="text-green-600" /> : <span className="w-3" />}
          Weekbonus: Michael {w.sport_invoeren.michael}/{w.weekbonus_nodig_per_persoon}, Rachel {w.sport_invoeren.rachel}/{w.weekbonus_nodig_per_persoon} keer gesport
          {w.weekbonus_behaald && <strong className="text-green-700 ml-1">behaald!</strong>}
        </div>
        <div className="flex items-center gap-1">
          {w.gewogen.michael && w.gewogen.rachel ? <Check size={12} className="text-green-600" /> : <span className="w-3" />}
          Gewogen: Michael {w.gewogen.michael ? 'ja' : 'nog niet'}, Rachel {w.gewogen.rachel ? 'ja' : 'nog niet'}
        </div>
      </div>

      {/* Rewards */}
      {data.ontgrendelde_beloningen.length > 0 && (
        <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4">
          <h2 className="font-semibold text-gray-900 text-sm mb-2 flex items-center gap-1"><Gift size={14} /> Beloningen</h2>
          <ul className="space-y-1.5">
            {data.ontgrendelde_beloningen.map(m => (
              <li key={m.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={m.gedaan} aria-label={`Beloning ${m.punten} gedaan`}
                  onChange={e => toggleDone(m, e.target.checked)} className="accent-green-600" />
                <span className={`flex-1 ${m.gedaan ? 'line-through text-gray-400' : 'text-gray-800'}`}>
                  {m.punten}: {m.beloning || <em className="text-gray-400">beloning nog invullen</em>}
                </span>
                {m.gedaan && (
                  <input type="date" value={m.gedaan_op} max={localTodayISO()} aria-label="Gedaan op"
                    onChange={e => e.target.value && toggleDone(m, true, e.target.value)}
                    className="text-xs border border-gray-200 rounded px-1 py-0.5" />
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Timeline */}
      <h2 className="font-semibold text-gray-900 mb-2">Tijdlijn</h2>
      {data.tijdlijn.length === 0 ? (
        <div className="text-center py-6 text-gray-400 text-sm italic">Nog geen punten. Tijd om te sporten!</div>
      ) : (
        <ul className="bg-white border border-gray-100 rounded-xl shadow-sm divide-y divide-gray-100" data-testid="timeline">
          {data.tijdlijn.map(i => (
            <li key={i.key} className="px-3 py-2">
              {confirmId === i.key ? (
                <InlineConfirm
                  text={`${i.wat} (${NAMES[i.persoon]}, ${i.punten} punten) verwijderen?`}
                  onConfirm={() => deleteEntry(i)}
                  onCancel={() => setConfirmId(null)}
                />
              ) : (
                <div className="flex items-center gap-2 text-sm">
                  <Dot who={i.persoon} />
                  <div className="flex-1 min-w-0">
                    <div className="text-gray-900 truncate">
                      {i.wat}{i.omschrijving ? `: ${i.omschrijving}` : ''}
                    </div>
                    <div className="text-[11px] text-gray-500 flex items-center gap-1">
                      {NAMES[i.persoon]} · {i.soort === 'weekmenu' ? `week van ${fmtDate(i.datum, { day: 'numeric', month: 'short' })}` : fmtDate(i.datum)}
                      {i.bron === 'import' && <><Bot size={10} /> import</>}
                      {i.bron === 'automatisch' && ' · automatisch'}
                      {i.notitie && ` · ${i.notitie}`}
                    </div>
                  </div>
                  <span className="font-semibold text-green-700">+{i.punten}</span>
                  {i.verwijderbaar ? (
                    <button onClick={() => setConfirmId(i.key)} className="p-1 text-gray-400 hover:text-red-500" aria-label="Invoer verwijderen">
                      <Trash2 size={13} />
                    </button>
                  ) : <span className="w-[21px]" />}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="text-[11px] text-gray-400 mt-2">
        Automatische punten (wegen, weekbonus, streak) verdwijnen alleen via hun bron: een weging verwijderen of de bonusvoorwaarde vervalt.
      </p>

      {entry && (
        <Sheet title="Punten invoeren" onClose={() => setEntry(null)}>
          <div className="space-y-3">
            <div className="flex gap-2">
              {['michael', 'rachel'].map(k => (
                <button key={k} onClick={() => setEntry(e => ({ ...e, person: k }))}
                  className={`flex-1 py-2 rounded-xl text-sm font-medium border transition ${entry.person === k ? 'bg-green-600 text-white border-green-600' : 'border-gray-200 text-gray-700'}`}>
                  {NAMES[k]}
                </button>
              ))}
            </div>
            <div>
              <label htmlFor="pt-activity" className="block text-sm font-medium text-gray-700 mb-1">Activiteit</label>
              <select id="pt-activity" value={entry.activity_id} className={inputCls}
                onChange={e => setEntry(x => ({ ...x, activity_id: e.target.value, error: null }))}>
                {activeActs.map(a => <option key={a.id} value={a.id}>{a.naam} ({a.punten})</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="pt-date" className="block text-sm font-medium text-gray-700 mb-1">Datum</label>
              <input id="pt-date" type="date" max={localTodayISO()} value={entry.date} className={inputCls}
                onChange={e => setEntry(x => ({ ...x, date: e.target.value, error: null }))} />
            </div>
            {chosenAct?.omschrijving_verplicht && (
              <div>
                <label htmlFor="pt-desc" className="block text-sm font-medium text-gray-700 mb-1">Korte omschrijving (verplicht)</label>
                <input id="pt-desc" type="text" maxLength={200} value={entry.description} className={inputCls} placeholder="bv. trouwringen besteld"
                  onChange={e => setEntry(x => ({ ...x, description: e.target.value, error: null }))} />
              </div>
            )}
            <div>
              <label htmlFor="pt-note" className="block text-sm font-medium text-gray-700 mb-1">Notitie (optioneel)</label>
              <input id="pt-note" type="text" maxLength={500} value={entry.note} className={inputCls}
                onChange={e => setEntry(x => ({ ...x, note: e.target.value }))} />
            </div>
            {entry.error && <p className="text-sm text-red-600">{entry.error}</p>}
            <button onClick={submitEntry} disabled={!chosenAct}
              className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition">
              Opslaan
            </button>
          </div>
        </Sheet>
      )}
    </div>
  )
}
