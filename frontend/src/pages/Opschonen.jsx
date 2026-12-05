import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, Snowflake, Library } from 'lucide-react'
import { api } from '../lib/api'
import { InlineConfirm } from '../components/InlineConfirm'

const VAK = { ontbijt: 'ontbijt', lunch: 'lunch', diner: 'diner', snack: 'snack' }

function datumKort(iso) {
  return new Date(iso + 'T12:00:00').toLocaleDateString('nl-NL', { weekday: 'short', day: 'numeric', month: 'short' })
}

function Resultaat({ res }) {
  if (!res) return null
  return (
    <div className={`text-sm rounded-lg p-3 mt-3 ${res.ok ? 'bg-green-50 text-green-800' : 'bg-red-50 text-red-800'}`} role="status">
      {res.ok ? <p>Gelukt. Backup: {res.backup || 'niet nodig'}</p> : <p>Niets gewijzigd.</p>}
      {res.fouten?.map((f) => <p key={f}>{f}</p>)}
      {res.gedaan?.map((g, i) => (
        <p key={i}>
          {g.recept ? `${g.recept}: ${g.vakken + g.persoonsvakken} vak(ken), ${g.herinneringen} herinnering(en), recept gearchiveerd`
            : `${g.doel} ← ${g.samengevoegd.join(', ')}`}
        </p>
      ))}
    </div>
  )
}

function VriezerMigratie() {
  const [data, setData] = useState(null)
  const [keuze, setKeuze] = useState({})
  const [confirm, setConfirm] = useState(false)
  const [res, setRes] = useState(null)
  const [error, setError] = useState(null)

  const load = () => api.getVriezerMigratie().then((d) => {
    setData(d)
    const k = {}
    d.recepten.forEach((r) => {
      k[r.recept_id] = { aan: false, porties: r.voorstel_item?.porties ?? '', ingevroren: r.voorstel_item?.ingevroren ?? '',
        echt: r.echt_recept ? String(r.echt_recept.id) : '' }
    })
    setKeuze(k)
  }).catch((e) => setError(e.message))
  useEffect(() => { load() }, [])

  if (error) return <p className="text-red-600 text-sm">{error}</p>
  if (!data) return <p className="text-gray-400 text-sm">Laden…</p>
  const set = (id, patch) => setKeuze((k) => ({ ...k, [id]: { ...k[id], ...patch } }))
  const gekozen = data.recepten.filter((r) => keuze[r.recept_id]?.aan)

  const uitvoeren = async () => {
    setConfirm(false)
    const keuzes = gekozen.map((r) => {
      const k = keuze[r.recept_id]
      return { recept_id: r.recept_id, porties: k.porties === '' ? undefined : String(k.porties).replace(',', '.'),
        ingevroren: k.ingevroren || undefined, echt_recept_id: k.echt === '' ? null : Number(k.echt) }
    })
    try {
      setRes(await api.runVriezerMigratie(keuzes))
      load()
    } catch (e) { setRes({ ok: false, fouten: [e.message] }) }
  }

  return (
    <section className="mb-8">
      <h2 className="font-semibold text-gray-900 flex items-center gap-2 mb-1"><Snowflake size={18} className="text-sky-500" /> Vriezer-recepten omzetten</h2>
      <p className="text-xs text-gray-500 mb-3">{data.uitleg}</p>
      {data.recepten.length === 0 && <p className="text-sm text-gray-500">Geen recepten met "(uit de vriezer)" gevonden.</p>}
      <ul className="space-y-3">
        {data.recepten.map((r) => {
          const k = keuze[r.recept_id] || {}
          const opties = [r.echt_recept, ...(r.andere_kandidaten || [])].filter(Boolean)
          return (
            <li key={r.recept_id} className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm">
              <label className="flex items-start gap-2">
                <input type="checkbox" className="mt-1" checked={!!k.aan} onChange={(e) => set(r.recept_id, { aan: e.target.checked })}
                  aria-label={`${r.recept} omzetten`} />
                <span className="flex-1">
                  <span className="font-medium">{r.recept}</span>
                  <span className="text-gray-500"> wordt vriezeritem "{r.naam}"</span>
                </span>
              </label>
              <div className="text-xs text-gray-600 mt-2 space-y-1 pl-6">
                <p>Gepland vanaf vandaag: {r.geplande_vakken.length + r.geplande_persoonsvakken.length} vak(ken)
                  {r.geplande_vakken.length > 0 && ` (${r.geplande_vakken.map((s) => `${datumKort(s.datum)} ${VAK[s.vak]}`).join(', ')})`}
                  {' · '}{r.herinneringen.length} herinnering(en) · {r.beoordelingen} beoordeling(en) blijven bij het oude recept
                  {r.vakken_in_het_verleden > 0 && ` · ${r.vakken_in_het_verleden} oudere vak(ken) blijven staan`}</p>
                {r.bestaand_vriezeritem ? (
                  <p>Gaat naar bestaand vriezeritem "{r.bestaand_vriezeritem.name}" ({r.bestaand_vriezeritem.portions_remaining} porties).</p>
                ) : (
                  <div className="flex flex-wrap gap-2 items-end">
                    <label className="flex flex-col">Porties in de vriezer
                      <input inputMode="decimal" className="border rounded px-2 py-1 w-24 text-sm" value={k.porties}
                        onChange={(e) => set(r.recept_id, { porties: e.target.value })} /></label>
                    <label className="flex flex-col">Ingevroren op
                      <input type="date" className="border rounded px-2 py-1 text-sm" value={k.ingevroren}
                        onChange={(e) => set(r.recept_id, { ingevroren: e.target.value })} /></label>
                    <label className="flex flex-col">Hoort bij recept
                      <select className="border rounded px-2 py-1 text-sm max-w-[12rem]" value={k.echt}
                        onChange={(e) => set(r.recept_id, { echt: e.target.value })}>
                        <option value="">Geen (alleen vriezeritem)</option>
                        {opties.map((o) => <option key={o.id} value={o.id}>{o.titel}</option>)}
                      </select></label>
                  </div>
                )}
                {r.let_op && <p className="text-amber-700">{r.let_op}</p>}
              </div>
            </li>
          )
        })}
      </ul>
      {data.recepten.length > 0 && (
        <div className="mt-3">
          {confirm ? (
            <InlineConfirm text={`${gekozen.length} recept(en) omzetten? Er wordt eerst een backup gemaakt.`}
              confirmLabel="Ja, omzetten" onConfirm={uitvoeren} onCancel={() => setConfirm(false)} />
          ) : (
            <button disabled={!gekozen.length} onClick={() => setConfirm(true)}
              className="bg-green-600 disabled:bg-gray-300 text-white px-4 py-2 rounded-lg text-sm font-medium">
              Geselecteerde omzetten ({gekozen.length})
            </button>
          )}
        </div>
      )}
      <Resultaat res={res} />
    </section>
  )
}

