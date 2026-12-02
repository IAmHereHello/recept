import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { PushSettings } from './PushSettings'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: {
    getFreezerPlan: vi.fn(),
    getReminderSettings: vi.fn(),
    updateReminderSettings: vi.fn(),
    getNotificationKinds: vi.fn(),
    setNotificationKind: vi.fn(),
  },
}))
vi.mock('../lib/push', () => ({
  pushSupported: () => true,
  pushStatus: vi.fn(async () => ({ aangemeld: true, naam: 'Michael: Android Chrome', permission: 'granted' })),
  currentSubscription: vi.fn(async () => ({ endpoint: 'https://push/abc' })),
  enablePush: vi.fn(), disablePush: vi.fn(), sendTestPush: vi.fn(),
}))

const KINDS = [
  ['invriezen', 'Invriezen', 'invriezen'], ['uithalen', 'Uithalen', 'uithalen'],
  ['klaarzetten', 'Klaarzetten voor morgen', 'klaarzetten'],
  ['beoordelen_ontbijt', 'Beoordelen ontbijt', 'beoordelen_ontbijt'],
  ['beoordelen_lunch', 'Beoordelen lunch', 'beoordelen_lunch'],
  ['beoordelen_diner', 'Beoordelen diner', 'beoordelen_diner'],
].map(([soort, naam, tijd]) => ({ soort, naam, uitleg: '', tijd_instelling: tijd, aan: true }))

describe('PushSettings', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getFreezerPlan.mockResolvedValue({ apparaten: [] })
    api.getReminderSettings.mockResolvedValue({ uithalen: '20:00', invriezen: '21:00', klaarzetten: '21:00',
      beoordelen_ontbijt: '10:00', beoordelen_lunch: '14:00', beoordelen_diner: '20:30', beoordelen_snack: '16:00' })
    api.getNotificationKinds.mockResolvedValue({ aangemeld: true, soorten: KINDS })
  })

  it('lists every kind from the server with a switch (default on) and editable times', async () => {
    render(<PushSettings />)
    const switches = await screen.findAllByRole('switch')
    expect(switches).toHaveLength(6)
    switches.forEach(s => expect(s).toHaveAttribute('aria-checked', 'true'))
    expect(api.getNotificationKinds).toHaveBeenCalledWith('https://push/abc')
    expect(screen.getByLabelText('Tijd Beoordelen diner')).toHaveValue('20:30')
    expect(screen.getByLabelText('Tijd snack')).toHaveValue('16:00')
  })

  it('switching a kind off saves it for this device', async () => {
    api.setNotificationKind.mockResolvedValue({
      soorten: KINDS.map(k => (k.soort === 'beoordelen_lunch' ? { ...k, aan: false } : k)) })
    render(<PushSettings />)
    await userEvent.click(await screen.findByRole('switch', { name: 'Beoordelen lunch' }))
    expect(api.setNotificationKind).toHaveBeenCalledWith('https://push/abc', 'beoordelen_lunch', false)
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Beoordelen lunch' }))
      .toHaveAttribute('aria-checked', 'false'))
  })
})
