import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { Home } from './Home'
import { Nav } from '../components/Nav'
import { Meer } from './Meer'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: { getHome: vi.fn(), addWeight: vi.fn(), addPointEntry: vi.fn(), createSession: vi.fn(), setFreezerReminderStatus: vi.fn(), setCookPlanDone: vi.fn(),
    getQuickRatings: vi.fn(() => Promise.resolve({ items: [] })), quickRate: vi.fn(), hideQuickRating: vi.fn() },
}))

function makeHome(over = {}) {
  return {
    vandaag: '2026-11-28',
    punten: {
      teamtotaal: 120,
      volgende_mijlpaal: { punten: 250, beloning: '', nog_nodig: 130, voortgang_procent: 48 },
      sport_deze_week: { michael: 2, rachel: 1 },
      weekbonus: { behaald: false, nodig_per_persoon: 2, nog: { michael: 0, rachel: 1 }, punten: 15, tekst: 'Weekbonus: Rachel nog 1×' },
      activiteiten: [
        { id: 1, naam: 'Sportschool', punten: 10, sport: true, omschrijving_verplicht: false, actief: true },
        { id: 2, naam: 'Bruiloft-taak afgerond', punten: 5, sport: false, omschrijving_verplicht: true, actief: true },
      ],
    },
    weeg_herinnering: null,
    menu: {
      datum: '2026-11-28',
      vakken: [
        { vak: 'lunch', recept_id: 3, recept: 'Wrap', porties_michael: 1, porties_rachel: 1, bijgerechten: [], kcal_michael: 400, kcal_rachel: 400, uit_vriezer: false },
        { vak: 'diner', recept_id: 7, recept: 'Pasta pesto', porties_michael: 1.5, porties_rachel: 1, bijgerechten: ['Salade'], kcal_michael: null, kcal_rachel: null, uit_vriezer: false },
      ],
      totaal: { kcal_michael: 400, kcal_rachel: 400, onvolledig: true },
    },
    fitness: { personen: [
      { persoon: 'michael', naam: 'Michael', huidig_kg: 90.5, laatste_weging: '2026-11-24', start_kg: 92, kwijt_kg: 1.5 },
      { persoon: 'rachel', naam: 'Rachel', huidig_kg: null, laatste_weging: null, start_kg: null, kwijt_kg: null },
    ] },
    boodschappen: { open: 7, van: '2026-11-29', tot: '2026-12-05' },
    ...over,
  }
}

function renderHome(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/recipes/:id/cook" element={<div>KOOKMODUS</div>} />
        <Route path="/meer" element={<Meer />} />
      </Routes>
      <Nav />
    </MemoryRouter>
  )
}

