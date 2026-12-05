import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { copyText } from '../lib/clipboard'
import { InlineConfirm } from '../components/InlineConfirm'
import { addDays, euro, fmtDate, groupLines, isWeek, listAsText, onList } from '../lib/shopping'
import {
  Check, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Copy, ExternalLink, Home, Loader2, Pencil, Plus,
  RefreshCw, RotateCcw, ShoppingBasket, Snowflake, Tags, Trash2, X,
} from 'lucide-react'

// The shopping list for one period, stored on the server so Michael and
// Rachel see the same list and ticks on their own phones. Ticking sends
// "set ticked = yes/no"; whoever changes it last wins. The page reloads when
// it is opened, when the phone comes back to it, and with the refresh button.
// No confirm()/alert(): Claude in Chrome gets stuck on those.

function Tick({ on }) {
  return (
    <span className={`shrink-0 w-7 h-7 rounded-full border-2 flex items-center justify-center transition
      ${on ? 'bg-green-600 border-green-600 text-white' : 'border-gray-300 bg-white'}`}>
      {on && <Check size={18} strokeWidth={3} />}
    </span>
  )
}

// Number with unit like the server's fmt_quantity: 1250 g -> "1,25 kg".
function fmtQty(n, unit) {
  if (n == null) return ''
  let v = n
  let u = unit || ''
  if ((u === 'g' || u === 'ml') && v >= 1000) { v /= 1000; u = u === 'g' ? 'kg' : 'l' }
  const num = Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100).replace('.', ',')
  return `${num} ${u}`.trim()
}

const unitLabel = (unit) => (unit ? unit : 'stuks')

function parseNum(text) {
  const t = String(text ?? '').trim().replace(',', '.')
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) && n >= 0 ? n : NaN
}

// Inline editor: "Nodig" (quantity to buy instead of the computed one) and
// "Al in huis" (amount already at home). Effective = nodig minus in huis.
function QuantityEditor({ line, onSave, onReset, onClose }) {
  const [need, setNeed] = useState(String(line.aangepast ?? line.berekend_aantal ?? '').replace('.', ','))
  const [home, setHome] = useState(line.in_huis != null ? String(line.in_huis).replace('.', ',') : '')
  const [err, setErr] = useState('')
  const u = unitLabel(line.eenheid)

  function save(e) {
    e.preventDefault()
    const n = parseNum(need)
    const h = parseNum(home)
    if (Number.isNaN(n) || Number.isNaN(h)) { setErr('Vul een getal van 0 of meer in'); return }
    // Same as the computed quantity: no manual "nodig", so plan changes still come through.
    const aangepast = n == null || n === line.berekend_aantal ? null : n
    onSave(line, { aangepast, in_huis: h || null })
    onClose()
  }

  const field = 'w-full border border-gray-200 rounded-lg px-2 py-2 text-base focus:outline-none focus:ring-2 focus:ring-green-500'
  return (
    <form onSubmit={save} className="px-3 pb-3 pt-1 bg-gray-50 border-t border-gray-100" aria-label={`${line.naam} aanpassen`}>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-xs text-gray-600 flex flex-col gap-1">Nodig ({u})
          <input inputMode="decimal" value={need} onChange={e => setNeed(e.target.value)} className={field} />
        </label>
        <label className="text-xs text-gray-600 flex flex-col gap-1">Al in huis ({u})
          <input inputMode="decimal" value={home} onChange={e => setHome(e.target.value)} placeholder="0" className={field} />
        </label>
      </div>
      <p className="text-xs text-gray-400 mt-1">Berekend: {line.berekend || fmtQty(line.berekend_aantal, line.eenheid)}</p>
      {err && <p className="text-xs text-red-600 mt-1">{err}</p>}
      <div className="flex gap-2 mt-2">
        <button type="submit" className="bg-green-600 text-white px-4 py-2 rounded-lg text-sm font-medium">Opslaan</button>
        {(line.aangepast != null || line.in_huis != null) && (
          <button type="button" onClick={() => { onReset(line); onClose() }}
            className="border border-gray-200 bg-white px-3 py-2 rounded-lg text-sm text-gray-700">Terugzetten</button>
        )}
        <button type="button" onClick={onClose} className="px-3 py-2 text-sm text-gray-500 underline">Annuleren</button>
      </div>
    </form>
  )
}

