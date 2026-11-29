import { api } from './api'

// Push notifications for this device. Needs https (the app is opened via
// recept.rubricmaker.party), a service worker and the Notification API.

export function pushSupported() {
  return typeof window !== 'undefined' && window.isSecureContext &&
    'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
}

function keyToBytes(base64url) {
  const pad = '='.repeat((4 - (base64url.length % 4)) % 4)
  const raw = atob((base64url + pad).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, c => c.charCodeAt(0))
}

export function deviceName(person) {
  const ua = navigator.userAgent || ''
  const os = /Android/i.test(ua) ? 'Android' : /iPhone|iPad/i.test(ua) ? 'iPhone' : /Windows/i.test(ua) ? 'Windows' : /Mac/i.test(ua) ? 'Mac' : 'Apparaat'
  const browser = /SamsungBrowser/i.test(ua) ? 'Samsung Internet' : /Edg\//i.test(ua) ? 'Edge' : /Firefox/i.test(ua) ? 'Firefox' : /Chrome/i.test(ua) ? 'Chrome' : /Safari/i.test(ua) ? 'Safari' : ''
  const who = person ? `${person[0].toUpperCase()}${person.slice(1)}: ` : ''
  return `${who}${os}${browser ? ' ' + browser : ''}`
}

async function registration() {
  return navigator.serviceWorker.ready
}

export async function currentSubscription() {
  if (!pushSupported()) return null
  const reg = await registration()
  return reg.pushManager.getSubscription()
}

// Returns { aangemeld, permission } for this device.
export async function pushStatus() {
  if (!pushSupported()) return { aangemeld: false, permission: 'unsupported' }
  const sub = await currentSubscription()
  if (!sub) return { aangemeld: false, permission: Notification.permission }
  const check = await api.checkPushDevice(sub.endpoint)
  return { ...check, permission: Notification.permission }
}

export async function enablePush(person) {
  const permission = await Notification.requestPermission()
  if (permission !== 'granted') {
    throw new Error(permission === 'denied'
      ? 'Meldingen zijn geblokkeerd. Zet ze aan via de app-info van ReceptApp in Android (Meldingen).'
      : 'Geen toestemming gekregen.')
  }
  const { public_key: publicKey } = await api.getPushKey()
  const reg = await registration()
  let sub = await reg.pushManager.getSubscription()
  const oldEndpoint = sub?.endpoint
  if (sub) await sub.unsubscribe() // fresh subscription with the server's current key
  sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(publicKey) })
  await api.subscribePush({ ...sub.toJSON(), persoon: person || null, naam: deviceName(person), oud_endpoint: oldEndpoint !== sub.endpoint ? oldEndpoint : undefined })
  return sub
}

export async function disablePush() {
  const sub = await currentSubscription()
  if (!sub) return
  await api.unsubscribePush(sub.endpoint).catch(() => {})
  await sub.unsubscribe()
}

export async function sendTestPush() {
  const sub = await currentSubscription()
  if (!sub) throw new Error('Dit apparaat is niet aangemeld.')
  return api.testPush(sub.endpoint)
}
