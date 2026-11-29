import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { InlineConfirm } from '../components/InlineConfirm'
import { ArrowLeft, ChevronDown, ChevronUp, ExternalLink, Link2, Search, X } from 'lucide-react'

// Ingredient catalog: one item per unique ingredient name, with its
// department, "usually at home" and the AH product used by the "Naar AH" button.

const FILTERS = [
  ['alle', 'Alle'],
  ['zonder-afdeling', 'Zonder afdeling'],
  ['zonder-ah', 'Zonder AH-koppeling'],
  ['gok', 'Afdeling is een gok'],
  ['in-huis', 'Meestal in huis'],
]

const cell = 'border border-gray-200 rounded-lg px-2 py-2 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-green-500'

function matches(item, filter, q) {
  if (filter === 'zonder-afdeling' && item.afdeling_id != null) return false
  if (filter === 'zonder-ah' && item.ah_id != null) return false
  if (filter === 'gok' && !item.afdeling_is_gok) return false
  if (filter === 'in-huis' && !item.meestal_in_huis) return false
  if (!q) return true
  const hay = [item.naam, item.ah_naam || '', ...item.andere_namen.map(a => a.naam)].join(' ').toLowerCase()
  return hay.includes(q)
}

function numOrNull(v) {
  if (v === '' || v == null) return null
  const n = Number(String(v).replace(',', '.'))
  return Number.isFinite(n) ? n : NaN
}