function Line({ line, onToggle, onDelete, onBackHome, onSaveQty, onResetQty }) {
  const [confirm, setConfirm] = useState(false)
  const [editing, setEditing] = useState(false)
  const notes = []
  if (line.aangepast != null) notes.push(`aangepast, berekend ${line.berekend}`)
  if (line.in_huis != null) notes.push(`${fmtQty(line.in_huis, line.eenheid)} al in huis`)
  return (
    <li className={`border-b border-gray-100 last:border-0 ${line.afgevinkt ? 'bg-gray-50' : 'bg-white'}`}>
      <div className="flex items-stretch">
        <button
          type="button"
          onClick={() => onToggle(line)}
          aria-pressed={line.afgevinkt}
          data-line-id={line.id}
          className="flex-1 min-w-0 flex items-center gap-3 px-3 py-3 min-h-[56px] text-left active:bg-green-50"
        >
          <Tick on={line.afgevinkt} />
          <span className="min-w-0">
            <span className={`block text-base leading-snug ${line.afgevinkt ? 'text-gray-400 line-through' : 'text-gray-900'}`}>
              {line.gedekt
                ? <span className="font-semibold text-sky-700">gedekt </span>
                : line.hoeveelheid && <span className="font-semibold">{line.hoeveelheid} </span>}
              {line.naam}
            </span>
            {line.uit_vriezer_tekst && (
              <span className="flex items-center gap-1 text-xs text-sky-700"><Snowflake size={12} />{line.uit_vriezer_tekst}</span>
            )}
            {notes.length > 0 && <span className="block text-xs text-gray-500">{notes.join(' · ')}</span>}
            {line.recepten.length > 0 && (
              <span className="block text-xs text-gray-400 truncate">{line.recepten.join(', ')}</span>
            )}
            {line.soort === 'handmatig' && <span className="block text-xs text-gray-400">zelf toegevoegd</span>}
          </span>
        </button>
        {line.bewerkbaar && (
          <button type="button" onClick={() => setEditing(o => !o)} aria-expanded={editing}
            aria-label={`${line.naam} hoeveelheid aanpassen`} className="px-3 text-gray-400 hover:text-gray-700">
            <Pencil size={18} />
          </button>
        )}
        {line.meestal_in_huis && line.nodig && (
          <button type="button" onClick={() => onBackHome(line)} aria-label={`${line.naam} terug naar meestal in huis`}
            className="px-3 text-gray-400 hover:text-gray-600" title="Toch in huis">
            <Home size={18} />
          </button>
        )}
        {line.soort === 'handmatig' && (
          <button type="button" onClick={() => setConfirm(true)} aria-label={`${line.naam} verwijderen`}
            className="px-3 text-gray-400 hover:text-red-600">
            <Trash2 size={18} />
          </button>
        )}
      </div>
      {line.berekend_gewijzigd && (
        <div className="mx-3 mb-2 flex items-center gap-2 rounded-lg bg-amber-50 border border-amber-200 px-2 py-1.5">
          <span className="flex-1 text-xs text-amber-900">{line.berekend_gewijzigd.tekst}</span>
          <button type="button" onClick={() => onResetQty(line)}
            className="shrink-0 border border-amber-300 bg-white text-amber-900 rounded-lg px-2 py-1 text-xs font-medium">
            Terugzetten
          </button>
        </div>
      )}
      {editing && <QuantityEditor line={line} onSave={onSaveQty} onReset={onResetQty} onClose={() => setEditing(false)} />}
      {confirm && (
        <div className="px-3 pb-2">
          <InlineConfirm text={`'${line.naam}' van de lijst halen?`} onConfirm={() => { setConfirm(false); onDelete(line) }}
            onCancel={() => setConfirm(false)} />
        </div>
      )}
    </li>
  )
}

