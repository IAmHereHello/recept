import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { ChevronLeft, ChevronRight } from 'lucide-react'

// Read-out page for the weekmenu skill: everything Claude needs on one page
// (and the same data as JSON at /api/export?week=...).
const SLOTS = ['ontbijt', 'lunch', 'diner', 'snack']

function shiftWeek(iso, weeks) {
  const d = new Date(`${iso}T12:00:00`)
  d.setDate(d.getDate() + weeks * 7)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const nl = (v) => (v == null ? '–' : String(v).replace('.', ','))

function personText(p) {
  if (p.soort === 'elders') return `elders: ${p.label || 'elders'}${p.kcal != null ? ` (ca. ${p.kcal} kcal)` : ''}`
  return `${p.recept}${p.soort === 'vriezer' ? ' uit de vriezer' : ''} (${nl(p.porties)})`
}

function WeekTable({ week, title }) {
  return (
    <section className="mb-6">
      <h2 className="text-base font-semibold text-gray-900 mb-2">
        {title}: {week.week_start} t/m {week.week_eind}
      </h2>
      <div className="space-y-2">
        {week.dagen.map(d => (
          <div key={d.datum} className="bg-white border border-gray-100 rounded-xl p-3 shadow-sm text-sm">
            <div className="text-xs font-semibold text-gray-500 uppercase">{d.dag} {d.datum}</div>
            <table className="w-full mt-1">
              <tbody>
                {SLOTS.map(slot => {
                  const s = d[slot]
                  return (
                    <tr key={slot} className="align-top">
                      <td className="text-xs text-gray-400 w-16 py-0.5">{slot}</td>
                      <td className="py-0.5">
                        {s?.recept ? (
                          <>
                            {s.recept_id != null
                              ? <Link to={`/recipes/${s.recept_id}`} className="text-gray-900 hover:text-green-600">{s.recept}</Link>
                              : <span className="text-gray-900">{s.recept}</span>}
                            {s.vriezer_id != null && <span className="text-xs text-blue-600"> (vriezer)</span>}
                            <span className="text-xs text-gray-500">
                              {' '}(Michael {nl(s.michael)}, Rachel {nl(s.rachel)}{s.vastgezet ? ', vast' : ''})
                              {s.kcal_michael != null && ` · kcal M ${s.kcal_michael} / R ${s.kcal_rachel}`}
                            </span>
                            {s.bijgerechten?.length > 0 && <span className="text-xs text-gray-500"> + {s.bijgerechten.join(', ')}</span>}
                          </>
                        ) : !s?.personen && <span className="text-gray-300">leeg</span>}
                        {s?.personen && Object.entries(s.personen).map(([who, p]) => (
                          <div key={who} className="text-xs text-gray-600">
                            {who === 'michael' ? 'Michael' : 'Rachel'}: {personText(p)}
                          </div>
                        ))}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            <div className="text-xs text-gray-400 mt-1">
              Totaal kcal M {nl(d.totaal.kcal_michael)} / R {nl(d.totaal.kcal_rachel)} · eiwit M {nl(d.totaal.eiwit_michael)} g / R {nl(d.totaal.eiwit_rachel)} g
              {d.totaal.onvolledig && ' (onvolledig: niet alle recepten hebben kcal/eiwit)'}
              {d.dagtotaal && (
                <div>
                  Per persoon: {['michael', 'rachel'].map(p => {
                    const t = d.dagtotaal[p]
                    if (!t) return null
                    return `${p === 'michael' ? 'M' : 'R'} ${t.kcal_totaal} kcal${t.kcal_geschat ? ` (waarvan ${t.kcal_geschat} geschat)` : ''}${t.onbekend.length ? `, onbekend: ${t.onbekend.join(', ')}` : ''}`
                  }).filter(Boolean).join(' · ')}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      <h3 className="text-sm font-semibold text-gray-900 mt-3 mb-1">Gegeten en beoordeeld</h3>
      {week.gegeten_en_beoordeeld.length === 0 ? (
        <p className="text-sm text-gray-400">Geen kooksessies in deze week.</p>
      ) : (
        <ul className="text-sm text-gray-700 list-disc pl-5">
          {week.gegeten_en_beoordeeld.map((e, i) => (
            <li key={i}>
              {e.datum}: {e.recept} (Michael {e.michael != null ? `${nl(e.michael)}★` : 'nog niet'}, Rachel {e.rachel != null ? `${nl(e.rachel)}★` : 'nog niet'})
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function Overzicht() {
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const week = params.get('week') || ''

  useEffect(() => {
    setError('')
    api.getExport(week).then(setData).catch(e => setError(e.message))
  }, [week])

  const ws = data?.week.week_start

  return (
    <div className="w-full p-4 pb-28 max-w-2xl mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-1">Overzicht</h1>
      <p className="text-sm text-gray-500 mb-4">
        Alles voor het weekmenu op één pagina. Als JSON:{' '}
        <a href={`/api/export${ws ? `?week=${ws}` : ''}`} className="underline">/api/export{ws ? `?week=${ws}` : ''}</a>
        {' '}(kort: <a href={`/api/export?${ws ? `week=${ws}&` : ''}compact=1`} className="underline">compact=1</a>)
      </p>
      {error && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3">{error}</div>}
      {!data ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : (
        <>
          <div className="flex items-center justify-between mb-4">
            <button aria-label="Vorige week" onClick={() => setParams({ week: shiftWeek(ws, -1) })} className="p-2 rounded-lg hover:bg-gray-100">
              <ChevronLeft size={20} />
            </button>
            <span className="text-sm font-medium text-gray-700">Week van zondag {ws}</span>
            <button aria-label="Volgende week" onClick={() => setParams({ week: shiftWeek(ws, 1) })} className="p-2 rounded-lg hover:bg-gray-100">
              <ChevronRight size={20} />
            </button>
          </div>

          <WeekTable week={data.week} title="Gekozen week" />
          <WeekTable week={data.vorige_week} title="Vorige week" />

          <section className="mb-6">
            <h2 className="text-base font-semibold text-gray-900 mb-2">Voorkeuren</h2>
            {['niet_eten', 'geleerd'].map(k => (
              <div key={k} className="mb-2">
                <div className="text-xs font-semibold text-gray-500 uppercase">{k === 'niet_eten' ? 'Niet eten' : 'Geleerd'}</div>
                <ul className="text-sm text-gray-700 list-disc pl-5">
                  {data.voorkeuren[k].length === 0 && <li className="text-gray-400">nog niets</li>}
                  {data.voorkeuren[k].map((p, i) => (
                    <li key={i}>{p.tekst}{p.wie ? ` (${p.wie}, ${p.datum})` : ` (${p.datum})`}</li>
                  ))}
                </ul>
              </div>
            ))}
            <Link to="/voorkeuren" className="text-sm underline">Voorkeuren bewerken</Link>
          </section>

          {data.boodschappen && (
            <section className="mb-6" id="overzicht-boodschappen">
              <h2 className="text-base font-semibold text-gray-900 mb-1">Boodschappen {data.boodschappen.van} t/m {data.boodschappen.tot}</h2>
              <p className="text-xs text-gray-500 mb-2">
                {data.boodschappen.opgeslagen ? 'Opgeslagen lijst met afvinkstatus.' : 'Nog niet geopend op de winkellijst: berekend uit de planner, zonder vinkjes.'}{' '}
                <Link to={`/boodschappen?van=${data.boodschappen.van}&tot=${data.boodschappen.tot}`} className="underline">Naar de winkellijst</Link>
              </p>
              {data.boodschappen.afdelingen.map(g => (
                <div key={g.afdeling} className="mb-2">
                  <div className="text-xs font-semibold text-gray-500 uppercase">{g.afdeling}</div>
                  <ul className="text-sm text-gray-700 list-disc pl-5">
                    {g.regels.map((r, i) => (
                      <li key={i} className={r.afgevinkt ? 'line-through text-gray-400' : ''}>
                        {r.hoeveelheid ? `${r.hoeveelheid} ` : ''}{r.naam}
                        <span className="text-xs text-gray-400">
                          {r.afgevinkt ? ' · afgevinkt' : ''}{r.ah_gekoppeld ? ` · AH ${r.ah_id}${r.ah_verpakkingen ? ` ×${r.ah_verpakkingen}` : ''}` : ' · geen AH'}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              {data.boodschappen.meestal_in_huis.length > 0 && (
                <p className="text-xs text-gray-500">Meestal in huis (niet op de lijst): {data.boodschappen.meestal_in_huis.map(r => r.naam).join(', ')}</p>
              )}
            </section>
          )}

          {data.vriezervoorraad && (
            <section className="mb-6" id="overzicht-vriezer">
              <h2 className="text-base font-semibold text-gray-900 mb-1">Vriezervoorraad ({data.vriezervoorraad.length})</h2>
              {data.vriezervoorraad.length === 0 ? (
                <p className="text-sm text-gray-400">De vriezer is leeg.</p>
              ) : (
                <ul className="text-sm text-gray-700 list-disc pl-5">
                  {data.vriezervoorraad.map(v => (
                    <li key={v.id}>
                      {v.naam}: {nl(v.hoeveelheid)} {v.eenheid === 'portie' ? 'porties' : v.eenheid}
                      <span className="text-xs text-gray-400">
                        {v.gereserveerd ? ` · ${nl(v.gereserveerd)} ingepland, ${nl(v.vrij)} vrij` : ''} · houdbaar tot {v.houdbaar_tot}
                        {v.kcal_per_portie != null ? ` · ${v.kcal_per_portie} kcal${v.geschat ? ' (geschat)' : ''}` : ''}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              <Link to="/vriezer" className="text-sm underline">Naar de vriezer</Link>
            </section>
          )}

          {data.catalogus && (
            <section className="mb-6">
              <h2 className="text-base font-semibold text-gray-900 mb-1">Catalogus ({data.catalogus.length})</h2>
              <p className="text-xs text-gray-500">
                {data.catalogus.filter(c => c.ah_id != null).length} met AH-koppeling, {data.catalogus.filter(c => !c.afdeling).length} zonder afdeling.{' '}
                <Link to="/boodschappen/catalogus" className="underline">Catalogus bekijken</Link>
              </p>
            </section>
          )}

          <section>
            <h2 className="text-base font-semibold text-gray-900 mb-2">Recepten ({data.recepten.length})</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-gray-500 border-b border-gray-100">
                    <th className="py-1 pr-2">Recept</th>
                    <th className="py-1 pr-2">Tags</th>
                    <th className="py-1 pr-2">kcal</th>
                    <th className="py-1 pr-2">eiwit</th>
                    <th className="py-1 pr-2">porties</th>
                    <th className="py-1 pr-2">min</th>
                    <th className="py-1 pr-2">Michael</th>
                    <th className="py-1 pr-2">Rachel</th>
                    <th className="py-1 pr-2">gegeten</th>
                    <th className="py-1">laatst</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recepten.map(r => (
                    <tr key={r.id} className="border-b border-gray-50 align-top">
                      <td className="py-1 pr-2"><Link to={r.url} className="text-gray-900 hover:text-green-600">{r.titel}</Link> <span className="text-gray-400">#{r.id}</span>{r.gearchiveerd && <span className="text-gray-400"> (gearchiveerd)</span>}</td>
                      <td className="py-1 pr-2">{r.tags.join(', ')}</td>
                      <td className="py-1 pr-2">{nl(r.kcal_per_portie)}</td>
                      <td className="py-1 pr-2">{nl(r.eiwit_per_portie)}</td>
                      <td className="py-1 pr-2">{nl(r.porties)}</td>
                      <td className="py-1 pr-2">{nl(r.tijd_min)}</td>
                      <td className="py-1 pr-2">{r.beoordeling.michael != null ? `${nl(r.beoordeling.michael)}★` : '–'}</td>
                      <td className="py-1 pr-2">{r.beoordeling.rachel != null ? `${nl(r.beoordeling.rachel)}★` : '–'}</td>
                      <td className="py-1 pr-2">{r.aantal_keer_gegeten}×</td>
                      <td className="py-1">{r.laatst_gegeten || '–'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
