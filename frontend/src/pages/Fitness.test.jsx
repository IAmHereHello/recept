import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Fitness } from './Fitness'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({ api: { getHome: vi.fn(), getFitnessOverview: vi.fn() } }))

const home = {
  punten: { teamtotaal: 50, volgende_mijlpaal: null },
  fitness: { personen: [
    { persoon: 'michael', naam: 'Michael', huidig_kg: 90, laatste_weging: null, kwijt_kg: 0 },
    { persoon: 'rachel', naam: 'Rachel', huidig_kg: null, laatste_weging: null, kwijt_kg: null },
  ] },
}

describe('Fitness', () => {
  beforeEach(() => {
    api.getHome.mockResolvedValue(home)
    api.getFitnessOverview.mockResolvedValue({ personen: [
      { persoon: 'michael', naam: 'Michael', schema: null, volgende: null, lopend: null },
      { persoon: 'rachel', naam: 'Rachel', schema: { id: 1, naam: 'Schema december', workouts: [] },
        volgende: { id: 2, code: 'B', naam: 'Hele lichaam B', onderdelen: [{ soort: 'kracht', naam: 'Lat pulldown', kort: '3×8-12' }] },
        lopend: null },
    ] })
  })

  it('keeps weight and points and shows a routine card per person', async () => {
    render(<MemoryRouter><Fitness /></MemoryRouter>)
    expect(await screen.findByTestId('fitness-weight')).toBeInTheDocument()
    expect(screen.getByTestId('fitness-points')).toHaveTextContent('50')
    expect(screen.getByTestId('routine-michael')).toHaveTextContent('nog geen schema')
    expect(screen.getByTestId('routine-michael')).toHaveTextContent('Claude maakt het workoutschema')
    const r = screen.getByTestId('routine-rachel')
    expect(r).toHaveTextContent('Volgende: workout B')
    expect(r).toHaveTextContent('Lat pulldown')
    expect(within(r).getByRole('link', { name: /Start workout/ })).toHaveAttribute('href', '/fitness/start?persoon=rachel')
    expect(screen.getByTestId('fitness-history-link')).toHaveAttribute('href', '/fitness/geschiedenis')
    expect(screen.getByTestId('fitness-prefs-link')).toHaveAttribute('href', '/fitness/oefenvoorkeuren')
  })

  it('shows "Ga verder" for an open workout', async () => {
    api.getFitnessOverview.mockResolvedValue({ personen: [
      { persoon: 'michael', naam: 'Michael', schema: { id: 1, naam: 'S', workouts: [] },
        volgende: { id: 2, code: 'A', naam: null, onderdelen: [] }, lopend: { id: 8, code: 'A', sets_afgevinkt: 3, sets_totaal: 9 } },
      { persoon: 'rachel', naam: 'Rachel', schema: null, volgende: null, lopend: null },
    ] })
    render(<MemoryRouter><Fitness /></MemoryRouter>)
    const m = await screen.findByTestId('routine-michael')
    expect(within(m).getByRole('link', { name: /Ga verder met workout A/ })).toHaveAttribute('href', '/fitness/workout/8')
  })
})
