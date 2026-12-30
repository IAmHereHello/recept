import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { pushSupported, pushStatus, enablePush, disablePush, sendTestPush, currentSubscription } from '../lib/push'
import { Bell, BellOff, Send } from 'lucide-react'
import { MorphText, Spinner } from './motion'

const btn = 'flex items-center gap-1.5 px-3 py-2 rounded-lg text-sm font-medium transition disabled:opacity-50'

// Instellingen > Meldingen: per device on/off + test, the list of subscribed
// phones, and per kind of notification an on/off switch for this device with
// its time (times are shared by both phones).
export function PushSettings() {
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(null)
  const [message, setMessage] = useState(null) // { ok, text }
  const [devices, setDevices] = useState([])
  const [times, setTimes] = useState(null)
  const [timesSaved, setTimesSaved] = useState(false)
  const [kinds, setKinds] = useState(null) // [{ soort, naam, uitleg, tijd_instelling, aan }]
  const [endpoint, setEndpoint] = useState(null)
  const supported = pushSupported()

  async function refresh() {
    try {
      setStatus(await pushStatus())
    } catch (e) {
      setStatus({ aangemeld: false, permission: 'error' })
      setMessage({ ok: false, text: e.message })
    }
    api.getFreezerPlan().then(p => setDevices(p.apparaten)).catch(() => {})
    // The list of kinds comes from the server, so new kinds appear here by themselves.
    try {
      const sub = await currentSubscription()
      setEndpoint(sub?.endpoint || null)
      const res = await api.getNotificationKinds(sub?.endpoint || null)
      setKinds(res.soorten)
    } catch {
      setKinds(k => k || [])
    }
  }

  async function toggleKind(kind) {
    if (!endpoint) return
    const res = await api.setNotificationKind(endpoint, kind.soort, !kind.aan)
    setKinds(res.soorten)
  }

  useEffect(() => {
    refresh()
    api.getReminderSettings().then(setTimes).catch(() => {})
  }, [])

  async function run(name, fn) {
    setBusy(name)
    setMessage(null)
    try {
      const text = await fn()
      setMessage({ ok: true, text })
    } catch (e) {
      setMessage({ ok: false, text: e.message })
    } finally {
      setBusy(null)
      refresh()
    }
  }

  async function saveTimes() {
    setTimes(await api.updateReminderSettings(times))
    setTimesSaved(true)
    setTimeout(() => setTimesSaved(false), 2000)
  }

  return (
    <div className="mt-8 pt-6 border-t border-gray-100" id="meldingen">
      <h2 className="text-sm font-semibold text-gray-900 mb-2">Meldingen</h2>
      {!supported ? (
        <p className="text-sm text-amber-700 bg-amber-50 rounded-lg p-3">
          Meldingen werken hier niet. Open de app via https://recept.rubricmaker.party (de geïnstalleerde app op je telefoon).
        </p>
      ) : (
        <>
          <p className="text-sm text-gray-600 mb-3" data-testid="push-status">
            {status == null ? 'Controleren…'
              : status.aangemeld ? `Dit apparaat is aangemeld${status.naam ? ` (${status.naam})` : ''}.`
                : status.permission === 'denied' ? 'Meldingen zijn geblokkeerd voor deze app. Zet ze aan in Android: app-info van ReceptApp > Meldingen.'
                  : 'Dit apparaat is niet aangemeld.'}
          </p>
          {!getUser() && (
            <p className="text-xs text-amber-700 mb-2">Kies hierboven eerst wie je bent, dan staat je naam bij dit apparaat.</p>
          )}
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => run('aan', async () => { await enablePush(getUser()); return 'Meldingen staan aan op dit apparaat.' })}
              disabled={busy != null}
              className={`${btn} bg-green-600 text-white hover:bg-green-700`}
            >
              {busy === 'aan' ? <Spinner size={14} /> : <Bell size={14} />}
              Meldingen aanzetten
            </button>
            <button
              onClick={() => run('test', async () => {
                const r = await sendTestPush()
                if (!r.gelukt) throw new Error('Versturen mislukt. Zet meldingen opnieuw aan.')
                return 'Testmelding verstuurd. Hij zou binnen een paar seconden moeten verschijnen.'
              })}
              disabled={busy != null || !status?.aangemeld}
              className={`${btn} border border-gray-300 text-gray-700 hover:bg-white`}
            >
              {busy === 'test' ? <Spinner size={14} /> : <Send size={14} />}
              Testmelding sturen
            </button>
            <button
              onClick={() => run('uit', async () => { await disablePush(); return 'Meldingen staan uit op dit apparaat.' })}
              disabled={busy != null || !status?.aangemeld}
              className={`${btn} border border-gray-300 text-gray-700 hover:bg-white`}
            >
              <BellOff size={14} /> Meldingen uitzetten
            </button>
          </div>
        </>
      )}
      {message && (
        <p className={`text-xs mt-2 ${message.ok ? 'text-green-700' : 'text-red-600'}`} role="status">{message.text}</p>
      )}

      <div className="mt-4">
        <div className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">Aangemelde apparaten</div>
        {devices.length === 0 ? (
          <p className="text-sm text-gray-400 italic">Nog geen.</p>
        ) : (
          <ul className="text-sm text-gray-700 space-y-0.5">
            {devices.map(d => (
              <li key={d.id}>
                {d.naam || 'Apparaat'}
                <span className="text-xs text-gray-400"> · sinds {d.aangemeld_op?.slice(0, 10)}
                  {d.laatste_fout ? ' · laatste poging mislukt' : ''}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {kinds && kinds.length > 0 && (
        <div className="mt-4" data-testid="meldingsoorten">
          <div className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">Soorten meldingen op dit apparaat</div>
          {!status?.aangemeld && (
            <p className="text-xs text-gray-500 mb-1">Zet eerst meldingen aan op dit apparaat; daarna kun je hier per soort kiezen.</p>
          )}
          <ul className="divide-y divide-gray-100">
            {kinds.map(kind => (
              <li key={kind.soort} className="py-2 flex items-center gap-3">
                <div className="flex-1 min-w-0">
                  <div className="text-sm text-gray-800">{kind.naam}</div>
                  <div className="text-xs text-gray-400">{kind.uitleg}</div>
                </div>
                {kind.tijd_instelling && times && (
                  <input
                    type="time"
                    aria-label={`Tijd ${kind.naam}`}
                    value={times[kind.tijd_instelling] || ''}
                    onChange={e => setTimes(t => ({ ...t, [kind.tijd_instelling]: e.target.value }))}
                    className="w-24 border border-gray-200 rounded-lg px-2 py-1 text-sm"
                  />
                )}
                <button
                  type="button"
                  role="switch"
                  aria-checked={kind.aan}
                  aria-label={kind.naam}
                  disabled={!status?.aangemeld}
                  onClick={() => toggleKind(kind)}
                  className={`relative w-11 h-6 rounded-full transition shrink-0 disabled:opacity-40 ${kind.aan ? 'bg-green-600' : 'bg-gray-300'}`}
                >
                  <span className={`absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-all ${kind.aan ? 'left-[22px]' : 'left-0.5'}`} />
                </button>
              </li>
            ))}
          </ul>
          {times && (
            <>
              <label className="flex items-center gap-3 py-2 text-sm text-gray-800">
                <span className="flex-1">Snack: pop-up vanaf <span className="block text-xs text-gray-400">Bij snacks komt geen melding, alleen de pop-up bij openen van de app</span></span>
                <input type="time" aria-label="Tijd snack" value={times.beoordelen_snack || '16:00'}
                  onChange={e => setTimes(t => ({ ...t, beoordelen_snack: e.target.value }))}
                  className="w-24 border border-gray-200 rounded-lg px-2 py-1 text-sm" />
              </label>
              <p className="text-xs text-gray-400">Tijden gelden voor beide telefoons. Aan/uit geldt alleen voor dit apparaat.</p>
              <button onClick={saveTimes} className={`${btn} mt-2 border border-gray-300 text-gray-700 hover:bg-white`}>
                <MorphText text={timesSaved ? 'Opgeslagen ✓' : 'Tijden opslaan'} />
              </button>
            </>
          )}
        </div>
      )}
    </div>
  )
}
