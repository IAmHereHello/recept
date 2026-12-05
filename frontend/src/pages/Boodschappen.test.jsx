import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Boodschappen } from './Boodschappen'
import { listAsText } from '../lib/shopping'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: {
    getShoppingList: vi.fn(),
    regenerateShoppingList: vi.fn(),
    uncheckAllShopping: vi.fn(),
    addShoppingLine: vi.fn(),
    updateShoppingLine: vi.fn(),
    deleteShoppingLine: vi.fn(),
    setShoppingLineQuantity: vi.fn(),
    resetShoppingLine: vi.fn(),
  },
}))

const line = (over) => ({
  id: 1, soort: 'recept', naam: 'kipfilet', hoeveelheid: '600 g', aantal: 600, eenheid: 'g', recepten: ['Teriyaki'],
  afdeling_id: 3, afdeling: 'Vlees en vis', meestal_in_huis: false, afgevinkt: false, nodig: false, catalogus_id: 1, ah: null,
  ...over,
})

function list(over = {}) {
  return {
    id: 7, van: '2026-11-29', tot: '2026-12-05', gemaakt_op: '2026-11-29 12:00:00',
    standaardweek: { van: '2026-11-29', tot: '2026-12-05' },
    afdelingen: [{ id: 1, naam: 'Groente en fruit', volgorde: 0 }, { id: 3, naam: 'Vlees en vis', volgorde: 2 }],
    regels: [
      line({}),
      line({ id: 2, naam: 'ui', hoeveelheid: '2', afdeling_id: 1, afdeling: 'Groente en fruit', afgevinkt: true }),
      line({ id: 3, naam: 'courgette', hoeveelheid: '1', afdeling_id: 1, afdeling: 'Groente en fruit' }),
      line({ id: 4, naam: 'olijfolie', hoeveelheid: '1 el', afdeling_id: null, afdeling: null, meestal_in_huis: true }),
    ],
    ah: {
      meegaan: [{ naam: 'kipfilet', catalogus_id: 1, ah_id: 531825, ah_naam: 'AH Scharrel kipfilet', verpakking: '800 g', nodig: '600 g', verpakkingen: 1, aantal_zeker: true, prijs_per_stuk: 9.99, geschatte_prijs: 9.99 }],
      niet_mee: [{ naam: 'courgette', hoeveelheid: '1', regel_id: 3 }],
      links: ['https://www.ah.nl/mijnlijst/add-multiple?p=531825:1'],
      aantal_producten: 1, geschatte_totaalprijs: 9.99, prijs_onvolledig: false,
    },
    ...over,
  }
}

function renderPage(url = '/boodschappen') {
  return render(<MemoryRouter initialEntries={[url]}><Boodschappen /></MemoryRouter>)
}

describe('Boodschappen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getShoppingList.mockResolvedValue(list())
    window.confirm = vi.fn()
    window.alert = vi.fn()
  })

  it('groups by department in walking order, ticked lines last, usually-at-home apart', async () => {
    renderPage()
    await screen.findByText('1 van 3 afgevinkt')
    const headings = screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent)
    expect(headings[0]).toMatch(/Groente en fruit/)
    expect(headings[1]).toMatch(/Vlees en vis/)
    const groente = screen.getAllByRole('heading', { level: 3 })[0].closest('section')
    const names = within(groente).getAllByRole('button', { pressed: false }).concat(within(groente).getAllByRole('button', { pressed: true }))
      .map(b => b.textContent)
    expect(names[0]).toMatch(/courgette/)
    expect(names[1]).toMatch(/ui/)
    // olive oil sits in the collapsed block, not in the list
    expect(screen.queryByText('olijfolie')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Meestal in huis, check even/ })).toHaveAttribute('aria-expanded', 'false')
  })

  it('ticks a line on the server', async () => {
    const user = userEvent.setup()
    api.updateShoppingLine.mockResolvedValue(list())
    renderPage()
    await user.click(await screen.findByRole('button', { name: /600 g kipfilet/ }))
    expect(api.updateShoppingLine).toHaveBeenCalledWith(1, { afgevinkt: true })
  })

  it('puts a usually-at-home line on the list', async () => {
    const user = userEvent.setup()
    api.updateShoppingLine.mockResolvedValue(list())
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Meestal in huis/ }))
    await user.click(screen.getByRole('button', { name: 'Op de lijst' }))
    expect(api.updateShoppingLine).toHaveBeenCalledWith(4, { nodig: true, afgevinkt: false })
  })

  it('shows the AH overview with what goes along and what not, then a link', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Naar AH/ }))
    const dialog = screen.getByRole('dialog', { name: 'Naar AH' })
    expect(within(dialog).getByText(/AH Scharrel kipfilet/)).toBeInTheDocument()
    expect(within(dialog).getByText('1 courgette')).toBeInTheDocument()
    const link = within(dialog).getByRole('link', { name: /Open AH-lijst/ })
    expect(link).toHaveAttribute('href', 'https://www.ah.nl/mijnlijst/add-multiple?p=531825:1')
    expect(link).toHaveAttribute('target', '_blank')
  })

  it('regenerates and adds a manual line without browser dialogs', async () => {
    const user = userEvent.setup()
    api.regenerateShoppingList.mockResolvedValue(list())
    api.addShoppingLine.mockResolvedValue(list())
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Lijst opnieuw maken/ }))
    expect(api.regenerateShoppingList).toHaveBeenCalledWith(7)
    await user.type(screen.getByLabelText('Iets toevoegen'), 'wc-papier')
    await user.click(screen.getByRole('button', { name: 'Toevoegen' }))
    expect(api.addShoppingLine).toHaveBeenCalledWith(7, { tekst: 'wc-papier', afdeling_id: null })
    expect(window.confirm).not.toHaveBeenCalled()
    expect(window.alert).not.toHaveBeenCalled()
  })

  it('copies the open lines per department as text, with a manual fallback', async () => {
    const user = userEvent.setup()
    document.execCommand = vi.fn().mockReturnValue(false)
    vi.stubGlobal('navigator', Object.create(navigator, { clipboard: { value: undefined, configurable: true } }))
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Kopieer als tekst/ }))
    expect(screen.getByDisplayValue(/\*Vlees en vis\*/)).toBeInTheDocument()
    vi.unstubAllGlobals()
  })
})