function HomeLine({ line, onToggle, onNeeded }) {
  return (
    <li className="flex items-center gap-2 px-3 py-2 border-b border-amber-100 last:border-0 min-h-[56px]">
      <button type="button" onClick={() => onToggle(line)} aria-pressed={line.afgevinkt}
        className="flex-1 min-w-0 flex items-center gap-3 text-left py-1">
        <Tick on={line.afgevinkt} />
        <span className="min-w-0">
          <span className={`block text-base ${line.afgevinkt ? 'text-gray-400 line-through' : 'text-gray-900'}`}>
            {line.hoeveelheid && <span className="font-semibold">{line.hoeveelheid} </span>}{line.naam}
          </span>
          <span className="block text-xs text-gray-400">{line.afgevinkt ? 'in huis' : 'tik als het in huis is'}</span>
        </span>
      </button>
      <button type="button" onClick={() => onNeeded(line)}
        className="shrink-0 flex items-center gap-1 border border-amber-300 bg-white text-amber-800 rounded-lg px-3 py-2 text-sm font-medium">
        <Plus size={14} /> Op de lijst
      </button>
    </li>
  )
}

function AhSheet({ ah, onClose }) {
  return (
    <div className="fixed inset-0 bg-black/40 z-[60] flex items-end sm:items-center" role="dialog" aria-label="Naar AH">
      <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl sm:rounded-2xl p-4 max-h-[85vh] flex flex-col">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold text-gray-900">Naar je AH-lijst</h2>
          <button onClick={onClose} aria-label="Sluiten"><X size={22} className="text-gray-500" /></button>
        </div>
        <div className="overflow-y-auto flex-1 text-sm">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">
            Gaat mee ({ah.meegaan.length})
          </h3>
          {ah.meegaan.length === 0 ? (
            <p className="text-gray-400 mb-3">Niets: geen open regels met een AH-koppeling.</p>
          ) : (
            <ul id="ah-meegaan" className="mb-3 divide-y divide-gray-100">
              {ah.meegaan.map(i => (
                <li key={`${i.catalogus_id}-${i.ah_id}`} className="py-2 flex gap-2">
                  <span className="font-semibold w-8 shrink-0">{i.verpakkingen}×</span>
                  <span className="flex-1 min-w-0">
                    <span className="block text-gray-900">{i.ah_naam || i.naam}{i.verpakking && <span className="text-gray-400"> ({i.verpakking})</span>}</span>
                    <span className="block text-xs text-gray-500">
                      voor {i.naam}{i.nodig ? `: ${i.nodig}` : ''}
                      {!i.aantal_zeker && ' · aantal geschat, eenheid past niet bij de verpakking'}
                    </span>
                  </span>
                  <span className="shrink-0 text-gray-700">{euro(i.geschatte_prijs) ?? <span className="text-gray-300">€ ?</span>}</span>
                </li>
              ))}
            </ul>
          )}
          {ah.meegaan.length > 0 && (
            <p className="mb-3 text-gray-700">
              Geschat totaal: <span className="font-semibold">{euro(ah.geschatte_totaalprijs)}</span>
              {ah.prijs_onvolledig && <span className="text-xs text-gray-500"> (niet van alles is een prijs bekend)</span>}
            </p>
          )}
          <h3 className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">
            Gaat niet mee, geen AH-koppeling ({ah.niet_mee.length})
          </h3>
          {ah.niet_mee.length === 0 ? (
            <p className="text-gray-400 mb-3">Alles heeft een koppeling.</p>
          ) : (
            <ul id="ah-niet-mee" className="mb-2 text-gray-600 list-disc pl-5">
              {ah.niet_mee.map(i => <li key={i.regel_id}>{i.hoeveelheid ? `${i.hoeveelheid} ` : ''}{i.naam}</li>)}
            </ul>
          )}
          {ah.niet_mee.length > 0 && (
            <Link to="/boodschappen/catalogus?filter=zonder-ah" className="text-xs underline text-gray-500">Koppelen in de catalogus</Link>
          )}
        </div>
        <div className="pt-3 border-t border-gray-100 mt-2 space-y-2">
          {ah.links.length === 0 ? (
            <p className="text-sm text-gray-500">Er is niets om naar AH te sturen.</p>
          ) : ah.links.map((url, i) => (
            <a key={url} href={url} target="_blank" rel="noopener noreferrer" id={`ah-link-${i + 1}`}
              className="flex items-center justify-center gap-2 bg-[#00a0e2] text-white rounded-xl py-3 font-semibold">
              <ExternalLink size={16} />
              {ah.links.length === 1 ? 'Open AH-lijst' : `Open AH-lijst deel ${i + 1} van ${ah.links.length}`}
            </a>
          ))}
          {ah.links.length > 0 && (
            <p className="text-xs text-gray-400">Opent ah.nl in een nieuw tabblad. Wees daar ingelogd; de producten komen op Mijn lijst.</p>
          )}
        </div>
      </div>
    </div>
  )
}

