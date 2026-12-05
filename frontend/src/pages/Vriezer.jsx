import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { Snowflake, X, Trash2, Pencil, Plus, History } from 'lucide-react'
import { InlineConfirm } from '../components/InlineConfirm'
import { FreezerPlanBlock } from '../components/FreezerPlanBlock'

const AMBER_THRESHOLD_DAYS = 14 // matches backend FREEZER_BOOST_WINDOW_DAYS
const PERSON_NAMES = { michael: 'Michael', rachel: 'Rachel' }
const UNITS = [
  { value: 'portie', label: 'porties' },
  { value: 'g', label: 'gram' },
  { value: 'ml', label: 'ml' },
  { value: 'stuk', label: 'stuks' },
]
const REASONS = { plan: 'volgens plan', uithalen: 'uitgehaald', handmatig: 'met de hand' }

function daysUntil(isoDate) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const target = new Date(`${isoDate}T00:00:00`)
  return Math.round((target - today) / 86400000)
}

function thtPillClasses(isoDate) {
  const days = daysUntil(isoDate)
  if (days < 0) return 'bg-red-50 text-red-600'
  if (days <= AMBER_THRESHOLD_DAYS) return 'bg-amber-50 text-amber-600'
  return 'bg-gray-100 text-gray-600'
}

function todayISO() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function fmt(n) {
  if (n == null) return ''
  return String(Math.round(n * 100) / 100).replace('.', ',')
}

function amount(n, unit) {
  if (unit === 'portie') return `${fmt(n)} ${n === 1 ? 'portie' : 'porties'}`
  if (unit === 'stuk') return `${fmt(n)} ${n === 1 ? 'stuk' : 'stuks'}`
  return `${fmt(n)} ${unit}`
}

function num(text) {
  if (text === '' || text == null) return null
  const n = Number(String(text).replace(',', '.'))
  return Number.isFinite(n) ? n : null
}

function emptyForm(kind = 'gerecht') {
  return {
    id: null, soort: kind, naam: '', recept_id: '', hoeveelheid: '', eenheid: kind === 'gerecht' ? 'portie' : 'g',
    kcal: '', eiwit: '', geschat: false, ingevroren_op: todayISO(), houdbaar_tot: '', automatisch: true, notitie: '',
  }
}

function formFromItem(i) {
  return {
    id: i.id, soort: i.soort, naam: i.naam, recept_id: i.recept_id ?? '', hoeveelheid: fmt(i.hoeveelheid),
    eenheid: i.eenheid, kcal: i.kcal_per_portie != null ? fmt(i.kcal_per_portie) : '',
    eiwit: i.eiwit_per_portie != null ? fmt(i.eiwit_per_portie) : '', geschat: i.geschat,
    ingevroren_op: i.ingevroren_op || '', houdbaar_tot: i.houdbaar_tot || '', automatisch: i.automatisch_gebruiken,
    notitie: i.notitie || '',
  }
}