describe('Home', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.setItem('receptapp_user', 'rachel')
    api.getHome.mockResolvedValue(makeHome())
  })

  it('shows greeting, points, weekbonus text and empty reward', async () => {
    renderHome()
    expect(await screen.findByText('Hoi Rachel')).toBeInTheDocument()
    expect(screen.getByTestId('home-team-total')).toHaveTextContent('120')
    expect(screen.getByText('Beloning nog invullen')).toBeInTheDocument()
    expect(screen.getByTestId('home-weekbonus')).toHaveTextContent('Weekbonus: Rachel nog 1×')
  })

  it('shows today with incomplete kcal, a big dinner button and starts cooking', async () => {
    api.createSession.mockResolvedValue({ id: 55 })
    const user = userEvent.setup()
    renderHome()
    const diner = await screen.findByTestId('today-diner')
    expect(within(diner).getByText('Pasta pesto')).toHaveAttribute('href', '/recipes/7')
    expect(screen.getByTestId('today-total')).toHaveTextContent('onvolledig')
    await user.click(within(diner).getByRole('button', { name: /Start koken/ }))
    expect(api.createSession).toHaveBeenCalledWith({ recipe_id: 7, cooked_by: 'rachel', cooking_mode: true })
    expect(await screen.findByText('KOOKMODUS')).toBeInTheDocument()
  })

  it('shows "Niets gepland" with a planner link when nothing is planned', async () => {
    api.getHome.mockResolvedValue(makeHome({ menu: { datum: '2026-11-28', vakken: [], totaal: null } }))
    renderHome()
    expect(await screen.findByText('Niets gepland')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Naar de planner/ })).toHaveAttribute('href', '/plan')
  })

  it('has no weigh card without a reminder', async () => {
    renderHome()
    await screen.findByText('Hoi Rachel')
    expect(screen.queryByTestId('home-weigh')).toBeNull()
  })

  it('saves a weigh-in from the Saturday reminder and reloads', async () => {
    api.getHome.mockResolvedValueOnce(makeHome({ weeg_herinnering: { personen: [{ persoon: 'rachel', naam: 'Rachel' }] } }))
    api.addWeight.mockResolvedValue({})
    const user = userEvent.setup()
    renderHome()
    await user.type(await screen.findByLabelText(/Rachel/), '70,46')
    await user.click(within(screen.getByTestId('home-weigh')).getByRole('button', { name: 'Opslaan' }))
    expect(api.addWeight).toHaveBeenCalledWith('rachel', expect.objectContaining({ weight_kg: 70.5, overwrite: false }))
    expect(api.getHome).toHaveBeenCalledTimes(2)
  })

  it('+ Sport defaults to the device user and requires a description for the wedding task', async () => {
    api.addPointEntry.mockResolvedValue({})
    const user = userEvent.setup()
    renderHome()
    await user.click(await screen.findByRole('button', { name: /Sport/ }))
    expect(screen.getByRole('button', { name: 'Rachel' })).toHaveAttribute('aria-pressed', 'true')
    await user.selectOptions(screen.getByLabelText('Activiteit'), '2')
    await user.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(screen.getByText('Vul een korte omschrijving in')).toBeInTheDocument()
    expect(api.addPointEntry).not.toHaveBeenCalled()
    await user.type(screen.getByLabelText(/omschrijving/), 'DJ geboekt')
    await user.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(api.addPointEntry).toHaveBeenCalledWith(expect.objectContaining({ person: 'rachel', activity_id: 2, description: 'DJ geboekt' }))
  })

  it('shows open shopping lines and fitness numbers', async () => {
    renderHome()
    expect(await screen.findByTestId('home-shopping')).toHaveTextContent('7 open')
    expect(screen.getByTestId('home-fitness')).toHaveTextContent('1,5 kg eraf sinds de start')
    expect(screen.getByTestId('home-fitness')).toHaveTextContent('nog geen weging')
  })

  it('shows the next workout per person, or continue for an open one', async () => {
    const home = makeHome()
    home.fitness.personen[0].workout = { schema: 'Schema december', volgende: { code: 'B', naam: null }, lopend: null }
    home.fitness.personen[1].workout = { schema: 'Schema december', volgende: { code: 'A', naam: null }, lopend: { id: 9, code: 'A' } }
    api.getHome.mockResolvedValue(home)
    renderHome()
    const m = await screen.findByTestId('home-workout-michael')
    expect(m).toHaveTextContent('Volgende workout: B')
    expect(within(m).getByRole('link', { name: /Start/ })).toHaveAttribute('href', '/fitness/start?persoon=michael')
    expect(within(screen.getByTestId('home-workout-rachel')).getByRole('link', { name: /Ga verder/ })).toHaveAttribute('href', '/fitness/workout/9')
  })

  it('shows no workout row without a schema', async () => {
    const home = makeHome()
    home.fitness.personen[0].workout = { schema: null, volgende: null, lopend: null }
    api.getHome.mockResolvedValue(home)
    renderHome()
    await screen.findByTestId('home-fitness')
    expect(screen.queryByTestId('home-workout-michael')).toBeNull()
  })
})

describe('Home vriezer card', () => {
  beforeEach(() => vi.clearAllMocks())

  it('is hidden without reminders', async () => {
    api.getHome.mockResolvedValue(makeHome({ vriezer: null }))
    renderHome()
    await screen.findByTestId('home-today')
    expect(screen.queryByTestId('home-freezer')).toBeNull()
  })

  it('shows text, time and Gedaan / Overslaan', async () => {
    const user = userEvent.setup()
    api.getHome.mockResolvedValue(makeHome({ vriezer: { herinneringen: [
      { id: 4, tekst: 'Chili uit de vriezer naar de koelkast', datum: '2026-11-28', tijd: '20:00', wanneer: 'vandaag', status: 'gepland', gemist: false },
    ] } }))
    api.setFreezerReminderStatus.mockResolvedValue({})
    renderHome()
    const card = await screen.findByTestId('home-freezer')
    expect(within(card).getByText('Chili uit de vriezer naar de koelkast')).toBeInTheDocument()
    expect(within(card).getByText(/Vandaag 20:00/)).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Overslaan' })).toBeInTheDocument()
    await user.click(within(card).getByRole('button', { name: 'Gedaan' }))
    expect(api.setFreezerReminderStatus).toHaveBeenCalledWith(4, 'gedaan', localStorage.getItem('receptapp_user') ?? null)
  })
})

const COOK = { id: 1, datum: '2026-11-28', soort: 'koken', recept: 'Chili con carne met rijst', recept_id: 9, porties: 10, notitie: null,
  regels: ['Vanavond eten: M 1¾ · R 1½', 'Bakje ma diner: M 1¾ · R 1½', 'Vriezer voor wo diner: M 1¾ · R 1½', 'Over: ¼'], bakjes: 1, klaar: false }
const PREP = { id: 2, datum: '2026-11-28', soort: 'klaarzetten', recept: 'Overnight oats', recept_id: 5, porties: 2.75, notitie: 'voor maandagochtend',
  regels: ['Bakje zo ontbijt: M 1½ · R 1¼'], bakjes: 1, klaar: true }