// Lines on the main list that the freezer or "al in huis" fully cover: shown
// in their own small block, not in the list, the count or the copied text.
const isCovered = (l) => Boolean(l.gedekt) && onList(l)
const withoutCovered = (d) => ({ ...d, regels: d.regels.filter(l => !isCovered(l)) })

export function Boodschappen() {
  const [params, setParams] = useSearchParams()
  const van = params.get('van') || ''
  const tot = params.get('tot') || ''
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [homeOpen, setHomeOpen] = useState(false)
  const [ahOpen, setAhOpen] = useState(false)
  const [status, setStatus] = useState('')
  const [copyFallback, setCopyFallback] = useState('')
  const [rangeOpen, setRangeOpen] = useState(false)
  const [range, setRange] = useState({ van: '', tot: '' })
  const [addText, setAddText] = useState('')
  const [addDept, setAddDept] = useState('')
  const [confirmUncheck, setConfirmUncheck] = useState(false)
  const seq = useRef(0)

  const load = useCallback(async () => {
    const my = ++seq.current
    setLoading(true)
    try {
      const res = await api.getShoppingList(van, tot)
      if (my === seq.current) { setData(res); setError('') }
    } catch (e) {
      if (my === seq.current) setError(e.message)
    } finally {
      if (my === seq.current) setLoading(false)
    }
  }, [van, tot])

  useEffect(() => { load() }, [load])

  // Coming back to the tab (phone unlocked, app switched): fetch the latest.
  useEffect(() => {
    const onVisible = () => { if (document.visibilityState === 'visible') load() }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [load])

  function flash(msg) {
    setStatus(msg)
    setTimeout(() => setStatus(''), 2500)
  }

  // Optimistic: show the change at once, then take the server's list (only
  // if no newer request has started since, so fast taps never flicker back).
  async function mutate(local, call) {
    if (local) setData(d => (d ? local(d) : d))
    const my = ++seq.current
    try {
      const res = await call()
      if (my === seq.current) { setData(res); setError('') }
    } catch (e) {
      setError(e.message)
      load()
    }
  }

  const patchLine = (id, patch) => (d) => ({ ...d, regels: d.regels.map(l => (l.id === id ? { ...l, ...patch } : l)) })

  const toggle = (line) => mutate(patchLine(line.id, { afgevinkt: !line.afgevinkt }),
    () => api.updateShoppingLine(line.id, { afgevinkt: !line.afgevinkt }))
  const setNeeded = (line, nodig) => mutate(patchLine(line.id, { nodig, afgevinkt: false }),
    () => api.updateShoppingLine(line.id, { nodig, afgevinkt: false }))
  const removeLine = (line) => mutate(d => ({ ...d, regels: d.regels.filter(l => l.id !== line.id) }),
    () => api.deleteShoppingLine(line.id))
  const saveQty = (line, values) => mutate(null, () => api.setShoppingLineQuantity(line.id, values))
  const resetQty = (line) => mutate(null, () => api.resetShoppingLine(line.id))

  async function regenerate() {
    setBusy('opnieuw')
    await mutate(null, () => api.regenerateShoppingList(data.id))
    setBusy('')
    flash('Lijst opnieuw gemaakt uit de planner')
  }

  async function addManual(e) {
    e.preventDefault()
    const text = addText.trim()
    if (!text) return
    setAddText('')
    await mutate(null, () => api.addShoppingLine(data.id, { tekst: text, afdeling_id: addDept ? Number(addDept) : null }))
  }

  async function copyList() {
    const text = listAsText(withoutCovered(data))
    const ok = await copyText(text)
    if (ok) {
      setCopyFallback('')
      flash('Gekopieerd, plak het in WhatsApp')
    } else {
      setCopyFallback(text)
    }
  }

  function goWeek(delta) {
    setParams({ van: addDays(data.van, delta * 7), tot: addDays(data.tot, delta * 7) })
  }

  function applyRange(e) {
    e.preventDefault()
    if (!range.van || !range.tot) return
    setParams({ van: range.van, tot: range.tot })
    setRangeOpen(false)
  }

  if (!data) {
    return (
      <div className="w-full p-4 pb-28 max-w-lg mx-auto">
        <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-4">Boodschappen</h1>
        {error ? <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-3">{error}</div>
          : <div className="text-center py-8 text-gray-400">Laden...</div>}
      </div>
    )
  }

  const { groups, home } = groupLines(withoutCovered(data))
  const covered = data.regels.filter(isCovered)
  const price = data.prijsschatting
  const mainLines = groups.flatMap(g => g.lines)
  const done = mainLines.filter(l => l.afgevinkt).length
  const week = isWeek(data.van, data.tot)
  const isDefault = data.van === data.standaardweek.van && data.tot === data.standaardweek.tot
  const btn = 'flex items-center justify-center gap-1.5 border border-gray-200 bg-white px-3 py-2.5 rounded-xl text-sm text-gray-700 active:bg-gray-100 disabled:opacity-50'

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-2 mb-2">
        <h1 className="text-2xl font-bold text-gray-900">Boodschappen</h1>
        <button onClick={load} aria-label="Verversen" className="p-2 rounded-lg text-gray-500 active:bg-gray-100" disabled={loading}>
          <RefreshCw size={20} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>

      {/* Period */}
      <div className="flex items-center gap-1 mb-1">
        {week && (
          <button onClick={() => goWeek(-1)} aria-label="Vorige week" className="p-2 rounded-lg active:bg-gray-100"><ChevronLeft size={20} /></button>
        )}
        <div className="flex-1 text-center">
          <div className="text-sm font-medium text-gray-800" id="periode">
            {fmtDate(data.van, { weekday: 'short', day: 'numeric', month: 'short' })} t/m {fmtDate(data.tot, { weekday: 'short', day: 'numeric', month: 'short' })}
          </div>
          <div className="text-xs text-gray-400">{isDefault ? 'deze boodschappenweek' : week ? 'week zondag t/m zaterdag' : 'eigen periode'}</div>
        </div>
        {week && (
          <button onClick={() => goWeek(1)} aria-label="Volgende week" className="p-2 rounded-lg active:bg-gray-100"><ChevronRight size={20} /></button>
        )}
      </div>
      <div className="flex justify-center gap-3 mb-3 text-xs">
        {!isDefault && <button onClick={() => setParams({})} className="underline text-gray-500">Naar deze week</button>}
        <button onClick={() => { setRange({ van: data.van, tot: data.tot }); setRangeOpen(o => !o) }} className="underline text-gray-500">
          Andere periode kiezen
        </button>
      </div>
      {rangeOpen && (
        <form onSubmit={applyRange} className="bg-white border border-gray-100 rounded-xl p-3 mb-3 flex flex-wrap items-end gap-2">
          <label className="text-xs text-gray-500 flex flex-col">Van
            <input type="date" value={range.van} onChange={e => setRange(r => ({ ...r, van: e.target.value }))}
              className="border border-gray-200 rounded-lg px-2 py-1.5 text-sm" />
          </label>
          <label className="text-xs text-gray-500 flex flex-col">Tot en met
            <input type="date" value={range.tot} onChange={e => setRange(r => ({ ...r, tot: e.target.value }))}
              className="border border-gray-200 rounded-lg px-2 py-1.5 text-sm" />
          </label>
          <button type="submit" className="bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium">Toon lijst</button>
        </form>
      )}

      {/* Actions */}
      <div className="grid grid-cols-2 gap-2 mb-3">
        <button onClick={() => setAhOpen(true)} id="naar-ah" className={`${btn} col-span-2 !bg-[#00a0e2] !border-[#00a0e2] !text-white font-semibold`}>
          <ShoppingBasket size={16} /> Naar AH
          {data.ah.aantal_producten > 0 && <span className="text-xs opacity-80">({data.ah.aantal_producten} producten)</span>}
        </button>
        <button onClick={regenerate} disabled={busy === 'opnieuw'} className={btn} id="lijst-opnieuw">
          {busy === 'opnieuw' ? <Loader2 size={16} className="animate-spin" /> : <RotateCcw size={16} />} Lijst opnieuw maken
        </button>
        <button onClick={copyList} className={btn} id="kopieer-tekst">
          <Copy size={16} /> Kopieer als tekst
        </button>
      </div>
      <p className="text-xs text-gray-400 mb-3">
        Planner aangepast? Tik op "Lijst opnieuw maken". Vinkjes, zelf toegevoegde regels en aangepaste hoeveelheden blijven staan. Tik op het potlood om een hoeveelheid aan te passen.
      </p>

      {status && <div className="bg-green-50 border border-green-200 text-green-700 text-sm rounded-lg p-2 mb-3" role="status">{status}</div>}
      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3">{error}</div>}
      {copyFallback && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-2 mb-3">
          <p className="text-xs text-amber-800 mb-1">Kopiëren lukte niet automatisch. Houd de tekst ingedrukt en kies Kopiëren:</p>
          <textarea readOnly value={copyFallback} rows={8} onFocus={e => e.target.select()}
            className="w-full text-xs font-mono border border-amber-200 rounded p-2" />
          <button onClick={() => setCopyFallback('')} className="text-xs underline text-amber-800">Sluiten</button>
        </div>
      )}

      {/* Usually at home */}
      {home.length > 0 && (
        <section className="mb-4 rounded-xl border border-amber-200 bg-amber-50 overflow-hidden">
          <button onClick={() => setHomeOpen(o => !o)} aria-expanded={homeOpen}
            className="w-full flex items-center justify-between px-3 py-3 text-left">
            <span className="font-semibold text-amber-900 text-sm">
              Meestal in huis, check even ({home.filter(l => !l.afgevinkt).length} van {home.length} nog checken)
            </span>
            {homeOpen ? <ChevronUp size={18} className="text-amber-700" /> : <ChevronDown size={18} className="text-amber-700" />}
          </button>
          {homeOpen && (
            <>
              <p className="px-3 pb-2 text-xs text-amber-800">
                Tik op een regel als het in huis is. Op = op? Tik op "Op de lijst": dan komt het bij de gewone boodschappen en gaat het mee naar AH.
              </p>
              <ul className="bg-white">
                {home.map(l => <HomeLine key={l.id} line={l} onToggle={toggle} onNeeded={(x) => setNeeded(x, true)} />)}
              </ul>
            </>
          )}
        </section>
      )}

      {/* Main list */}
      <div className="flex items-baseline justify-between mb-2">
        <h2 className="text-sm font-semibold text-gray-900">Lijst</h2>
        <span className="text-xs text-gray-500" id="voortgang">{done} van {mainLines.length} afgevinkt</span>
      </div>
      {price && (price.totaal > 0 || price.regels_zonder_prijs > 0) && (
        <p className="text-xs text-gray-600 mb-2" id="prijsschatting">
          Geschatte prijs: <span className="font-semibold">{euro(price.totaal)}</span>
          {price.regels_zonder_prijs > 0 && ` · ${price.regels_zonder_prijs} ${price.regels_zonder_prijs === 1 ? 'regel' : 'regels'} zonder prijs`}
        </p>
      )}
      {mainLines.length === 0 && (
        <p className="text-sm text-gray-500 mb-4">
          Niets nodig voor deze periode. Staat er wel iets in de <Link to="/plan" className="underline">planner</Link>? Tik dan op "Lijst opnieuw maken".
        </p>
      )}
      <div className="space-y-3">
        {groups.map(g => (
          <section key={g.key} className="rounded-xl border border-gray-100 shadow-sm overflow-hidden">
            <h3 className="bg-gray-50 px-3 py-1.5 text-xs font-semibold uppercase tracking-wide text-gray-500 flex justify-between">
              <span>{g.naam}</span>
              <span className="font-normal normal-case">{g.lines.filter(l => !l.afgevinkt).length} open</span>
            </h3>
            {g.key === 'none' && (
              <p className="px-3 py-1 text-xs text-gray-400">Geef deze een afdeling in de <Link to="/boodschappen/catalogus?filter=zonder-afdeling" className="underline">catalogus</Link>.</p>
            )}
            <ul>
              {g.lines.map(l => (
                <Line key={l.id} line={l} onToggle={toggle} onDelete={removeLine} onBackHome={(x) => setNeeded(x, false)}
                  onSaveQty={saveQty} onResetQty={resetQty} />
              ))}
            </ul>
          </section>
        ))}
      </div>

      {/* Fully covered by the freezer or what is at home: not bought, not sent to AH */}
      {covered.length > 0 && (
        <section className="mt-3 rounded-xl border border-sky-100 overflow-hidden" id="gedekt">
          <h3 className="bg-sky-50 px-3 py-1.5 text-xs font-semibold uppercase tracking-wide text-sky-800 flex items-center gap-1">
            <Snowflake size={12} /> Uit de vriezer of al in huis ({covered.length})
          </h3>
          <ul>
            {covered.map(l => (
              <Line key={l.id} line={l} onToggle={toggle} onDelete={removeLine} onBackHome={(x) => setNeeded(x, false)}
                onSaveQty={saveQty} onResetQty={resetQty} />
            ))}
          </ul>
        </section>
      )}

      {/* Add a line */}
      <form onSubmit={addManual} className="mt-4 bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
        <label htmlFor="extra-regel" className="text-sm font-semibold text-gray-900">Iets toevoegen</label>
        <div className="flex gap-2 mt-2">
          <input id="extra-regel" value={addText} onChange={e => setAddText(e.target.value)} placeholder="bijv. wc-papier"
            className="flex-1 min-w-0 border border-gray-200 rounded-lg px-3 py-2.5 text-base focus:outline-none focus:ring-2 focus:ring-green-500" />
          <button type="submit" disabled={!addText.trim()} aria-label="Toevoegen"
            className="bg-green-600 text-white px-4 rounded-lg disabled:opacity-50"><Plus size={20} /></button>
        </div>
        <select value={addDept} onChange={e => setAddDept(e.target.value)} aria-label="Afdeling (optioneel)"
          className="mt-2 w-full border border-gray-200 rounded-lg px-2 py-2 text-sm text-gray-700 bg-white">
          <option value="">Afdeling (optioneel)</option>
          {data.afdelingen.map(d => <option key={d.id} value={d.id}>{d.naam}</option>)}
        </select>
      </form>

      <div className="mt-6 flex flex-wrap gap-3 items-center text-xs text-gray-500">
        <Link to="/boodschappen/catalogus" className="flex items-center gap-1 underline"><Tags size={14} /> Catalogus en AH-koppelingen</Link>
        <Link to="/boodschappen/instellingen" className="underline">Afdelingen</Link>
        {done > 0 && !confirmUncheck && (
          <button onClick={() => setConfirmUncheck(true)} className="underline">Alle vinkjes weghalen</button>
        )}
      </div>
      {confirmUncheck && (
        <div className="mt-2">
          <InlineConfirm text="Alle vinkjes van deze lijst weghalen?" confirmLabel="Ja, weghalen"
            onConfirm={() => { setConfirmUncheck(false); mutate(null, () => api.uncheckAllShopping(data.id)) }}
            onCancel={() => setConfirmUncheck(false)} />
        </div>
      )}

      {ahOpen && <AhSheet ah={data.ah} onClose={() => setAhOpen(false)} />}
    </div>
  )
}
