import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, within, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { WorkoutLog } from './WorkoutLog'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: {
    getWorkout: vi.fn(), updateWorkoutSet: vi.fn(), switchExercise: vi.fn(), updateWorkoutPart: vi.fn(),
    finishWorkout: vi.fn(), deleteWorkout: vi.fn(),
  },
}))

function makeSession(over = {}) {
  return {
    id: 5, persoon: 'rachel', naam_persoon: 'Rachel', status: 'bezig',
    schema: { id: 1, naam: 'Schema december' }, workout: { id: 2, code: 'A', naam: 'Hele lichaam A' },
    datum: '2026-12-02', gestart: '2026-12-02T17:00:00.000+00:00', afgerond: null, duur_min: null,
    sets_afgevinkt: 0, sets_totaal: 2, gedaan_vanaf: 1, punten_invoer_id: null,
    onderdelen: [
      { id: 10, soort: 'cardio', gepland: 'Fiets', naam: 'Fiets', gewisseld: false, duim: null, rol: 'warming-up',
        gepland_minuten: 10, minuten: 10, afstand: null, afgevinkt: false },
      { id: 11, soort: 'kracht', gepland: 'Leg press', naam: 'Leg press', gewisseld: false, duim: null,
        herhalingen: '10-12', rust: 90, alternatief_id: null, uitleg: 'Voeten op heupbreedte', video: 'https://x.nl/v',
        keuzes: [{ alternatief_id: null, naam: 'Leg press', gewicht: 40 }, { alternatief_id: 3, naam: 'Goblet squat', gewicht: 8 }],
        sets: [
          { id: 100, set: 1, gewicht: 40, herhalingen: 12, afgevinkt: false },
          { id: 101, set: 2, gewicht: 40, herhalingen: 12, afgevinkt: false },
        ] },
    ],
    ...over,
  }
}

function renderLog(path = '/fitness/workout/5') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/fitness/workout/:id" element={<WorkoutLog />} />
        <Route path="/fitness" element={<div>FITNESS</div>} />
      </Routes>
    </MemoryRouter>
  )
}

