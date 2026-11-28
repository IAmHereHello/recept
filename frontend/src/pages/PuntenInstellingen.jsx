import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { InlineConfirm } from '../components/InlineConfirm'
import { ArrowLeft, Trash2, Plus } from 'lucide-react'

const cell = 'border border-gray-200 rounded-lg px-2 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500'

const RULES = [
  ['weigh_points', 'Wegen: punten per persoon per week'],
  ['weekmenu_points_per_day', 'Weekmenu: punten per dag volgens plan'],
  ['weekbonus_points', 'Weekbonus: punten (team)'],
  ['weekbonus_min_sport', 'Weekbonus: sport-invoeren per persoon nodig'],
  ['streak_weeks', 'Streakbonus: elke zoveel weken op rij'],
  ['streak_points', 'Streakbonus: punten (team)'],
  ['streak_min_sport', 'Streak: sport-invoeren per persoon per week nodig'],
]

function Saved({ show }) {
  return show ? <span className="text-xs text-green-700" role="status">Opgeslagen</span> : null
}

function ActivityRow({ act, onSaved }) {
  const [f, setF] = useState(act)
  const [err, setErr] = useState(null)
  const [saved, setSaved] = useState(false)
  const [confirm, setConfirm] = useState(false)
  useEffect(() => setF(act), [act])

  async function save(patch = {}) {
    const next = { ...f, ...patch }
    setErr(null)
    try {
      await api.updatePointActivity(act.id, {
        name: next.naam, points: Number(next.punten), is_sport: next.sport,
        requires_description: next.omschrijving_verplicht, active: next.actief,
      })
      setSaved(true)
      setTimeout(() => setSaved(false), 1500)
      onSaved()
    } catch (e) {
      setErr(e.message)
    }
  }

  async function remove() {
    setConfirm(false)
    try {
      await api.deletePointActivity(act.id)
      onSaved()
    } catch (e) {
      setErr(e.message)
    }
  }

  return (
    <li className={`py-2 ${f.actief ? '' : 'opacity-60'}`}>
      <div className="flex gap-2 items-center">
        <input aria-label="Naam activiteit" value={f.naam} onChange={e => setF({ ...f, naam: e.target.value })} className={`${cell} flex-1 min-w-0`} />
        <input aria-label={`Punten ${act.naam}`} type="number" min={0} value={f.punten} onChange={e => setF({ ...f, punten: e.target.value })} className={`${cell} w-16`} />
      </div>
      <div className="flex flex-wrap gap-3 items-center mt-1.5 text-xs text-gray-600">
        <label className="flex items-center gap-1"><input type="checkbox" checked={f.sport} onChange={e => setF({ ...f, sport: e.target.checked })} className="accent-green-600" /> sport</label>
        <label className="flex items-center gap-1"><input type="checkbox" checked={f.omschrijving_verplicht} onChange={e => setF({ ...f, omschrijving_verplicht: e.target.checked })} className="accent-green-600" /> omschrijving verplicht</label>
        <label className="flex items-center gap-1"><input type="checkbox" checked={f.actief} onChange={e => setF({ ...f, actief: e.target.checked })} className="accent-green-600" /> aan</label>
        <span className="text-gray-400">{act.aantal_invoeren} invoer(en)</span>
        <span className="flex-1" />
        <Saved show={saved} />
        <button onClick={() => save()} className="text-green-700 font-medium">Opslaan</button>
        {act.aantal_invoeren === 0 && (
          <button onClick={() => setConfirm(true)} aria-label={`Verwijder ${act.naam}`} className="text-gray-400 hover:text-red-500"><Trash2 size={13} /></button>
        )}
      </div>
      {confirm && <div className="mt-1.5"><InlineConfirm text={`'${act.naam}' verwijderen?`} onConfirm={remove} onCancel={() => setConfirm(false)} /></div>}
      {err && <p className="text-xs text-red-600 mt-1">{err}</p>}
    </li>
  )
}

