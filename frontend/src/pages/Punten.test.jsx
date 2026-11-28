import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Punten } from './Punten'
import { PuntenInstellingen } from './PuntenInstellingen'
import { api } from '../lib/api'
import { setUser } from '../lib/user'

vi.mock('../lib/api', () => ({
  api: {
    getPointsOverview: vi.fn(),
    addPointEntry: vi.fn(),
    deletePointEntry: vi.fn(),
    markMilestoneSeen: vi.fn(),
    setMilestoneDone: vi.fn(),
    updatePointActivity: vi.fn(),
    updatePointRules: vi.fn(),
    addPointActivity: vi.fn(),
    addMilestone: vi.fn(),
    updateMilestone: vi.fn(),
    deleteMilestone: vi.fn(),
    deletePointActivity: vi.fn(),
  },
}))

const rules = { weigh_points: 5, weekmenu_points_per_day: 2, weekbonus_points: 15, weekbonus_min_sport: 2, streak_weeks: 4, streak_points: 25, streak_min_sport: 1 }
const milestone = (over = {}) => ({ id: 1, punten: 250, beloning: 'Samen uit eten', ontgrendeld: false, ontgrendeld_op: null, gedaan: false, gedaan_op: null, gezien_michael: false, gezien_rachel: false, ...over })

function overview(over = {}) {
  return {
    teamtotaal: 40,
    week: { start: '2026-11-22', eind: '2026-11-28', weekbonus_behaald: false, sport_invoeren: { michael: 1, rachel: 0 }, weekbonus_nodig_per_persoon: 2, gewogen: { michael: true, rachel: false }, telt_voor_streak: false, punten: { michael: 15, rachel: 0, team: 0, samen: 15 } },
    personen: { michael: { totaal: 30, week: 15, vorige_week: 0 }, rachel: { totaal: 10, week: 0, vorige_week: 10 }, team: { totaal: 0, week: 0, vorige_week: 0 } },
    streak: { huidig_weken: 2, huidige_week_telt_al_mee: false, bonus_elke_weken: 4, weken_tot_volgende_bonus: 2, bonus_punten: 25 },
    volgende_mijlpaal: { ...milestone(), nog_nodig: 210, vanaf: 0, voortgang_procent: 16 },
    mijlpalen: [milestone()],
    ontgrendelde_beloningen: [],
    instellingen: {
      activiteiten: [
        { id: 1, naam: 'Judo', punten: 10, sport: true, omschrijving_verplicht: false, actief: true, aantal_invoeren: 1 },
        { id: 6, naam: 'Bruiloft-taak afgerond', punten: 5, sport: false, omschrijving_verplicht: true, actief: true, aantal_invoeren: 0 },
        { id: 7, naam: 'Oud', punten: 5, sport: false, omschrijving_verplicht: false, actief: false, aantal_invoeren: 2 },
      ],
      regels: rules,
    },
    tijdlijn: [
      { key: 'invoer-3', id: 3, soort: 'activiteit', persoon: 'michael', wat: 'Judo', punten: 10, datum: '2026-11-27', week_start: '2026-11-22', bron: 'handmatig', verwijderbaar: true, notitie: null, omschrijving: null },
      { key: 'wegen-michael-2026-11-22', id: null, soort: 'wegen', persoon: 'michael', wat: 'Gewogen', punten: 5, datum: '2026-11-26', week_start: '2026-11-22', bron: 'automatisch', verwijderbaar: false, notitie: null, omschrijving: null },
    ],
    ...over,
  }
}

function renderAt(el) {
  return render(<MemoryRouter>{el}</MemoryRouter>)
}