describe('WorkoutLog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    api.getWorkout.mockResolvedValue(makeSession())
    api.updateWorkoutSet.mockImplementation(async (id, data) => ({ id, ...data, sets_afgevinkt: data.afgevinkt ? 1 : 0, sets_totaal: 2 }))
    api.updateWorkoutPart.mockResolvedValue({})
  })
  afterEach(() => vi.useRealTimers())

  it('shows prefilled sets and steps weight by 0,5 kg, also for the later set with the same weight', async () => {
    const user = userEvent.setup()
    renderLog()
    const part = await screen.findByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: 'Gewicht set 1 omhoog' }))
    expect(api.updateWorkoutSet).toHaveBeenCalledWith(100, { gewicht: 40.5 })
    expect(api.updateWorkoutSet).toHaveBeenCalledWith(101, { gewicht: 40.5 })
    expect(within(part).getByLabelText('Gewicht set 2')).toHaveValue('40,5')
    await user.click(within(part).getByRole('button', { name: 'Herhalingen set 2 omlaag' }))
    expect(api.updateWorkoutSet).toHaveBeenCalledWith(101, { herhalingen: 11 })
  })

  it('ticking a set saves it and starts the rest timer, which can be skipped', async () => {
    const user = userEvent.setup()
    renderLog()
    const part = await screen.findByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: 'Set 1 afvinken' }))
    expect(api.updateWorkoutSet).toHaveBeenCalledWith(100, { afgevinkt: true, gewicht: 40, herhalingen: 12 })
    const timer = await screen.findByTestId('rest-timer')
    expect(timer).toHaveTextContent('1:30')
    expect(screen.getByTestId('set-progress')).toHaveTextContent('1/2')
    expect(JSON.parse(localStorage.getItem('receptapp_rest_5')).total).toBe(90)
    await user.click(screen.getByRole('button', { name: 'Overslaan' }))
    expect(screen.queryByTestId('rest-timer')).toBeNull()
    expect(localStorage.getItem('receptapp_rest_5')).toBeNull()
  })

  it('rest timer ends with a vibration when the phone allows it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const vibrate = vi.fn()
    Object.defineProperty(navigator, 'vibrate', { value: vibrate, configurable: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderLog()
    const part = await screen.findByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: 'Set 1 afvinken' }))
    await screen.findByTestId('rest-timer')
    await act(async () => { vi.advanceTimersByTime(91000) })
    expect(screen.queryByTestId('rest-timer')).toBeNull()
    expect(vibrate).toHaveBeenCalled()
    delete navigator.vibrate
  })

  it('restores a running rest timer after reopening', async () => {
    localStorage.setItem('receptapp_rest_5', JSON.stringify({ endsAt: Date.now() + 45000, total: 90, label: 'Leg press' }))
    renderLog()
    expect(await screen.findByTestId('rest-timer')).toHaveTextContent('Rust na Leg press')
  })

  it('switches to an alternative', async () => {
    const switched = makeSession()
    switched.onderdelen[1] = { ...switched.onderdelen[1], naam: 'Goblet squat', alternatief_id: 3, gewisseld: true,
      sets: switched.onderdelen[1].sets.map(s => ({ ...s, gewicht: 8 })) }
    api.switchExercise.mockResolvedValue(switched)
    const user = userEvent.setup()
    renderLog()
    const part = await screen.findByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: /Wissel/ }))
    await user.click(within(part).getByRole('button', { name: /Goblet squat/ }))
    expect(api.switchExercise).toHaveBeenCalledWith(11, 3)
    expect(await within(part).findByText('Goblet squat')).toBeInTheDocument()
    expect(within(part).getByText(/i\.p\.v\. Leg press/)).toBeInTheDocument()
    expect(within(part).getByLabelText('Gewicht set 1')).toHaveValue('8')
  })

  it('logs cardio minutes and ticks it', async () => {
    const user = userEvent.setup()
    renderLog()
    const part = await screen.findByTestId('part-Fiets')
    await user.click(within(part).getByRole('button', { name: 'Minuten omhoog' }))
    expect(api.updateWorkoutPart).toHaveBeenCalledWith(10, { minuten: 11 })
    await user.click(within(part).getByRole('button', { name: 'Fiets afvinken' }))
    expect(api.updateWorkoutPart).toHaveBeenCalledWith(10, { afgevinkt: true })
  })

  it('asks in the page before saving as not finished, then shows thumbs', async () => {
    api.finishWorkout.mockResolvedValueOnce({ bevestigen: true, sets_afgevinkt: 0, sets_totaal: 2, nodig: 1 })
    const finished = makeSession({ status: 'niet_afgemaakt', afgerond: '2026-12-02T18:00:00.000+00:00', duur_min: 60 })
    api.finishWorkout.mockResolvedValueOnce({ bevestigen: false, sessie: finished, punten: { toegevoegd: false, uitleg: 'Niet afgemaakt: telt niet voor punten.' } })
    const user = userEvent.setup()
    renderLog()
    await user.click(await screen.findByRole('button', { name: 'Workout afronden' }))
    expect(api.finishWorkout).toHaveBeenCalledWith('5', false)
    expect(screen.getByTestId('finish-ask')).toHaveTextContent('0 van de 2 sets')
    await user.click(screen.getByRole('button', { name: 'Opslaan als niet afgemaakt' }))
    expect(api.finishWorkout).toHaveBeenLastCalledWith('5', true)
    expect(await screen.findByTestId('finished-header')).toHaveTextContent('Opgeslagen als niet afgemaakt')
    const part = screen.getByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: 'Duim omhoog' }))
    expect(api.updateWorkoutPart).toHaveBeenCalledWith(11, { duim: 'omhoog' })
  })

  it('a finished workout shows points and can be deleted after confirming in the page', async () => {
    api.getWorkout.mockResolvedValue(makeSession({ status: 'gedaan', punten_invoer_id: 7, afgerond: '2026-12-02T18:00:00.000+00:00', duur_min: 55 }))
    api.deleteWorkout.mockResolvedValue(null)
    const user = userEvent.setup()
    renderLog()
    expect(await screen.findByTestId('finished-header')).toHaveTextContent('Telt mee voor de punten')
    expect(screen.queryByRole('button', { name: 'Workout afronden' })).toBeNull()
    await user.click(screen.getByRole('button', { name: /Workout verwijderen/ }))
    expect(api.deleteWorkout).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Ja, verwijder' }))
    expect(api.deleteWorkout).toHaveBeenCalledWith('5')
  })

  it('shows a warning when saving fails', async () => {
    api.updateWorkoutSet.mockRejectedValueOnce(new Error('Failed to fetch'))
    const user = userEvent.setup()
    renderLog()
    const part = await screen.findByTestId('part-Leg press')
    await user.click(within(part).getByRole('button', { name: 'Herhalingen set 1 omhoog' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Niet opgeslagen')
  })
})
