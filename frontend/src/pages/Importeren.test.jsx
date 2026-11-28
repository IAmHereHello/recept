import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { Importeren } from './Importeren'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({ api: { importJson: vi.fn() } }))

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/importeren/:soort" element={<Importeren />} />
      </Routes>
    </MemoryRouter>
  )
}

describe('Importeren', () => {
  beforeEach(() => vi.clearAllMocks())

  it('sends the pasted JSON for the chosen kind and shows what was created', async () => {
    api.importJson.mockResolvedValue({
      ok: true, samenvatting: 'Gelukt: 1 aangemaakt.', aangemaakt: ["'Chili' (recept 5)"],
      bestaand: [], bijgewerkt: [], overgeslagen: [], waarschuwingen: [], fouten: [],
      items: [{ titel: 'Chili', id: 5, status: 'aangemaakt', url: '/recipes/5' }],
    })
    const user = userEvent.setup()
    renderAt('/importeren/recept')
    fireEvent.change(screen.getByLabelText('JSON Recept'), { target: { value: '{"titel": "Chili"}' } })
    await user.click(screen.getByRole('button', { name: 'Importeren' }))

    expect(api.importJson).toHaveBeenCalledWith('recept', { titel: 'Chili' })
    expect(await screen.findByText('Gelukt: 1 aangemaakt.')).toBeInTheDocument()
    expect(screen.getByText("'Chili' (recept 5)")).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveAttribute('data-import-status', 'ok')
    expect(screen.getByRole('link', { name: 'Chili' })).toHaveAttribute('href', '/recipes/5')
  })

  it('shows a clear error for invalid JSON without calling the server', async () => {
    const user = userEvent.setup()
    renderAt('/importeren/planning')
    fireEvent.change(screen.getByLabelText('JSON Weekplanning'), { target: { value: '{dagen: [' } })
    await user.click(screen.getByRole('button', { name: 'Importeren' }))

    expect(api.importJson).not.toHaveBeenCalled()
    expect(await screen.findByText('Ongeldige JSON, niets geïmporteerd.')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveAttribute('data-import-status', 'fout')
  })

  it('lists server-side validation errors', async () => {
    api.importJson.mockResolvedValue({
      ok: false, samenvatting: 'Niets geïmporteerd: 1 fout(en) gevonden.',
      fouten: ["Dag 1 (2026-11-29) diner: recept 'X' bestaat niet"],
      aangemaakt: [], bestaand: [], bijgewerkt: [], overgeslagen: [], waarschuwingen: [], items: [],
    })
    const user = userEvent.setup()
    renderAt('/importeren/planning')
    fireEvent.change(screen.getByLabelText('JSON Weekplanning'), { target: { value: '{"dagen": []}' } })
    await user.click(screen.getByRole('button', { name: 'Importeren' }))

    expect(api.importJson).toHaveBeenCalledWith('planning', { dagen: [] })
    expect(await screen.findByText("Dag 1 (2026-11-29) diner: recept 'X' bestaat niet")).toBeInTheDocument()
  })
})