function MilestoneRow({ m, onSaved }) {
  const [f, setF] = useState({ punten: m.punten, beloning: m.beloning || '' })
  const [err, setErr] = useState(null)
  const [saved, setSaved] = useState(false)
  const [confirm, setConfirm] = useState(false)
  useEffect(() => setF({ punten: m.punten, beloning: m.beloning || '' }), [m])

  async function save() {
    setErr(null)
    try {
      await api.updateMilestone(m.id, { points: Number(f.punten), reward: f.beloning || null })
      setSaved(true)
      setTimeout(() => setSaved(false), 1500)
      onSaved()
    } catch (e) {
      setErr(e.message)
    }
  }

  async function remove() {
    setConfirm(false)
    await api.deleteMilestone(m.id)
    onSaved()
  }

  return (
    <li className="py-2">
      <div className="flex gap-2 items-center">
        <input aria-label="Mijlpaal punten" type="number" min={1} value={f.punten} disabled={m.ontgrendeld}
          onChange={e => setF({ ...f, punten: e.target.value })} className={`${cell} w-20 disabled:bg-gray-50`} />
        <input aria-label={`Beloning bij ${m.punten}`} placeholder="Beloning, bv. samen uit eten" value={f.beloning}
          onChange={e => setF({ ...f, beloning: e.target.value })} className={`${cell} flex-1 min-w-0`} />
      </div>
      <div className="flex items-center gap-3 mt-1 text-xs text-gray-500">
        <span>{m.ontgrendeld ? `Ontgrendeld${m.gedaan ? ', gedaan' : ''}` : 'Nog niet bereikt'}</span>
        <span className="flex-1" />
        <Saved show={saved} />
        <button onClick={save} className="text-green-700 font-medium">Opslaan</button>
        <button onClick={() => setConfirm(true)} aria-label={`Verwijder mijlpaal ${m.punten}`} className="text-gray-400 hover:text-red-500"><Trash2 size={13} /></button>
      </div>
      {confirm && <div className="mt-1.5"><InlineConfirm text={`Mijlpaal ${m.punten} verwijderen?`} onConfirm={remove} onCancel={() => setConfirm(false)} /></div>}
      {err && <p className="text-xs text-red-600 mt-1">{err}</p>}
    </li>
  )
}