function ItemEditor({ item, afdelingen, eenheden, allNames, onData }) {
  const [ah, setAh] = useState({})
  const [alias, setAlias] = useState('')
  const [err, setErr] = useState('')
  const [saved, setSaved] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)

  useEffect(() => {
    setAh({
      ah_id: item.ah_id ?? '', ah_naam: item.ah_naam ?? '', ah_hoeveelheid: item.ah_hoeveelheid ?? '',
      ah_eenheid: item.ah_eenheid ?? 'g', ah_prijs: item.ah_prijs ?? '',
    })
  }, [item])

  async function run(call, msg = 'Opgeslagen') {
    setErr('')
    try {
      onData(await call())
      setSaved(msg)
      setTimeout(() => setSaved(''), 1500)
      return true
    } catch (e) {
      setErr(e.message)
      return false
    }
  }

  function saveAh(e) {
    e.preventDefault()
    const id = numOrNull(ah.ah_id)
    const amount = numOrNull(ah.ah_hoeveelheid)
    const price = numOrNull(ah.ah_prijs)
    if ([id, amount, price].some(Number.isNaN)) { setErr('Vul bij ID, hoeveelheid en prijs alleen getallen in'); return }
    if (id == null) { setErr('Vul een AH-product-ID in (het getal uit de productlink, zonder "wi")'); return }
    run(() => api.updateCatalogItem(item.id, {
      ah_id: Math.round(id), ah_naam: ah.ah_naam || null, ah_hoeveelheid: amount,
      ah_eenheid: amount == null ? null : ah.ah_eenheid, ah_prijs: price,
    }))
  }

  const clearAh = () => run(() => api.updateCatalogItem(item.id, {
    ah_id: null, ah_naam: null, ah_hoeveelheid: null, ah_eenheid: null, ah_prijs: null,
  }), 'AH-koppeling weggehaald')

  async function link(e) {
    e.preventDefault()
    if (!alias.trim()) return
    if (await run(() => api.addCatalogName(item.id, alias.trim()), 'Gekoppeld')) setAlias('')
  }

  return (
    <div className="px-3 pb-3 pt-1 space-y-3 bg-gray-50 border-t border-gray-100 text-sm">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <label className="flex flex-col text-xs text-gray-500">Afdeling
          <select value={item.afdeling_id ?? ''} className={cell}
            onChange={e => run(() => api.updateCatalogItem(item.id, { afdeling_id: e.target.value ? Number(e.target.value) : null }))}>
            <option value="">(geen afdeling)</option>
            {afdelingen.map(d => <option key={d.id} value={d.id}>{d.naam}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm text-gray-700 sm:mt-5">
          <input type="checkbox" className="w-5 h-5 accent-green-600" checked={item.meestal_in_huis}
            onChange={e => run(() => api.updateCatalogItem(item.id, { meestal_in_huis: e.target.checked }))} />
          Meestal in huis
        </label>
      </div>

      <form onSubmit={saveAh} className="space-y-2">
        <div className="text-xs font-semibold uppercase tracking-wide text-gray-500">AH-product</div>
        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col text-xs text-gray-500">Product-ID
            <input inputMode="numeric" value={ah.ah_id ?? ''} onChange={e => setAh(a => ({ ...a, ah_id: e.target.value }))}
              placeholder="531825" className={cell} />
          </label>
          <label className="flex flex-col text-xs text-gray-500">Prijs (€, optioneel)
            <input inputMode="decimal" value={ah.ah_prijs ?? ''} onChange={e => setAh(a => ({ ...a, ah_prijs: e.target.value }))}
              placeholder="9,99" className={cell} />
          </label>
        </div>
        <label className="flex flex-col text-xs text-gray-500">Productnaam
          <input value={ah.ah_naam ?? ''} onChange={e => setAh(a => ({ ...a, ah_naam: e.target.value }))}
            placeholder="AH Scharrel kipfilet" className={cell} />
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col text-xs text-gray-500">Per verpakking
            <input inputMode="decimal" value={ah.ah_hoeveelheid ?? ''} onChange={e => setAh(a => ({ ...a, ah_hoeveelheid: e.target.value }))}
              placeholder="800 (of 1 bij per stuk)" className={cell} />
          </label>
          <label className="flex flex-col text-xs text-gray-500">Eenheid
            <select value={ah.ah_eenheid ?? 'g'} onChange={e => setAh(a => ({ ...a, ah_eenheid: e.target.value }))} className={cell}>
              {eenheden.map(u => <option key={u} value={u}>{u}</option>)}
            </select>
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" className="bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium">AH-koppeling opslaan</button>
          {item.ah_id != null && (
            <>
              <button type="button" onClick={clearAh} className="px-3 py-2 rounded-lg text-sm border border-gray-200 bg-white">Koppeling weghalen</button>
              <a href={`https://www.ah.nl/producten/product/wi${item.ah_id}`} target="_blank" rel="noopener noreferrer"
                className="flex items-center gap-1 text-xs underline text-gray-500"><ExternalLink size={12} /> Bekijk op ah.nl</a>
            </>
          )}
        </div>
        {item.ah_prijs_bijgewerkt && <p className="text-xs text-gray-400">Prijs bijgewerkt op {item.ah_prijs_bijgewerkt.slice(0, 10)}</p>}
      </form>

      <div>
        <div className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">Andere namen voor hetzelfde</div>
        {item.andere_namen.length === 0 && <p className="text-xs text-gray-400 mb-1">Nog geen.</p>}
        <div className="flex flex-wrap gap-1 mb-2">
          {item.andere_namen.map(a => (
            <span key={a.sleutel} className="flex items-center gap-1 bg-white border border-gray-200 rounded-full pl-2 pr-1 py-0.5 text-xs">
              {a.naam}
              <button onClick={() => run(() => api.removeCatalogName(item.id, a.sleutel), 'Ontkoppeld')} aria-label={`${a.naam} ontkoppelen`}
                className="p-0.5 text-gray-400 hover:text-red-600"><X size={12} /></button>
            </span>
          ))}
        </div>
        <form onSubmit={link} className="flex gap-2">
          <input value={alias} onChange={e => setAlias(e.target.value)} list="catalogus-namen" placeholder="bijv. scharrel kipfilet"
            aria-label="Andere naam koppelen" className={`${cell} flex-1 min-w-0`} />
          <button type="submit" disabled={!alias.trim()} className="flex items-center gap-1 border border-gray-200 bg-white rounded-lg px-3 text-sm disabled:opacity-50">
            <Link2 size={14} /> Koppel
          </button>
        </form>
        <p className="text-xs text-gray-400 mt-1">
          Bestaat die naam al als eigen item, dan gaan ze samen: op de boodschappenlijst worden ze één regel.
        </p>
        <datalist id="catalogus-namen">
          {allNames.filter(n => n !== item.naam).map(n => <option key={n} value={n} />)}
        </datalist>
      </div>

      {item.in_recepten === 0 && (
        confirmDelete ? (
          <InlineConfirm text={`'${item.naam}' uit de catalogus verwijderen?`} onCancel={() => setConfirmDelete(false)}
            onConfirm={() => { setConfirmDelete(false); run(() => api.deleteCatalogItem(item.id), 'Verwijderd') }} />
        ) : (
          <button onClick={() => setConfirmDelete(true)} className="text-xs underline text-red-600">Verwijderen (komt in geen recept voor)</button>
        )
      )}
      {err && <p className="text-xs text-red-600" role="alert">{err}</p>}
      {saved && <p className="text-xs text-green-700" role="status">{saved}</p>}
    </div>
  )
}

export function Catalogus() {
  const [params, setParams] = useSearchParams()
  const filter = params.get('filter') || 'alle'
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(null)

  useEffect(() => {
    api.getCatalog().then(setData).catch(e => setError(e.message))
  }, [])

  const items = useMemo(() => (data ? data.items.filter(i => matches(i, filter, q.trim().toLowerCase())) : []), [data, filter, q])
  const allNames = useMemo(() => (data ? data.items.map(i => i.naam) : []), [data])
  const counts = useMemo(() => {
    if (!data) return {}
    return Object.fromEntries(FILTERS.map(([k]) => [k, data.items.filter(i => matches(i, k, '')).length]))
  }, [data])

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <Link to="/boodschappen" className="flex items-center gap-1 text-sm text-gray-500 mt-2"><ArrowLeft size={16} /> Boodschappen</Link>
      <h1 className="text-2xl font-bold text-gray-900 mt-2 mb-1">Catalogus</h1>
      <p className="text-sm text-gray-500 mb-3">
        Elk ingrediënt één keer, met afdeling, "meestal in huis" en het AH-product. Een afdeling met "gok" is automatisch
        geraden. Claude kan dit ook invullen via <Link to="/importeren/catalogus" className="underline">Importeren</Link>.
      </p>
      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3">{error}</div>}

      <div className="relative mb-2">
        <Search size={16} className="absolute left-3 top-3 text-gray-400" />
        <input value={q} onChange={e => setQ(e.target.value)} placeholder="Zoeken" aria-label="Zoeken in catalogus"
          className="w-full border border-gray-200 rounded-xl pl-9 pr-3 py-2.5 text-base focus:outline-none focus:ring-2 focus:ring-green-500" />
      </div>
      <div className="flex gap-2 mb-3 overflow-x-auto pb-1">
        {FILTERS.map(([k, label]) => (
          <button key={k} onClick={() => setParams(k === 'alle' ? {} : { filter: k })}
            className={`shrink-0 px-3 py-1.5 rounded-full text-sm border ${k === filter ? 'bg-green-600 border-green-600 text-white' : 'border-gray-200 text-gray-600 bg-white'}`}>
            {label}{counts[k] != null ? ` (${counts[k]})` : ''}
          </button>
        ))}
      </div>

      {!data ? <div className="text-center py-8 text-gray-400">Laden...</div> : (
        <>
          {items.length === 0 && <p className="text-sm text-gray-400">Niets gevonden.</p>}
          <ul className="rounded-xl border border-gray-100 shadow-sm overflow-hidden bg-white">
            {items.map(item => (
              <li key={item.id} className="border-b border-gray-100 last:border-0">
                <button onClick={() => setOpen(o => (o === item.id ? null : item.id))} aria-expanded={open === item.id}
                  className="w-full flex items-center gap-2 px-3 py-3 text-left min-h-[52px]">
                  <span className="flex-1 min-w-0">
                    <span className="block text-gray-900 truncate">{item.naam}</span>
                    <span className="block text-xs text-gray-500 truncate">
                      {item.afdeling ? item.afdeling : <span className="text-red-600">geen afdeling</span>}
                      {item.afdeling_is_gok && <span className="ml-1 text-amber-700">(gok)</span>}
                      {item.andere_namen.length > 0 && ` · ook: ${item.andere_namen.map(a => a.naam).join(', ')}`}
                    </span>
                  </span>
                  {item.meestal_in_huis && <span className="shrink-0 text-[10px] bg-amber-100 text-amber-800 rounded px-1.5 py-0.5">in huis</span>}
                  <span className={`shrink-0 text-[10px] rounded px-1.5 py-0.5 ${item.ah_id ? 'bg-sky-100 text-sky-800' : 'bg-gray-100 text-gray-400'}`}>
                    {item.ah_id ? 'AH' : 'geen AH'}
                  </span>
                  {open === item.id ? <ChevronUp size={16} className="text-gray-400" /> : <ChevronDown size={16} className="text-gray-400" />}
                </button>
                {open === item.id && (
                  <ItemEditor item={item} afdelingen={data.afdelingen} eenheden={data.ah_eenheden} allNames={allNames}
                    onData={(d) => { setData(d); if (!d.items.some(i => i.id === item.id)) setOpen(null) }} />
                )}
              </li>
            ))}
          </ul>
          <Link to="/boodschappen/instellingen" className="inline-block mt-4 text-sm underline text-gray-500">Afdelingen bewerken</Link>
        </>
      )}
    </div>
  )
}