describe('Punten', () => {
  beforeEach(() => {
    localStorage.clear()
    setUser('michael')
    vi.clearAllMocks()
    vi.spyOn(window, 'confirm')
    vi.spyOn(window, 'alert').mockImplementation(() => {})
  })

  it('shows team total, next milestone, week, streak and timeline', async () => {
    api.getPointsOverview.mockResolvedValue(overview())
    renderAt(<Punten />)
    expect(await screen.findByTestId('team-total')).toHaveTextContent('40')
    expect(screen.getByText(/nog 210/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '16')
    expect(screen.getByTestId('streak')).toHaveTextContent('2 weken')
    const tl = screen.getByTestId('timeline')
    expect(within(tl).getByText('Judo')).toBeInTheDocument()
    expect(within(tl).getByText('Gewogen')).toBeInTheDocument()
    // only the manual entry can be deleted
    expect(within(tl).getAllByLabelText('Invoer verwijderen')).toHaveLength(1)
  })

  it('deletes an entry after an in-page confirmation, never a browser dialog', async () => {
    api.getPointsOverview.mockResolvedValue(overview())
    api.deletePointEntry.mockResolvedValue(null)
    const user = userEvent.setup()
    renderAt(<Punten />)
    await user.click(await screen.findByLabelText('Invoer verwijderen'))
    expect(api.deletePointEntry).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Ja, verwijder' }))
    expect(api.deletePointEntry).toHaveBeenCalledWith(3)
    expect(window.confirm).not.toHaveBeenCalled()
  })

  it('adds an entry and asks for a description for the wedding task', async () => {
    api.getPointsOverview.mockResolvedValue(overview())
    api.addPointEntry.mockResolvedValue({ invoer: {}, nieuw_ontgrendeld: [] })
    const user = userEvent.setup()
    renderAt(<Punten />)
    await user.click(await screen.findByRole('button', { name: /Invoeren/ }))
    // inactive activities are not offered
    expect(screen.queryByRole('option', { name: /Oud/ })).toBeNull()
    await user.selectOptions(screen.getByLabelText('Activiteit'), '6')
    await user.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(screen.getByText('Vul een korte omschrijving in')).toBeInTheDocument()
    expect(api.addPointEntry).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText(/Korte omschrijving/), 'Locatie bezocht')
    await user.click(screen.getByRole('button', { name: 'Rachel' }))
    await user.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(api.addPointEntry).toHaveBeenCalledWith(expect.objectContaining({ person: 'rachel', activity_id: 6, description: 'Locatie bezocht', note: null }))
  })

  it('celebrates an unlocked milestone until this user dismisses it', async () => {
    const m = milestone({ ontgrendeld: true, ontgrendeld_op: '2026-11-28T10:00:00+01:00' })
    api.getPointsOverview.mockResolvedValue(overview({ teamtotaal: 260, mijlpalen: [m], ontgrendelde_beloningen: [m], volgende_mijlpaal: null }))
    api.markMilestoneSeen.mockResolvedValue({})
    const user = userEvent.setup()
    renderAt(<Punten />)
    expect(await screen.findByText('Mijlpaal bereikt: 250 punten!')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Hoera!' }))
    expect(api.markMilestoneSeen).toHaveBeenCalledWith(1, 'michael')
    expect(screen.queryByText('Mijlpaal bereikt: 250 punten!')).toBeNull()
    expect(window.alert).not.toHaveBeenCalled()
  })

  it('hides the celebration when this user has already seen it, and lets a reward be ticked off', async () => {
    const m = milestone({ ontgrendeld: true, gezien_michael: true })
    api.getPointsOverview.mockResolvedValue(overview({ mijlpalen: [m], ontgrendelde_beloningen: [m], volgende_mijlpaal: null }))
    api.setMilestoneDone.mockResolvedValue({})
    const user = userEvent.setup()
    renderAt(<Punten />)
    await user.click(await screen.findByLabelText('Beloning 250 gedaan'))
    expect(screen.queryByTestId('celebration')).toBeNull()
    expect(api.setMilestoneDone).toHaveBeenCalledWith(1, expect.objectContaining({ done: true }))
  })
})

describe('PuntenInstellingen', () => {
  beforeEach(() => vi.clearAllMocks())

  it('saves activity changes and rules', async () => {
    api.getPointsOverview.mockResolvedValue(overview())
    api.updatePointActivity.mockResolvedValue({})
    api.updatePointRules.mockResolvedValue({ regels: rules, geldig_vanaf: '2026-11-22' })
    const user = userEvent.setup()
    renderAt(<PuntenInstellingen />)
    const pts = await screen.findByLabelText('Punten Judo')
    await user.clear(pts)
    await user.type(pts, '12')
    await user.click(screen.getAllByRole('button', { name: 'Opslaan' })[0])
    expect(api.updatePointActivity).toHaveBeenCalledWith(1, { name: 'Judo', points: 12, is_sport: true, requires_description: false, active: true })

    const wb = screen.getByLabelText('Weekbonus: punten (team)')
    await user.clear(wb)
    await user.type(wb, '20')
    await user.click(screen.getByRole('button', { name: 'Regels opslaan' }))
    expect(api.updatePointRules).toHaveBeenCalledWith({ ...rules, weekbonus_points: 20 })
    expect(await screen.findByText(/Geldt vanaf de week van zondag 2026-11-22/)).toBeInTheDocument()
  })

  it('offers delete only for activities without entries', async () => {
    api.getPointsOverview.mockResolvedValue(overview())
    renderAt(<PuntenInstellingen />)
    expect(await screen.findByLabelText('Verwijder Bruiloft-taak afgerond')).toBeInTheDocument()
    expect(screen.queryByLabelText('Verwijder Judo')).toBeNull()
  })
})