function CatalogusOpschonen() {
  const [data, setData] = useState(null)
  const [aan, setAan] = useState({})
  const [confirm, setConfirm] = useState(false)
  const [res, setRes] = useState(null)
  const [error, setError] = useState(null)
  const load = () => api.getCatalogusOpschonen().then((d) => { setData(d); setAan({}) }).catch((e) => setError(e.message))
  useEffect(() => { load() }, [])
  if (error) return <p className="text-red-600 text-sm">{error}</p>
  if (!data) return <p className="text-gray-400 text-sm">Laden…</p>
  const gekozen = data.samenvoegen.filter((g) => aan[g.doel.id])
  const uitvoeren = async () => {
    setConfirm(false)
    try {
      setRes(await api.runCatalogusOpschonen(gekozen.map((g) => ({ doel: g.doel.id, samenvoegen: g.samenvoegen.map((s) => s.id) }))))
      load()
    } catch (e) { setRes({ ok: false, fouten: [e.message] }) }
  }
  return (
    <section className="mb-8">
      <h2 className="font-semibold text-gray-900 flex items-center gap-2 mb-1"><Library size={18} className="text-green-600" /> Catalogus: dubbele namen samenvoegen</h2>
      <p className="text-xs text-gray-500 mb-3">{data.uitleg}</p>
      {data.samenvoegen.length === 0 && <p className="text-sm text-gray-500">Geen dubbele namen gevonden.</p>}
      {data.samenvoegen.length > 0 && (
        <button className="text-xs text-green-700 underline mb-2"
          onClick={() => setAan(Object.fromEntries(data.samenvoegen.map((g) => [g.doel.id, true])))}>Alles aanvinken</button>
      )}
      <ul className="bg-white border border-gray-100 rounded-xl shadow-sm divide-y divide-gray-100">
        {data.samenvoegen.map((g) => (
          <li key={g.doel.id} className="p-3">
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-1" checked={!!aan[g.doel.id]}
                onChange={(e) => setAan((a) => ({ ...a, [g.doel.id]: e.target.checked }))} aria-label={`${g.doel.naam} samenvoegen`} />
              <span>
                <span className="font-medium">{g.doel.naam}</span>
                <span className="text-gray-500"> ({g.doel.gebruik}× gebruikt{g.doel.ah ? `, AH: ${g.doel.ah}` : ''})</span>
                <span className="block text-xs text-gray-600">krijgt erbij: {g.samenvoegen.map((s) => `${s.naam} (${s.gebruik}×${s.ah ? ', AH' : ''})`).join(', ')}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      {data.samenvoegen.length > 0 && (
        <div className="mt-3">
          {confirm ? (
            <InlineConfirm text={`${gekozen.length} groep(en) samenvoegen? Er wordt eerst een backup gemaakt.`}
              confirmLabel="Ja, samenvoegen" onConfirm={uitvoeren} onCancel={() => setConfirm(false)} />
          ) : (
            <button disabled={!gekozen.length} onClick={() => setConfirm(true)}
              className="bg-green-600 disabled:bg-gray-300 text-white px-4 py-2 rounded-lg text-sm font-medium">
              Geselecteerde samenvoegen ({gekozen.length})
            </button>
          )}
        </div>
      )}
      <Resultaat res={res} />
      <h3 className="font-medium text-gray-900 mt-6 mb-1">Meest gebruikt zonder AH-product</h3>
      <p className="text-xs text-gray-500 mb-2">Werklijst om AH-producten te koppelen (via de catalogus of de catalogus-import).</p>
      <ol className="text-sm bg-white border border-gray-100 rounded-xl shadow-sm divide-y divide-gray-100">
        {data.ah_koppelen.map((a) => (
          <li key={a.id} className="px-3 py-2 flex justify-between gap-2">
            <span>{a.naam}{a.meestal_in_huis && <span className="text-xs text-gray-400"> · meestal in huis</span>}</span>
            <span className="text-gray-500 text-xs">{a.gebruik}×</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

export function Opschonen() {
  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <Link to="/meer" className="inline-flex items-center gap-1 text-sm text-gray-500 mt-2"><ArrowLeft size={16} /> Meer</Link>
      <h1 className="text-2xl font-bold text-gray-900 mt-2 mb-1">Opschonen</h1>
      <p className="text-sm text-gray-600 mb-6">Eerst bekijken, dan pas uitvoeren. Er verandert niets tot je op de knop drukt, en vooraf wordt altijd een backup gemaakt.</p>
      <VriezerMigratie />
      <CatalogusOpschonen />
    </div>
  )
}
