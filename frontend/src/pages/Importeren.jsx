import { useState } from 'react'
import { Link, NavLink, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { CheckCircle2, AlertTriangle } from 'lucide-react'
import { Spinner } from '../components/motion'

// One textarea + one button per kind, so Claude (in Chrome) can paste a whole
// recipe / week plan as JSON instead of filling the form field by field.
const KINDS = {
  recept: {
    label: 'Recept',
    help: 'Eén recept-object, een lijst recepten, of {"recepten": [...]}. Bestaat de titel al, dan wordt het bestaande recept gebruikt. Vlaggen: vegetarisch, veganistisch, bijgerecht, bakken, advent, invriesbaar (true/false).',
    example: {
      titel: 'Kip teriyaki met rijst',
      beschrijving: 'Snelle doordeweekse schotel.',
      porties: 4,
      kcal_per_portie: 610,
      eiwit_per_portie: 42,
      tijd_min: 35,
      tags: ['diner', 'meal-prep', 'meeneembaar-magnetron'],
      bron_url: 'https://www.voorbeeld.nl/kip-teriyaki',
      ingredienten: [
        { naam: 'kipdijfilet', hoeveelheid: 600, eenheid: 'g' },
        { naam: 'zilvervliesrijst', hoeveelheid: 300, eenheid: 'g' },
        { naam: 'sojasaus', hoeveelheid: 4, eenheid: 'el' },
      ],
      stappen: ['Kook de rijst.', { tekst: 'Marineer de kip.', wachttijd_min: 15 }, 'Bak de kip en serveer.'],
    },
  },
  planning: {
    label: 'Weekplanning',
    help: 'Een week loopt van zondag t/m zaterdag. Per dag de vakken ontbijt, lunch, diner, snack. Eén gerecht voor allebei: een object met recept en porties voor michael en rachel (ontbreekt = 1). Eet iemand iets anders, geef dan een lijst gerechten: het eerste gerecht zonder "wie" is het gedeelde gerecht, gerechten met "wie" (michael, rachel of beiden) zijn voor die persoon alleen, met "porties". Uit de vriezer: "vriezer" (naam) of "vriezer_id" in plaats van "recept". Ergens anders eten: "elders" met een omschrijving, "wie" en optioneel een geschatte "kcal" (zonder "wie" geldt het voor allebei). Een vak opnieuw importeren met een gedeeld gerecht vervangt ook de eigen gerechten; alleen "wie"-gerechten wijzigen alleen die persoon. Vastgezette vakken worden niet aangepast. "leegmaken": true haalt eerst de rest van de week weg.',
    example: {
      week_start: '2026-11-29',
      dagen: [
        {
          datum: '2026-11-29',
          ontbijt: { recept: 'Overnight oats', michael: 1, rachel: 0.75 },
          diner: { recept: 'Kip teriyaki met rijst', michael: 1.5, rachel: 1, bijgerechten: [] },
        },
        {
          datum: '2026-11-30',
          lunch: [
            { recept: 'Kip teriyaki met rijst', michael: 1, rachel: 0 },
            { vriezer: 'Bami goreng', wie: 'rachel', porties: 1 },
          ],
          diner: [
            { recept: 'Pasta pesto', michael: 1.5, rachel: 0 },
            { elders: 'Etentje met collega\'s', wie: 'rachel', kcal: 900 },
          ],
        },
      ],
    },
  },
  beoordelingen: {
    label: 'Beoordelingen',
    help: 'Sterren per persoon, 1 t/m 5 in stappen van 0,5, voor een recept op de dag dat het gegeten is.',
    example: {
      beoordelingen: [{ recept: 'Kip teriyaki met rijst', datum: '2026-11-24', michael: 4, rachel: 3.5 }],
    },
  },
  voorkeuren: {
    label: 'Voorkeuren',
    help: 'soort is "niet_eten" (harde regel) of "geleerd" (zachte voorkeur). wie is michael, rachel of beiden.',
    example: {
      voorkeuren: [{ soort: 'geleerd', tekst: 'Rachel: vindt koriander te overheersend', wie: 'rachel', datum: '2026-11-28' }],
    },
  },
  punten: {
    label: 'Punten',
    help: 'soort is "weekmenu" (week_start = de zondag, dagen_volgens_plan 0 t/m 7; een nieuwe import voor dezelfde persoon en week vervangt de oude) of de naam van een activiteit (met datum, optioneel notitie; "omschrijving" verplicht bij Bruiloft-taak afgerond). persoon is michael of rachel.',
    example: {
      punten: [
        { soort: 'weekmenu', persoon: 'michael', week_start: '2026-11-29', dagen_volgens_plan: 6 },
        { soort: 'weekmenu', persoon: 'rachel', week_start: '2026-11-29', dagen_volgens_plan: 5 },
        { soort: 'Sportschool', persoon: 'rachel', datum: '2026-11-27', notitie: 'beentraining' },
        { soort: 'Bruiloft-taak afgerond', persoon: 'michael', datum: '2026-11-27', omschrijving: 'DJ geboekt' },
      ],
    },
  },
  catalogus: {
    label: 'Catalogus',
    help: 'Ingrediënten met afdeling, "meestal in huis" en AH-product. Alleen naam is verplicht. Bestaande ingrediënten (ook via een andere naam) worden bijgewerkt, alleen met de velden die erin staan. ah_eenheid is g, kg, ml, l of stuks (per stuk: ah_hoeveelheid 1, ah_eenheid stuks). "ah_id": null haalt de AH-koppeling weg. Optioneel "andere_namen": ["scharrel kipfilet"] koppelt namen aan dit ingrediënt.',
    example: {
      ingredienten: [
        { naam: 'kipfilet', afdeling: 'Vlees en vis', meestal_in_huis: false, ah_id: 531825, ah_naam: 'AH Scharrel kipfilet', ah_hoeveelheid: 800, ah_eenheid: 'g', ah_prijs: 9.99 },
        { naam: 'olijfolie', afdeling: 'Olie azijn en bakken', meestal_in_huis: true, ah_id: 54443, ah_naam: 'AH Olijfolie mild', ah_hoeveelheid: 500, ah_eenheid: 'ml' },
      ],
    },
  },
  schema: {
    label: 'Workoutschema',
    help: 'Een volledig schema voor één persoon; het wordt het actieve schema (het vorige blijft bewaard met logboek). soort is "kracht" (sets, herhalingen als "8-12" of 10, gewicht in kg of leeg voor lichaamsgewicht, rust in seconden, standaard 90, 0-2 alternatieven) of "cardio" (minuten, rol "warming-up" of "afsluiter", optioneel afstand in km). Alleen iets aanpassen in het actieve schema: "bijwerken": true en per oefening de huidige naam als sleutel.',
    example: {
      persoon: 'rachel', naam: 'Schema december', startdatum: '2026-12-01',
      workouts: [
        { code: 'A', naam: 'Hele lichaam A', onderdelen: [
          { soort: 'cardio', naam: 'Fiets', minuten: 10, rol: 'warming-up' },
          { soort: 'kracht', naam: 'Leg press', uitleg: 'Voeten op heupbreedte, knieën niet op slot.', video: 'https://www.youtube.com/watch?v=...', sets: 3, herhalingen: '10-12', gewicht: 40, rust: 90,
            alternatieven: [{ naam: 'Goblet squat', uitleg: 'Dumbbell voor de borst.', video: 'https://www.youtube.com/watch?v=...', gewicht: 8 }] },
        ] },
      ],
    },
  },
  kookplan: {
    label: 'Kookplan',
    help: 'Kookmomenten per datum. soort is "koken" of "klaarzetten"; recept is de titel of het id; porties is het totaal om te maken. verdeling: bestemming "vandaag" + vak, "bakje" + datum + vak, "vriezer" + datum (+ optioneel vak) of "over", elk met porties voor michael en rachel. Samen niet meer dan het totaal (minder mag: het verschil is over). Zelfde datum + recept + soort = bijwerken. Een vriezer-bestemming maakt vanzelf de invriezen- en uithalen-herinneringen. Een kookmoment weghalen: zelfde datum, recept en soort met "verwijderen": true. Met "vervang_dagen": true worden andere kookmomenten op dezelfde datums weggehaald.',
    example: {
      kookplan: [
        { datum: '2026-11-29', soort: 'koken', recept: 'Chili con carne met rijst', porties: 10,
          verdeling: [
            { bestemming: 'vandaag', vak: 'diner', michael: 1.75, rachel: 1.5 },
            { bestemming: 'bakje', datum: '2026-11-30', vak: 'diner', michael: 1.75, rachel: 1.5 },
            { bestemming: 'vriezer', datum: '2026-12-02', vak: 'diner', michael: 1.75, rachel: 1.5 },
          ] },
        { datum: '2026-11-29', soort: 'klaarzetten', recept: 'Overnight oats met kwark en banaan', porties: 2.75, notitie: 'voor maandagochtend',
          verdeling: [{ bestemming: 'bakje', datum: '2026-11-30', vak: 'ontbijt', michael: 1.5, rachel: 1.25 }] },
      ],
    },
  },
  vriezerplan: {
    label: 'Vriezerplan',
    help: 'Herinneringen om iets in te vriezen of uit de vriezer te halen. soort is "invriezen" of "uithalen"; recept is de titel of het id. tijd mag weg (dan de standaardtijd: uithalen 20:00, invriezen 21:00, instelbaar bij Instellingen), tekst mag weg (dan een standaardtekst). voor (datum + vak) is optioneel. Zelfde soort, recept en datum = bijwerken. Een tijdstip in het verleden geeft een waarschuwing en wordt niet verstuurd.',
    example: {
      herinneringen: [
        { soort: 'invriezen', recept: 'Chili con carne met rijst', porties: 3.25, datum: '2026-11-29', tijd: '21:00', tekst: 'Zet 3¼ porties chili in de vriezer voor woensdag' },
        { soort: 'uithalen', recept: 'Chili con carne met rijst', porties: 3.25, datum: '2026-12-01', tijd: '20:00', voor: { datum: '2026-12-02', vak: 'diner' } },
      ],
    },
  },
  vriezervoorraad: {
    label: 'Vriezervoorraad',
    help: 'Wat er in de vriezer ligt: gerechten (porties) en losse ingrediënten (hoeveelheid + eenheid g, ml of stuk). soort is "gerecht" (standaard) of "ingredient". kcal_per_portie en eiwit_per_portie zijn optioneel; "geschat": true als het een schatting is. Met recept (titel) of recept_id komen kcal en houdbaarheid uit het recept. ingevroren ontbreekt = vandaag; houdbaar_tot ontbreekt = ingevroren plus de vriestijd van het recept, anders 3 maanden. Zelfde naam, soort en ingevroren = bijwerken (alleen de velden die erin staan). Weghalen: zelfde naam, soort en ingevroren met "verwijderen": true.',
    example: {
      vriezervoorraad: [
        { naam: 'Bami', soort: 'gerecht', porties: 4, kcal_per_portie: 550, eiwit_per_portie: 30, geschat: true, ingevroren: '2026-11-20', houdbaar_tot: '2027-02-20', recept: 'Bami goreng' },
        { naam: 'Kipfilet', soort: 'ingredient', hoeveelheid: 400, eenheid: 'g', ingevroren: '2026-11-21' },
      ],
    },
  },
  oefenvoorkeuren: {
    label: 'Oefenvoorkeuren',
    help: 'soort is "fijn" of "liever_niet", wie is michael of rachel. Een tekst die er al staat wordt overgeslagen.',
    example: {
      voorkeuren: [{ soort: 'fijn', tekst: 'Rachel: vindt het kabelstation fijn', wie: 'rachel' }],
    },
  },
}

function ResultList({ title, items }) {
  if (!items?.length) return null
  return (
    <div className="mt-2">
      <div className="text-xs font-semibold uppercase tracking-wide opacity-70">{title}</div>
      <ul className="list-disc pl-5 text-sm">
        {items.map((t, i) => <li key={i}>{t}</li>)}
      </ul>
    </div>
  )
}

export function Importeren() {
  const { soort = 'recept' } = useParams()
  const kind = KINDS[soort] ? soort : 'recept'
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)

  async function doImport() {
    setResult(null)
    let payload
    try {
      payload = JSON.parse(text)
    } catch (e) {
      setResult({ ok: false, samenvatting: 'Ongeldige JSON, niets geïmporteerd.', fouten: [e.message] })
      return
    }
    setBusy(true)
    try {
      setResult(await api.importJson(kind, payload))
    } catch (e) {
      setResult({ ok: false, samenvatting: 'Importeren mislukt, niets geïmporteerd.', fouten: [e.message] })
    } finally {
      setBusy(false)
    }
  }

  const recipeLinks = (result?.items || []).filter(i => i.url)

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-4">Importeren</h1>

      <div className="flex gap-2 mb-4 flex-wrap">
        {Object.entries(KINDS).map(([key, k]) => (
          <NavLink
            key={key}
            to={`/importeren/${key}`}
            onClick={() => { setResult(null); setText('') }}
            className={() => `px-3 py-1.5 rounded-full text-sm border transition ${key === kind ? 'bg-green-600 border-green-600 text-white' : 'border-gray-200 text-gray-600 hover:bg-gray-50'}`}
          >
            {k.label}
          </NavLink>
        ))}
      </div>

      <p className="text-sm text-gray-600 mb-2">{KINDS[kind].help}</p>
      <textarea
        id="import-json"
        aria-label={`JSON ${KINDS[kind].label}`}
        value={text}
        onChange={e => setText(e.target.value)}
        rows={14}
        spellCheck={false}
        placeholder={JSON.stringify(KINDS[kind].example, null, 2)}
        className="w-full border border-gray-200 rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-green-500"
      />
      <div className="flex gap-2 mt-2">
        <button
          id="import-button"
          onClick={doImport}
          disabled={busy || !text.trim()}
          className="flex items-center gap-2 bg-green-600 text-white px-4 py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition"
        >
          {busy && <Spinner size={14} />} Importeren
        </button>
        <button
          onClick={() => { setText(JSON.stringify(KINDS[kind].example, null, 2)); setResult(null) }}
          className="px-3 py-2.5 rounded-xl text-sm text-gray-600 border border-gray-200 hover:bg-gray-50"
        >
          Voorbeeld invullen
        </button>
      </div>

      {result && (
        <div
          id="import-result"
          data-import-status={result.ok ? 'ok' : 'fout'}
          role="status"
          className={`mt-4 rounded-xl border p-3 ${result.ok ? 'bg-green-50 border-green-200 text-green-800' : 'bg-red-50 border-red-200 text-red-800'}`}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            {result.ok ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
            {result.samenvatting}
          </div>
          <ResultList title="Fouten" items={result.fouten} />
          <ResultList title="Aangemaakt" items={result.aangemaakt} />
          <ResultList title="Bestond al (bestaande gebruikt)" items={result.bestaand} />
          <ResultList title="Bijgewerkt" items={result.bijgewerkt} />
          <ResultList title="Overgeslagen" items={result.overgeslagen} />
          <ResultList title="Waarschuwingen" items={result.waarschuwingen} />
          {recipeLinks.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-2">
              {recipeLinks.map(i => (
                <Link key={i.id} to={i.url} className="text-sm underline">{i.titel}</Link>
              ))}
            </div>
          )}
          {result.ok && kind === 'punten' && (
            <Link to="/punten" className="mt-2 inline-block text-sm underline">Naar de punten</Link>
          )}
          {result.ok && kind === 'catalogus' && (
            <Link to="/boodschappen/catalogus" className="mt-2 inline-block text-sm underline">Naar de catalogus</Link>
          )}
          {result.ok && kind === 'kookplan' && (
            <Link to="/" className="mt-2 inline-block text-sm underline">Naar Home</Link>
          )}
          {result.ok && kind === 'vriezervoorraad' && (
            <Link to="/vriezer" className="mt-2 inline-block text-sm underline">Naar de vriezer</Link>
          )}
          {result.ok && kind === 'vriezerplan' && (
            <Link to="/vriezer" className="mt-2 inline-block text-sm underline">Naar het vriezerplan</Link>
          )}
          {result.ok && kind === 'oefenvoorkeuren' && (
            <Link to="/fitness/oefenvoorkeuren" className="mt-2 inline-block text-sm underline">Naar de oefenvoorkeuren</Link>
          )}
          {result.ok && kind === 'planning' && result.week_start && (
            <Link to="/plan" className="mt-2 inline-block text-sm underline">Naar de planner</Link>
          )}
        </div>
      )}
    </div>
  )
}