describe('Home kookplan blocks', () => {
  beforeEach(() => vi.clearAllMocks())

  it('are hidden without cook moments today', async () => {
    api.getHome.mockResolvedValue(makeHome({ kookplan: null }))
    renderHome()
    await screen.findByTestId('home-today')
    expect(screen.queryByTestId('home-cookplan')).toBeNull()
    expect(screen.queryByTestId('home-prep')).toBeNull()
  })

  it('show the division, start cooking with total portions and tick off', async () => {
    const user = userEvent.setup()
    api.getHome.mockResolvedValue(makeHome({ kookplan: { datum: '2026-11-28', koken: [COOK], klaarzetten: [PREP] } }))
    api.createSession.mockResolvedValue({ id: 33 })
    api.setCookPlanDone.mockResolvedValue({})
    renderHome()
    const cook = await screen.findByTestId('home-cookplan')
    expect(within(cook).getByText('Vandaag koken & preppen')).toBeInTheDocument()
    expect(within(cook).getByText('Vanavond eten: M 1¾ · R 1½')).toBeInTheDocument()
    expect(within(cook).getByText('Over: ¼')).toBeInTheDocument()
    expect(within(cook).getByText(/10 porties/)).toBeInTheDocument()
    expect(within(cook).getByRole('link', { name: 'Chili con carne met rijst' })).toHaveAttribute('href', '/recipes/9')

    const prep = screen.getByTestId('home-prep')
    expect(within(prep).getByText('Klaarzetten voor morgen')).toBeInTheDocument()
    expect(within(prep).getByRole('checkbox', { name: 'Klaar' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByTestId('cook-moment-2').className).toContain('opacity-50')

    await user.click(within(cook).getByRole('checkbox', { name: 'Klaar' }))
    expect(api.setCookPlanDone).toHaveBeenCalledWith(1, true, localStorage.getItem('receptapp_user') ?? null)

    await user.click(within(cook).getByRole('button', { name: /Start koken/ }))
    expect(await screen.findByText('KOOKMODUS')).toBeInTheDocument()
  })
})

describe('Home quick rating and per-person menu', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.setItem('receptapp_user', 'rachel')
  })

  it('rates a lunch with one tap and hides a snack with the cross', async () => {
    const user = userEvent.setup()
    api.getHome.mockResolvedValue(makeHome())
    api.getQuickRatings.mockResolvedValue({ items: [
      { datum: '2026-11-28', vak: 'lunch', recept_id: 3, recept: 'Wrap', vorige_beoordeling: null },
      { datum: '2026-11-28', vak: 'snack', recept_id: 4, recept: 'Yoghurt', vorige_beoordeling: 4 },
    ] })
    api.quickRate.mockResolvedValue({ sessie_id: 9 })
    api.hideQuickRating.mockResolvedValue({ verborgen: true })
    renderHome()
    const lunch = await screen.findByTestId('quick-lunch')
    expect(api.getQuickRatings).toHaveBeenCalledWith('rachel')
    await user.click(within(lunch).getAllByRole('button')[3]) // fourth star
    expect(api.quickRate).toHaveBeenCalledWith({ persoon: 'rachel', recept_id: 3, datum: '2026-11-28', vak: 'lunch', sterren: 4 })
    expect(await within(lunch).findByText('Opgeslagen')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Verberg snack' }))
    expect(api.hideQuickRating).toHaveBeenCalledWith('rachel', 'snack', '2026-11-28')
    await waitFor(() => expect(screen.queryByTestId('quick-snack')).not.toBeInTheDocument())
  })

  it('shows two dishes in one slot with names and the estimate line', async () => {
    const home = makeHome()
    home.menu.vakken[1] = {
      ...home.menu.vakken[1],
      personen: { michael: null, rachel: { soort: 'elders', naam: 'Uit eten' } },
      gerechten: [
        { soort: 'recept', naam: 'Pasta pesto', michael: 1.5, rachel: 0, personen: ['michael'] },
        { soort: 'elders', naam: 'Uit eten', michael: 0, rachel: 0, personen: ['rachel'], kcal_rachel: 900 },
      ],
    }
    home.menu.totalen = { michael: { kcal_geschat: 0, onbekend: [] }, rachel: { kcal_geschat: 900, onbekend: [] },
      tekst: 'Michael 400 kcal · Rachel 400 + ca. 900 geschat' }
    api.getHome.mockResolvedValue(home)
    api.getQuickRatings.mockResolvedValue({ items: [] })
    renderHome()
    const diner = await screen.findByTestId('today-diner')
    expect(within(diner).getByText('Elders: Uit eten')).toBeInTheDocument()
    expect(within(diner).getByText('Michael 1,5')).toBeInTheDocument()
    expect(screen.getByTestId('today-total-detail')).toHaveTextContent('Rachel 400 + ca. 900 geschat')
  })
})

describe('Nav and Meer', () => {
  beforeEach(() => api.getHome.mockResolvedValue(makeHome()))

  it('has four tabs in order', async () => {
    renderHome()
    const nav = screen.getByRole('navigation')
    expect(within(nav).getAllByRole('link').map(a => a.textContent)).toEqual(['Home', 'Planner', 'Fitness', 'Meer'])
  })

  it('Meer lists the pages', () => {
    renderHome('/meer')
    for (const label of ['Recepten', 'Instellingen', 'Boodschappen-catalogus', 'Afdelingen (looproute)', 'Punten-instellingen', 'Importeren']) {
      expect(screen.getByText(label)).toBeInTheDocument()
    }
  })
})
