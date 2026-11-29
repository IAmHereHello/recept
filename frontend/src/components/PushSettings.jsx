import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { pushSupported, pushStatus, enablePush, disablePush, sendTestPush } from '../lib/push'
import { Bell, BellOff, Send, Loader2 } from 'lucide-react'

const btn = 'flex items-center gap-1.5 px-3 py-2 rounded-lg text-sm font-medium transition disabled:opacity-50'

// Instellingen > Meldingen: per device on/off + test, the list of subscribed
// phones, and the default reminder times.
export function PushSettings() {
  const [status, setStatus] = useState(null)
  const [busy, setBusy] = useState(null)
  const [message, setMessage] = useState(null) // { ok, text }
  const [devices, setDevices] = useState([])
  const [times, setTimes] = useState(null)
  const [timesSaved, setTimesSaved] = useState(false)
  const supported = pushSupported()

  async function refresh() {
    try {
      setStatus(await pushStatus())
    } catch (e) {
      setStatus({ aangemeld: false, permission: 'error' })
      setMessage({ ok: false, text: e.message })
    }
    api.getFreezerPlan().then(p => setDevices(p.apparaten)).catch(() => {})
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
              {busy === 'aan' ? <Loader2 size={14} className="animate-spin" /> : <Bell size={14} />}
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
              {busy === 'test' ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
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

      {times && (
        <div className="mt-4">
          <div className="text-xs font-semibold uppercase tracking-wide text-gray-500 mb-1">Standaardtijden meldingen</div>
          <div className="grid grid-cols-2 gap-3">
            <label className="text-sm text-gray-700">
              Uithalen (avond ervoor)
              <input type="time" value={times.uithalen} onChange={e => setTimes(t => ({ ...t, uithalen: e.target.value }))}
                className="mt-1 w-full border border-gray-200 rounded-lg px-2 py-1.5 text-sm" />
            </label>
            <label className="text-sm text-gray-700">
              Invriezen (kookdag)
              <input type="time" value={times.invriezen} onChange={e => setTimes(t => ({ ...t, invriezen: e.target.value }))}
                className="mt-1 w-full border border-gray-200 rounded-lg px-2 py-1.5 text-sm" />
            </label>
          </div>
          <label className="block text-sm text-gray-700 mt-3">
            Melding klaarzetten voor morgen
            <input type="time" value={times.klaarzetten || '21:00'} onChange={e => setTimes(t => ({ ...t, klaarzetten: e.target.value }))}
              className="mt-1 w-full border border-gray-200 rounded-lg px-2 py-1.5 text-sm" />
          </label>
          <button onClick={saveTimes} className={`${btn} mt-2 border border-gray-300 text-gray-700 hover:bg-white`}>
            {timesSaved ? 'Opgeslagen' : 'Tijden opslaan'}
          </button>
        </div>
      )}
    </div>
  )
}
