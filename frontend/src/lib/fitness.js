// Shared helpers for the fitness pages: names, number formatting, the rest
// timer (kept in localStorage so it survives closing the app) and the
// end-of-rest signal (vibrate + short beep, only where the phone allows it).
import { getUser } from './user'

export const PEOPLE = ['michael', 'rachel']
export const NAMES = { michael: 'Michael', rachel: 'Rachel' }
export const COLORS = { michael: '#16a34a', rachel: '#9333ea' }

export function devicePerson() {
  const u = getUser()
  return PEOPLE.includes(u) ? u : 'michael'
}

export function fmtNum(n) {
  if (n == null || n === '') return ''
  return Number(n).toLocaleString('nl-NL', { maximumFractionDigits: 2 })
}

// "42,5 kg" or "lichaamsgewicht"
export function fmtWeight(kg) {
  return kg == null ? 'lichaamsgewicht' : `${fmtNum(kg)} kg`
}

// "40 × 12" / "12" (body weight)
export function fmtSet(s) {
  return s.gewicht == null ? `${s.herhalingen ?? '–'}` : `${fmtNum(s.gewicht)} × ${s.herhalingen ?? '–'}`
}

export function parseNum(text) {
  const v = parseFloat(String(text).replace(',', '.'))
  return Number.isFinite(v) ? v : null
}

export function roundHalf(v) {
  return Math.round(v * 2) / 2
}

export function fmtClock(seconds) {
  const s = Math.max(0, Math.ceil(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

// ---------------------------------------------------------------- rest timer

const restKey = id => `receptapp_rest_${id}`

export function loadRest(sessionId) {
  try {
    const raw = localStorage.getItem(restKey(sessionId))
    if (!raw) return null
    const t = JSON.parse(raw)
    return t.endsAt > Date.now() ? t : null
  } catch {
    return null
  }
}

export function saveRest(sessionId, timer) {
  try {
    if (timer) localStorage.setItem(restKey(sessionId), JSON.stringify(timer))
    else localStorage.removeItem(restKey(sessionId))
  } catch {
    // private mode / storage blocked: the timer still works while the page is open
  }
}

// ---------------------------------------------------------------- signal

let audioCtx = null

// Call from a tap (user gesture), so the browser allows sound later on.
export function unlockAudio() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!Ctx) return
    if (!audioCtx) audioCtx = new Ctx()
    if (audioCtx.state === 'suspended') audioCtx.resume()
  } catch {
    audioCtx = null
  }
}

export function restDoneSignal() {
  try {
    if (navigator.vibrate) navigator.vibrate([300, 150, 300])
  } catch { /* not allowed: no vibration */ }
  try {
    if (!audioCtx) return
    const t0 = audioCtx.currentTime
    for (const offset of [0, 0.3]) {
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.frequency.value = 880
      gain.gain.setValueAtTime(0.25, t0 + offset)
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + offset + 0.2)
      osc.connect(gain).connect(audioCtx.destination)
      osc.start(t0 + offset)
      osc.stop(t0 + offset + 0.22)
    }
  } catch { /* no sound */ }
}
