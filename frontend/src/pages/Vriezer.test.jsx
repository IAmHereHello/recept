import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Vriezer } from './Vriezer'
import { api } from '../lib/api'
import { setUser } from '../lib/user'

// Since dec 2026 the page shows the freezer stock (/freezer/voorraad): dishes
// and loose ingredients, reserved/free amounts and what was taken out.
vi.mock('../lib/api', () => ({
  api: {
    getFreezerStock: vi.fn(),
    getFreezerHistory: vi.fn(),
    addFreezerStock: vi.fn(),
    updateFreezerStock: vi.fn(),
    deleteFreezerStock: vi.fn(),
    takeOutFreezerStock: vi.fn(),
    getRecipes: vi.fn(),
    getFreezerPlan: vi.fn(),
    addFreezerReminder: vi.fn(),
    updateFreezerReminder: vi.fn(),
    deleteFreezerReminder: vi.fn(),
    setFreezerReminderStatus: vi.fn(),
  },
}))

function renderVriezer() {
  return render(
    <MemoryRouter>
      <Vriezer />
    </MemoryRouter>
  )
}

function isoInDays(days) {
  const d = new Date()
  d.setDate(d.getDate() + days)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function item(overrides = {}) {
  return {
    id: 1, soort: 'gerecht', naam: 'Bami', recept_id: null, recept: null, recept_gearchiveerd: false,
    hoeveelheid: 4, totaal: 4, eenheid: 'portie', kcal_per_portie: 550, eiwit_per_portie: 30, geschat: true,
    ingevroren_op: isoInDays(-10), houdbaar_tot: isoInDays(60), automatisch_gebruiken: true, catalogus_id: null,
    notitie: null, gereserveerd: 0, vrij: 4, reserveringen: [], geschiedenis: [], ...overrides,
  }
}

function stock(gerechten = [], ingredienten = []) {
  return { gerechten, ingredienten, afgeboekt_tot: isoInDays(-1) }
}

describe('Vriezer', () => {
  beforeEach(() => {
    localStorage.clear()
    setUser('rachel')
    vi.clearAllMocks()
    api.getRecipes.mockResolvedValue([])
    api.getFreezerHistory.mockResolvedValue({ items: [] })
    api.getFreezerPlan.mockResolvedValue({ komend: [], geschiedenis: [], instellingen: { uithalen: '20:00', invriezen: '21:00' }, apparaten: [] })
  })

  it('shows empty sections when there is nothing in the freezer', async () => {
    api.getFreezerStock.mockResolvedValue(stock())
    renderVriezer()
    expect(await screen.findByText('Geen gerechten in de vriezer')).toBeInTheDocument()
    expect(screen.getByText('Geen losse ingrediënten')).toBeInTheDocument()
  })

  it('lists dishes and ingredients with reserved and free amounts', async () => {
    api.getFreezerStock.mockResolvedValue(stock(
      [item({ gereserveerd: 2, vrij: 2, reserveringen: [
        { datum: '2026-12-09', vak: 'diner', persoon: 'michael', moment: 'wo 9 dec diner', hoeveelheid: 1, tekort: 0 },
        { datum: '2026-12-09', vak: 'diner', persoon: 'rachel', moment: 'wo 9 dec diner', hoeveelheid: 1, tekort: 0 }] })],
      [item({ id: 2, soort: 'ingredient', naam: 'Spinazie', hoeveelheid: 450, eenheid: 'g', kcal_per_portie: null,
              gereserveerd: 200, vrij: 250, reserveringen: [{ moment: 'ma 7 dec', recept: 'Pasta spinazie', hoeveelheid: 200, tekort: 0 }] })],
    ))
    renderVriezer()
    const dishes = await screen.findByTestId('vriezer-gerecht')
    expect(within(dishes).getByText('4 porties')).toBeInTheDocument()
    expect(within(dishes).getByText('(2 gereserveerd, 2 vrij)')).toBeInTheDocument()
    expect(within(dishes).getByText('Gereserveerd voor wo 9 dec diner (Michael)')).toBeInTheDocument()
    expect(within(dishes).getByText('ca. 550 kcal/portie')).toBeInTheDocument()
    const ingr = screen.getByTestId('vriezer-ingredient')
    expect(within(ingr).getByText('450 g')).toBeInTheDocument()
    expect(within(ingr).getByText(/Gereserveerd voor ma 7 dec, Pasta spinazie: 200 g/)).toBeInTheDocument()
  })

  it('marks THT red when overdue and amber within 14 days', async () => {
    api.getFreezerStock.mockResolvedValue(stock([
      item({ id: 1, naam: 'Oud', houdbaar_tot: isoInDays(-2) }),
      item({ id: 2, naam: 'Bijna', houdbaar_tot: isoInDays(5) }),
    ]))
    renderVriezer()
    await screen.findByText('Oud')
    const pills = screen.getAllByText(/^THT /)
    expect(pills[0].className).toContain('red')
    expect(pills[1].className).toContain('amber')
  })

  it('adds a loose ingredient by weight', async () => {
    const user = userEvent.setup()
    api.getFreezerStock.mockResolvedValue(stock())
    api.addFreezerStock.mockResolvedValue(item())
    renderVriezer()
    await screen.findByText('Geen gerechten in de vriezer')
    await user.click(screen.getByRole('button', { name: /Voeg toe/ }))
    const form = screen.getByTestId('vriezer-form')
    await user.click(within(form).getByRole('button', { name: 'Los ingrediënt' }))
    await user.type(within(form).getByLabelText('Naam'), 'Spinazie')
    await user.type(within(form).getByLabelText('Hoeveelheid'), '450')
    await user.click(within(form).getByRole('button', { name: 'Opslaan' }))
    await waitFor(() => expect(api.addFreezerStock).toHaveBeenCalledWith(expect.objectContaining({
      soort: 'ingredient', naam: 'Spinazie', hoeveelheid: 450, eenheid: 'g', automatisch_gebruiken: true,
      recept_id: null, toegevoegd_door: 'rachel',
    })))
  })

  it('edits an item and takes some out by hand', async () => {
    const user = userEvent.setup()
    api.getFreezerStock.mockResolvedValue(stock([item()]))
    api.updateFreezerStock.mockResolvedValue(item())
    api.takeOutFreezerStock.mockResolvedValue(item())
    renderVriezer()
    await screen.findByText('Bami')
    await user.click(screen.getByRole('button', { name: 'Bewerken' }))
    const amountInput = within(screen.getByTestId('vriezer-form')).getByLabelText('Hoeveelheid')
    await user.clear(amountInput)
    await user.type(amountInput, '3,5')
    await user.click(screen.getByRole('button', { name: 'Opslaan' }))
    await waitFor(() => expect(api.updateFreezerStock).toHaveBeenCalledWith(1, expect.objectContaining({ hoeveelheid: 3.5 })))

    await user.click(await screen.findByText('Uithalen...'))
    await user.click(screen.getByRole('button', { name: 'Bevestigen' }))
    await waitFor(() => expect(api.takeOutFreezerStock).toHaveBeenCalledWith(1, 1, 'rachel'))
  })

  it('deletes an item after confirmation in the page (no browser dialog)', async () => {
    const user = userEvent.setup()
    api.getFreezerStock.mockResolvedValue(stock([item()]))
    api.deleteFreezerStock.mockResolvedValue(null)
    renderVriezer()
    await screen.findByText('Bami')
    await user.click(screen.getByRole('button', { name: 'Verwijderen' }))
    await user.click(screen.getByRole('button', { name: 'Ja, verwijder' }))
    await waitFor(() => expect(api.deleteFreezerStock).toHaveBeenCalledWith(1))
  })

  it('shows what was taken out', async () => {
    api.getFreezerStock.mockResolvedValue(stock())
    api.getFreezerHistory.mockResolvedValue({ items: [
      { id: 3, naam: 'Bami', hoeveelheid: 1, eenheid: 'portie', persoon: 'michael', moment: 'ma 7 dec diner', reden: 'plan' }] })
    renderVriezer()
    const h = await screen.findByTestId('vriezer-geschiedenis')
    expect(within(h).getByText('ma 7 dec diner · volgens plan')).toBeInTheDocument()
  })

  it('shows the vriezerplan and marks a reminder as done', async () => {
    const user = userEvent.setup()
    api.getFreezerStock.mockResolvedValue(stock())
    const reminder = { id: 7, soort: 'uithalen', recept: 'Chili', recept_id: 10, porties: 3.25, datum: isoInDays(1), tijd: '20:00',
      tekst: 'Chili uit de vriezer naar de koelkast', voor: null, status: 'gepland', automatisch: true, gemist: false }
    api.getFreezerPlan.mockResolvedValue({ komend: [reminder], geschiedenis: [], instellingen: { uithalen: '20:00', invriezen: '21:00' }, apparaten: [] })
    api.setFreezerReminderStatus.mockResolvedValue({ ...reminder, status: 'gedaan' })
    renderVriezer()
    expect(await screen.findByText('Chili uit de vriezer naar de koelkast')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Gedaan' }))
    expect(api.setFreezerReminderStatus).toHaveBeenCalledWith(7, 'gedaan', 'rachel')
  })
})