describe('Boodschappen quantities', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    window.confirm = vi.fn()
    window.alert = vi.fn()
  })

  const editable = (over) => line({
    berekend: '850 g', berekend_aantal: 850, aangepast: null, in_huis: null, te_kopen: 850, uit_vriezer: null,
    uit_vriezer_tekst: null, gedekt: false, berekend_gewijzigd: null, bewerkbaar: true, hoeveelheid: '850 g', aantal: 850,
    ...over,
  })

  it('edits nodig and al in huis inline and saves them', async () => {
    const user = userEvent.setup()
    api.getShoppingList.mockResolvedValue(list({ regels: [editable({})] }))
    api.setShoppingLineQuantity.mockResolvedValue(list({ regels: [editable({ in_huis: 300, hoeveelheid: '550 g' })] }))
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'kipfilet hoeveelheid aanpassen' }))
    const form = screen.getByRole('form', { name: 'kipfilet aanpassen' })
    expect(within(form).getByLabelText('Nodig (g)')).toHaveValue('850')
    await user.type(within(form).getByLabelText('Al in huis (g)'), '300')
    await user.click(within(form).getByRole('button', { name: 'Opslaan' }))
    // nodig left at the computed quantity: no manual value, so plan changes still come through
    expect(api.setShoppingLineQuantity).toHaveBeenCalledWith(1, { aangepast: null, in_huis: 300 })
    expect(await screen.findByText('300 g al in huis')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'kipfilet hoeveelheid aanpassen' }))
    const form2 = screen.getByRole('form', { name: 'kipfilet aanpassen' })
    await user.clear(within(form2).getByLabelText('Nodig (g)'))
    await user.type(within(form2).getByLabelText('Nodig (g)'), '1000,5')
    await user.click(within(form2).getByRole('button', { name: 'Opslaan' }))
    expect(api.setShoppingLineQuantity).toHaveBeenLastCalledWith(1, { aangepast: 1000.5, in_huis: 300 })
    expect(window.confirm).not.toHaveBeenCalled()
  })

  it('shows a changed calculation with a reset button', async () => {
    const user = userEvent.setup()
    const changed = editable({
      aangepast: 1000, hoeveelheid: '1 kg', berekend: '1,25 kg', berekend_aantal: 1250,
      berekend_gewijzigd: { was: 850, nu: 1250, tekst: 'Berekend is nu 1,25 kg (was 850 g)' },
    })
    api.getShoppingList.mockResolvedValue(list({ regels: [changed] }))
    api.resetShoppingLine.mockResolvedValue(list({ regels: [editable({ hoeveelheid: '1,25 kg' })] }))
    renderPage()
    expect(await screen.findByText('Berekend is nu 1,25 kg (was 850 g)')).toBeInTheDocument()
    expect(screen.getByText('aangepast, berekend 1,25 kg')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Terugzetten' }))
    expect(api.resetShoppingLine).toHaveBeenCalledWith(1)
    expect(await screen.findByRole('button', { name: /1,25 kg kipfilet/ })).toBeInTheDocument()
    expect(screen.queryByText(/Berekend is nu/)).not.toBeInTheDocument()
  })

  it('shows the freezer note, puts covered lines apart and shows the price estimate', async () => {
    api.getShoppingList.mockResolvedValue(list({
      regels: [
        editable({ hoeveelheid: '450 g', uit_vriezer: 400, uit_vriezer_tekst: '400 g uit de vriezer' }),
        editable({ id: 5, naam: 'gehakt', catalogus_id: 5, hoeveelheid: '0 g', te_kopen: 0, gedekt: true,
          uit_vriezer: 500, uit_vriezer_tekst: '500 g uit de vriezer' }),
      ],
      prijsschatting: { totaal: 54.2, regels_met_prijs: 3, regels_zonder_prijs: 7, benadering: true, tekst: '' },
    }))
    renderPage()
    expect(await screen.findByText('400 g uit de vriezer')).toBeInTheDocument()
    expect(screen.getByText('0 van 1 afgevinkt')).toBeInTheDocument()
    const covered = document.getElementById('gedekt')
    expect(within(covered).getByText(/Uit de vriezer of al in huis \(1\)/)).toBeInTheDocument()
    expect(within(covered).getByText('500 g uit de vriezer')).toBeInTheDocument()
    expect(document.getElementById('prijsschatting').textContent).toBe('Geschatte prijs: € 54,20 · 7 regels zonder prijs')
  })
})

describe('listAsText', () => {
  it('lists open lines per department in walking order', () => {
    expect(listAsText(list())).toBe(
      'Boodschappen 29 nov t/m 5 dec\n\n*Groente en fruit*\n- 1 courgette\n\n*Vlees en vis*\n- 600 g kipfilet'
    )
  })
})
