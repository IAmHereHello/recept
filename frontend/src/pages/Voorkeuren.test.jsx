import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Voorkeuren } from './Voorkeuren'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: {
    getPreferences: vi.fn(), createPreference: vi.fn(), updatePreference: vi.fn(), deletePreference: vi.fn(),
  },
}))

const PREFS = {
  niet_eten: [{ id: 1, kind: 'niet_eten', text: 'Geen spruitjes', who: 'beiden', noted_on: '2026-11-28' }],
  geleerd: [],
}

describe('Voorkeuren', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getPreferences.mockResolvedValue(PREFS)
  })

  it('shows both lists', async () => {
    render(<MemoryRouter><Voorkeuren /></MemoryRouter>)
    expect(await screen.findByText('Geen spruitjes')).toBeInTheDocument()
    expect(within(screen.getByTestId('voorkeuren-geleerd')).getByText('Nog niets.')).toBeInTheDocument()
  })

  it('adds a learned preference with who', async () => {
    api.createPreference.mockResolvedValue({})
    const user = userEvent.setup()
    render(<MemoryRouter><Voorkeuren /></MemoryRouter>)
    const section = within(await screen.findByTestId('voorkeuren-geleerd'))
    fireEvent.change(section.getByLabelText('Tekst'), { target: { value: 'Rachel: vindt koriander te overheersend' } })
    await user.selectOptions(section.getByLabelText('Wie'), 'rachel')
    await user.click(section.getByRole('button', { name: 'Toevoegen' }))
    expect(api.createPreference).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'geleerd', text: 'Rachel: vindt koriander te overheersend', who: 'rachel',
    }))
  })

  it('deletes only after an inline confirmation (no browser dialog)', async () => {
    api.deletePreference.mockResolvedValue(null)
    const user = userEvent.setup()
    render(<MemoryRouter><Voorkeuren /></MemoryRouter>)
    await screen.findByText('Geen spruitjes')
    await user.click(screen.getByRole('button', { name: 'Verwijderen' }))
    expect(api.deletePreference).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Ja, verwijderen' }))
    expect(api.deletePreference).toHaveBeenCalledWith(1)
  })
})