export function PuntenInstellingen() {
  const [data, setData] = useState(null)
  const [rules, setRules] = useState(null)
  const [rulesMsg, setRulesMsg] = useState(null)
  const [newAct, setNewAct] = useState({ naam: '', punten: 10, sport: true, omschrijving_verplicht: false })
  const [newMs, setNewMs] = useState({ punten: '', beloning: '' })
  const [err, setErr] = useState(null)

  useEffect(() => { load(true) }, [])

  async function load(withRules = false) {
    const d = await api.getPointsOverview()
    setData(d)
    if (withRules) setRules(d.instellingen.regels)
  }

  async function saveRules() {
    setRulesMsg(null)
    try {
      const body = Object.fromEntries(RULES.map(([k]) => [k, Number(rules[k])]))
      const r = await api.updatePointRules(body)
      setRulesMsg({ ok: true, text: `Opgeslagen. Geldt vanaf de week van zondag ${r.geldig_vanaf}; eerdere weken houden hun oude regels.` })
      await load(true)
    } catch (e) {
      setRulesMsg({ ok: false, text: 'Controleer de getallen (sport-invoeren en weken minimaal 1).' + (e.message ? ` ${e.message}` : '') })
    }
  }

  async function addActivity() {
    setErr(null)
    try {
      await api.addPointActivity({ name: newAct.naam, points: Number(newAct.punten), is_sport: newAct.sport, requires_description: newAct.omschrijving_verplicht })
      setNewAct({ naam: '', punten: 10, sport: true, omschrijving_verplicht: false })
      await load()
    } catch (e) {
      setErr(e.message)
    }
  }

  async function addMilestone() {
    setErr(null)
    try {
      await api.addMilestone({ points: Number(newMs.punten), reward: newMs.beloning || null })
      setNewMs({ punten: '', beloning: '' })
      await load()
    } catch (e) {
      setErr(e.message)
    }
  }

  if (!data || !rules) return <div className="text-center py-8 text-gray-400">Laden...</div>

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <Link to="/punten" className="mt-4 inline-flex items-center gap-1 text-sm text-gray-500"><ArrowLeft size={14} /> Punten</Link>
      <h1 className="text-2xl font-bold text-gray-900 mt-2 mb-4">Puntinstellingen</h1>
      {err && <p className="text-sm text-red-600 mb-3">{err}</p>}

      <section className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4">
        <h2 className="font-semibold text-gray-900 text-sm">Activiteiten</h2>
        <p className="text-[11px] text-gray-500">Een nieuw bedrag geldt alleen voor nieuwe invoer. Een activiteit met invoer kun je uitzetten, niet verwijderen.</p>
        <ul className="divide-y divide-gray-100">
          {data.instellingen.activiteiten.map(a => <ActivityRow key={a.id} act={a} onSaved={() => load()} />)}
        </ul>
        <div className="border-t border-gray-100 pt-2 mt-1">
          <div className="flex gap-2">
            <input aria-label="Nieuwe activiteit" placeholder="Nieuwe activiteit" value={newAct.naam} onChange={e => setNewAct({ ...newAct, naam: e.target.value })} className={`${cell} flex-1 min-w-0`} />
            <input aria-label="Punten nieuwe activiteit" type="number" min={0} value={newAct.punten} onChange={e => setNewAct({ ...newAct, punten: e.target.value })} className={`${cell} w-16`} />
            <button onClick={addActivity} disabled={!newAct.naam.trim()} aria-label="Activiteit toevoegen" className="bg-green-600 text-white rounded-lg px-2 disabled:opacity-50"><Plus size={16} /></button>
          </div>
          <div className="flex gap-3 mt-1.5 text-xs text-gray-600">
            <label className="flex items-center gap-1"><input type="checkbox" checked={newAct.sport} onChange={e => setNewAct({ ...newAct, sport: e.target.checked })} className="accent-green-600" /> sport</label>
            <label className="flex items-center gap-1"><input type="checkbox" checked={newAct.omschrijving_verplicht} onChange={e => setNewAct({ ...newAct, omschrijving_verplicht: e.target.checked })} className="accent-green-600" /> omschrijving verplicht</label>
          </div>
        </div>
      </section>

      <section className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4">
        <h2 className="font-semibold text-gray-900 text-sm">Automatische punten en bonussen</h2>
        <p className="text-[11px] text-gray-500 mb-2">Wijzigingen gelden vanaf deze week. Eerdere weken houden de regels die toen golden.</p>
        <div className="space-y-2">
          {RULES.map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 text-sm text-gray-700">
              <span className="flex-1">{label}</span>
              <input type="number" min={0} aria-label={label} value={rules[k]} onChange={e => setRules({ ...rules, [k]: e.target.value })} className={`${cell} w-20`} />
            </label>
          ))}
        </div>
        <button onClick={saveRules} className="mt-3 w-full bg-green-600 text-white py-2 rounded-xl text-sm font-medium hover:bg-green-700 transition">Regels opslaan</button>
        {rulesMsg && <p className={`text-xs mt-2 ${rulesMsg.ok ? 'text-green-700' : 'text-red-600'}`} role="status">{rulesMsg.text}</p>}
      </section>

      <section className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm mb-4">
        <h2 className="font-semibold text-gray-900 text-sm">Mijlpalen en beloningen</h2>
        <p className="text-[11px] text-gray-500">Een bereikte mijlpaal blijft ontgrendeld, ook als het totaal later zakt.</p>
        <ul className="divide-y divide-gray-100">
          {data.mijlpalen.map(m => <MilestoneRow key={m.id} m={m} onSaved={() => load()} />)}
        </ul>
        <div className="flex gap-2 border-t border-gray-100 pt-2 mt-1">
          <input aria-label="Nieuwe mijlpaal punten" type="number" min={1} placeholder="Punten" value={newMs.punten} onChange={e => setNewMs({ ...newMs, punten: e.target.value })} className={`${cell} w-20`} />
          <input aria-label="Nieuwe beloning" placeholder="Beloning" value={newMs.beloning} onChange={e => setNewMs({ ...newMs, beloning: e.target.value })} className={`${cell} flex-1 min-w-0`} />
          <button onClick={addMilestone} disabled={!newMs.punten} aria-label="Mijlpaal toevoegen" className="bg-green-600 text-white rounded-lg px-2 disabled:opacity-50"><Plus size={16} /></button>
        </div>
      </section>
    </div>
  )
}