export function Vriezer() {
  const me = getUser()
  const [stock, setStock] = useState({ gerechten: [], ingredienten: [] })
  const [history, setHistory] = useState([])
  const [loading, setLoading] = useState(true)
  const [recipes, setRecipes] = useState([])
  const [form, setForm] = useState(null)
  const [formError, setFormError] = useState(null)
  const [takeOut, setTakeOut] = useState(null) // { item, hoeveelheid }
  const [confirmDeleteId, setConfirmDeleteId] = useState(null)

  useEffect(() => { load() }, [])

  function load() {
    setLoading(true)
    return Promise.all([
      api.getFreezerStock().then(setStock),
      api.getFreezerHistory(30).then(h => setHistory(h.items || [])).catch(() => setHistory([])),
    ]).finally(() => setLoading(false))
  }

  function openForm(item, kind) {
    if (recipes.length === 0) api.getRecipes({ freezable: true }).then(setRecipes).catch(() => {})
    setFormError(null)
    setForm(item ? formFromItem(item) : emptyForm(kind))
  }

  function pickRecipe(id) {
    const r = recipes.find(x => String(x.id) === String(id))
    setForm(f => ({
      ...f, recept_id: id,
      naam: r && !f.naam ? r.name : f.naam,
      kcal: r && f.kcal === '' && r.kcal_per_portion != null ? fmt(r.kcal_per_portion) : f.kcal,
      eiwit: r && f.eiwit === '' && r.protein_per_portion != null ? fmt(r.protein_per_portion) : f.eiwit,
    }))
  }

  async function submitForm() {
    const body = {
      soort: form.soort, naam: form.naam.trim(), hoeveelheid: num(form.hoeveelheid), eenheid: form.eenheid,
      kcal_per_portie: num(form.kcal), eiwit_per_portie: num(form.eiwit), geschat: form.geschat,
      ingevroren_op: form.ingevroren_op || null, houdbaar_tot: form.houdbaar_tot || null,
      automatisch_gebruiken: form.automatisch, notitie: form.notitie,
      recept_id: form.soort === 'gerecht' && form.recept_id ? Number(form.recept_id) : null,
    }
    if (!form.id) body.toegevoegd_door = me
    try {
      if (form.id) await api.updateFreezerStock(form.id, body)
      else await api.addFreezerStock(body)
      setForm(null)
      load()
    } catch (e) {
      setFormError(e.message)
    }
  }

  async function submitTakeOut() {
    const n = num(takeOut.hoeveelheid)
    if (!n || n <= 0) return
    await api.takeOutFreezerStock(takeOut.item.id, n, me)
    setTakeOut(null)
    load()
  }

  async function deleteItem(item) {
    setConfirmDeleteId(null)
    await api.deleteFreezerStock(item.id)
    load()
  }

  function ItemCard({ item }) {
    const ingredient = item.soort === 'ingredient'
    return (
      <div className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm" data-testid={`vriezer-item-${item.id}`}>
        <div className="flex items-center justify-between gap-2">
          {item.recept_id && !item.recept_gearchiveerd ? (
            <Link to={`/recipes/${item.recept_id}`} className="text-sm font-medium text-gray-900 hover:text-sky-600 min-w-0 truncate">
              {item.naam}
            </Link>
          ) : <span className="text-sm font-medium text-gray-900 min-w-0 truncate">{item.naam}</span>}
          <div className="flex gap-1 shrink-0">
            <button onClick={() => openForm(item)} className="p-1 text-gray-400 hover:text-gray-600" aria-label="Bewerken">
              <Pencil size={12} />
            </button>
            <button onClick={() => setConfirmDeleteId(item.id)} className="p-1 text-gray-400 hover:text-red-500" aria-label="Verwijderen">
              <Trash2 size={12} />
            </button>
          </div>
        </div>
        <div className="flex items-center gap-2 mt-1.5 flex-wrap">
          <span className="text-xs text-gray-700">{amount(item.hoeveelheid, item.eenheid)}</span>
          {item.gereserveerd > 0 && (
            <span className="text-xs text-gray-500">({fmt(item.gereserveerd)} gereserveerd, {fmt(item.vrij)} vrij)</span>
          )}
          <span className={`text-xs px-2 py-0.5 rounded-full ${thtPillClasses(item.houdbaar_tot)}`}>
            THT {new Date(`${item.houdbaar_tot}T12:00:00`).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })}
          </span>
          {item.kcal_per_portie != null && (
            <span className="text-xs text-gray-400">
              {item.geschat ? 'ca. ' : ''}{fmt(item.kcal_per_portie)} kcal{item.eenheid === 'portie' ? '/portie' : ''}
            </span>
          )}
          {ingredient && !item.automatisch_gebruiken && (
            <span className="text-xs text-gray-400">niet automatisch</span>
          )}
          <button onClick={() => setTakeOut({ item, hoeveelheid: item.eenheid === 'portie' ? '1' : '' })}
            className="text-xs text-sky-600 hover:text-sky-700 font-medium ml-auto">
            Uithalen...
          </button>
        </div>
        {item.reserveringen.length > 0 && (
          <ul className="mt-1.5 space-y-0.5">
            {item.reserveringen.map((r, i) => (
              <li key={i} className="text-xs text-sky-700">
                Gereserveerd voor {r.moment}
                {r.persoon ? ` (${PERSON_NAMES[r.persoon]})` : ''}
                {ingredient && r.recept ? `, ${r.recept}` : ''}
                {item.eenheid !== 'portie' || r.hoeveelheid !== 1 ? `: ${amount(r.hoeveelheid, item.eenheid)}` : ''}
                {r.tekort > 0 && <span className="text-red-600"> (tekort {fmt(r.tekort)})</span>}
              </li>
            ))}
          </ul>
        )}
        {item.notitie && <p className="text-xs text-gray-400 mt-1">{item.notitie}</p>}
        {confirmDeleteId === item.id && (
          <div className="mt-2">
            <InlineConfirm text={`"${item.naam}" uit de vriezer verwijderen?${item.gereserveerd > 0 ? ' Het staat nog in de planning.' : ''}`}
              onConfirm={() => deleteItem(item)} onCancel={() => setConfirmDeleteId(null)} />
          </div>
        )}
      </div>
    )
  }

  const section = (title, items, kind, empty) => (
    <section className="mb-6" data-testid={`vriezer-${kind}`}>
      <div className="flex items-center justify-between mb-2">
        <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">{title}</h2>
        <button onClick={() => openForm(null, kind)} className="text-xs text-sky-600 font-medium flex items-center gap-1">
          <Plus size={12} /> Toevoegen
        </button>
      </div>
      {items.length === 0
        ? <div className="text-sm text-gray-400 italic">{empty}</div>
        : <div className="space-y-2">{items.map(i => <ItemCard key={i.id} item={i} />)}</div>}
    </section>
  )

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-4 mb-6">
        <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
          <Snowflake size={22} className="text-sky-600" /> Vriezer
        </h1>
        <button
          onClick={() => openForm(null, 'gerecht')}
          className="flex items-center gap-1.5 bg-sky-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-sky-700 transition"
        >
          <Plus size={14} /> Voeg toe
        </button>
      </div>

      {loading && stock.gerechten.length === 0 && stock.ingredienten.length === 0 ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : (
        <>
          {section('Gerechten', stock.gerechten, 'gerecht', 'Geen gerechten in de vriezer')}
          {section('Losse ingrediënten', stock.ingredienten, 'ingredient', 'Geen losse ingrediënten')}
        </>
      )}

      {history.length > 0 && (
        <section className="mb-6" data-testid="vriezer-geschiedenis">
          <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide mb-2 flex items-center gap-1.5">
            <History size={14} /> Uit de vriezer gehaald
          </h2>
          <ul className="bg-white border border-gray-100 rounded-xl divide-y divide-gray-50">
            {history.map(h => (
              <li key={h.id} className="px-3 py-2 text-xs text-gray-600 flex justify-between gap-2">
                <span className="min-w-0 truncate">
                  <span className="font-medium text-gray-800">{h.naam}</span>
                  {' '}{amount(h.hoeveelheid, h.eenheid)}
                  {h.persoon ? `, ${PERSON_NAMES[h.persoon]}` : ''}
                </span>
                <span className="text-gray-400 shrink-0">{h.moment || h.datum} · {REASONS[h.reden] || h.reden}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <FreezerPlanBlock />

      {form && (
        <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[90vh] overflow-y-auto" data-testid="vriezer-form">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">{form.id ? 'Bewerken' : 'In de vriezer'}</h3>
              <button onClick={() => setForm(null)} aria-label="Sluiten"><X size={20} className="text-gray-500" /></button>
            </div>
            <div className="space-y-3">
              {!form.id && (
                <div className="flex gap-2">
                  {[['gerecht', 'Gerecht'], ['ingredient', 'Los ingrediënt']].map(([k, label]) => (
                    <button key={k} type="button" aria-pressed={form.soort === k}
                      onClick={() => setForm(f => ({ ...f, soort: k, eenheid: k === 'gerecht' ? 'portie' : 'g' }))}
                      className={`flex-1 text-sm py-2 rounded-lg border ${form.soort === k ? 'bg-sky-600 text-white border-sky-600' : 'border-gray-200 text-gray-600'}`}>
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {form.soort === 'gerecht' && (
                <label className="block text-sm text-gray-700">
                  Recept (mag leeg)
                  <select value={form.recept_id} onChange={e => pickRecipe(e.target.value)} aria-label="Recept"
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm">
                    <option value="">Geen recept</option>
                    {recipes.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
                  </select>
                </label>
              )}
              <label className="block text-sm text-gray-700">
                Naam
                <input value={form.naam} onChange={e => setForm(f => ({ ...f, naam: e.target.value }))} aria-label="Naam"
                  placeholder={form.soort === 'gerecht' ? 'Bijv. bami' : 'Bijv. spinazie'}
                  className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="block text-sm text-gray-700">
                  Hoeveelheid
                  <input value={form.hoeveelheid} inputMode="decimal" aria-label="Hoeveelheid"
                    onChange={e => setForm(f => ({ ...f, hoeveelheid: e.target.value }))}
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
                </label>
                <label className="block text-sm text-gray-700">
                  Eenheid
                  <select value={form.eenheid} onChange={e => setForm(f => ({ ...f, eenheid: e.target.value }))} aria-label="Eenheid"
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm">
                    {UNITS.map(u => <option key={u.value} value={u.value}>{u.label}</option>)}
                  </select>
                </label>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <label className="block text-sm text-gray-700">
                  Kcal per portie
                  <input value={form.kcal} inputMode="decimal" aria-label="Kcal per portie"
                    onChange={e => setForm(f => ({ ...f, kcal: e.target.value }))}
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
                </label>
                <label className="block text-sm text-gray-700">
                  Eiwit per portie (g)
                  <input value={form.eiwit} inputMode="decimal" aria-label="Eiwit per portie"
                    onChange={e => setForm(f => ({ ...f, eiwit: e.target.value }))}
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
                </label>
              </div>
              <label className="flex items-center gap-2 text-sm text-gray-700">
                <input type="checkbox" checked={form.geschat} onChange={e => setForm(f => ({ ...f, geschat: e.target.checked }))} className="accent-sky-600" />
                Kcal en eiwit zijn geschat
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="block text-sm text-gray-700">
                  Ingevroren op
                  <input type="date" value={form.ingevroren_op} aria-label="Ingevroren op"
                    onChange={e => setForm(f => ({ ...f, ingevroren_op: e.target.value }))}
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
                </label>
                <label className="block text-sm text-gray-700">
                  THT (leeg = automatisch)
                  <input type="date" value={form.houdbaar_tot} aria-label="THT"
                    onChange={e => setForm(f => ({ ...f, houdbaar_tot: e.target.value }))}
                    className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
                </label>
              </div>
              {form.soort === 'ingredient' && (
                <label className="flex items-center gap-2 text-sm text-gray-700">
                  <input type="checkbox" checked={form.automatisch} onChange={e => setForm(f => ({ ...f, automatisch: e.target.checked }))} className="accent-sky-600" />
                  Automatisch gebruiken in recepten (minder op de boodschappenlijst)
                </label>
              )}
              <label className="block text-sm text-gray-700">
                Notitie
                <input value={form.notitie} onChange={e => setForm(f => ({ ...f, notitie: e.target.value }))} aria-label="Notitie"
                  className="mt-1 w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm" />
              </label>
              {formError && <p className="text-sm text-red-600">{formError}</p>}
              <button onClick={submitForm} disabled={!form.naam.trim() || num(form.hoeveelheid) == null}
                className="w-full bg-sky-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-sky-700 disabled:opacity-50 transition">
                Opslaan
              </button>
            </div>
          </div>
        </div>
      )}

      {takeOut && (
        <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">{takeOut.item.naam} uithalen</h3>
              <button onClick={() => setTakeOut(null)} aria-label="Sluiten"><X size={20} className="text-gray-500" /></button>
            </div>
            <p className="text-xs text-gray-500 mb-2">
              Wat in de planning staat, gaat na die dag vanzelf van de voorraad af. Dit is voor iets extra's.
            </p>
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Hoeveel ({UNITS.find(u => u.value === takeOut.item.eenheid)?.label})
            </label>
            <input
              inputMode="decimal" aria-label="Hoeveel uithalen"
              value={takeOut.hoeveelheid}
              onChange={e => setTakeOut(c => ({ ...c, hoeveelheid: e.target.value }))}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm mb-3 focus:outline-none focus:ring-2 focus:ring-sky-500"
              autoFocus
            />
            <button
              onClick={submitTakeOut}
              disabled={!num(takeOut.hoeveelheid)}
              className="w-full bg-sky-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-sky-700 disabled:opacity-50 transition"
            >
              Bevestigen
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
