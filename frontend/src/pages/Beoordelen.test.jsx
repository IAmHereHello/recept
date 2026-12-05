import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Beoordelen } from './Beoordelen'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: { getOpenRatings: vi.fn(), rateRequest: vi.fn(), notEaten: vi.fn(),
    getQuickRatings: vi.fn(() => Promise.resolve({ items: [] })), quickRate: vi.fn(), hideQuickRating: vi.fn() },
}))

const ITEMS = [
  { id: 1, recept: 'Couscoussalade', eetmoment: 'vandaag lunch', eet_datum: '2026-11-30', eet_vak: 'lunch' },
  { id: 2, recept: 'Pasta pesto', eetmoment: 'vandaag lunch', eet_datum: '2026-11-30', eet_vak: 'lunch' },
]

function renderAt(url) {
  return render(<MemoryRouter initialEntries={[url]}><Beoordelen /></MemoryRouter>)
}

describe('Beoordelen', () => {
  beforeEach(() => { localStorage.clear(); vi.clearAllMocks() })

  it('shows all dishes of the moment from the notification on one screen', async () => {
    api.getOpenRatings.mockResolvedValue({ persoon: 'michael', items: ITEMS, andere_open: 0 })
    renderAt('/beoordelen?persoon=michael&datum=2026-11-30&vak=lunch')
    expect(await screen.findByText('Couscoussalade')).toBeInTheDocument()
    expect(screen.getByText('Pasta pesto')).toBeInTheDocument()
    expect(api.getOpenRatings).toHaveBeenCalledWith('michael', '2026-11-30', 'lunch')
    expect(screen.getAllByRole('button', { name: 'Niet gegeten' })).toHaveLength(2)
  })

  it('saves stars for one dish and "niet gegeten" for the other', async () => {
    api.getOpenRatings.mockResolvedValue({ persoon: 'michael', items: ITEMS, andere_open: 0 })
    api.rateRequest.mockResolvedValue({ status: 'beoordeeld' })
    api.notEaten.mockResolvedValue({ status: 'niet_gegeten_doorgeschoven', eetmoment: 'woensdag 2-12 diner' })
    renderAt('/beoordelen?persoon=michael&datum=2026-11-30&vak=lunch')
    const first = await screen.findByTestId('vraag-1')
    const stars = first.querySelectorAll('button')
    fireEvent.click(stars[3], { clientX: 999 }) // 4 stars (right half)
    const second = screen.getByTestId('vraag-2')
    await userEvent.click(second.querySelector('[aria-pressed]'))
    await userEvent.click(screen.getByRole('button', { name: /Opslaan/ }))
    await waitFor(() => expect(api.rateRequest).toHaveBeenCalledWith(1, 4))
    expect(api.notEaten).toHaveBeenCalledWith(2)
    expect(await screen.findByText(/opnieuw na woensdag 2-12 diner/)).toBeInTheDocument()
  })

  it('says when nothing is open anymore', async () => {
    api.getOpenRatings.mockResolvedValue({ persoon: 'rachel', items: [], andere_open: 1 })
    renderAt('/beoordelen?persoon=rachel&datum=2026-11-30&vak=lunch')
    expect(await screen.findByText(/niets meer open/)).toBeInTheDocument()
    expect(screen.getByText('bekijk alles')).toBeInTheDocument()
  })
})
