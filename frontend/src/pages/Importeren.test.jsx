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

describe('Importeren punten', () => {
  beforeEach(() => vi.clearAllMocks())

  it('has a points tab that posts to the punten import', async () => {
    api.importJson.mockResolvedValue({
      ok: true, samenvatting: 'Gelukt: 1 aangemaakt.', aangemaakt: ['Weekmenu Michael, week van 2026-11-29: 6 dag(en) = 12 punten'],
      bestaand: [], bijgewerkt: [], overgeslagen: [], waarschuwingen: [], fouten: [], items: [],
    })
    const user = userEvent.setup()
    renderAt('/importeren/punten')
    const json = '{"punten": [{"soort": "weekmenu", "persoon": "michael", "week_start": "2026-11-29", "dagen_volgens_plan": 6}]}'
    fireEvent.change(document.getElementById('import-json'), { target: { value: json } })
    await user.click(document.getElementById('import-button'))
    expect(api.importJson).toHaveBeenCalledWith('punten', JSON.parse(json))
    expect(await screen.findByRole('status')).toHaveAttribute('data-import-status', 'ok')
    expect(document.getElementById('import-result')).not.toBeNull()
  })
})

describe('Importeren vriezervoorraad', () => {
  beforeEach(() => vi.clearAllMocks())

  it('has a freezer stock tab with help, example and a link to the freezer', async () => {
    api.importJson.mockResolvedValue({
      ok: true, samenvatting: 'Gelukt: 1 aangemaakt.', aangemaakt: ['Bami (gerecht, 4 porties, ingevroren 2026-11-20, houdbaar tot 2027-02-20) (vriezer 3)'],
      bestaand: [], bijgewerkt: [], overgeslagen: [], waarschuwingen: [], fouten: [], items: [],
    })
    const user = userEvent.setup()
    renderAt('/importeren/vriezervoorraad')
    expect(screen.getByRole('link', { name: 'Vriezervoorraad' })).toHaveAttribute('href', '/importeren/vriezervoorraad')
    expect(screen.getByText(/Zelfde naam, soort en ingevroren = bijwerken/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Voorbeeld invullen' }))
    const example = JSON.parse(screen.getByLabelText('JSON Vriezervoorraad').value)
    expect(example.vriezervoorraad[1]).toMatchObject({ soort: 'ingredient', eenheid: 'g' })
    await user.click(screen.getByRole('button', { name: 'Importeren' }))
    expect(api.importJson).toHaveBeenCalledWith('vriezervoorraad', example)
    expect(await screen.findByRole('link', { name: 'Naar de vriezer' })).toHaveAttribute('href', '/vriezer')
  })

  it('explains the per-person planning format and shows it in the example', async () => {
    const user = userEvent.setup()
    renderAt('/importeren/planning')
    expect(screen.getByText(/het eerste gerecht zonder "wie" is het gedeelde gerecht/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Voorbeeld invullen' }))
    const example = JSON.parse(screen.getByLabelText('JSON Weekplanning').value)
    const monday = example.dagen[1]
    expect(monday.lunch[1]).toEqual({ vriezer: 'Bami goreng', wie: 'rachel', porties: 1 })
    expect(monday.diner[1]).toMatchObject({ wie: 'rachel', kcal: 900 })
  })
})
