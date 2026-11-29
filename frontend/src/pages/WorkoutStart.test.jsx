import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { WorkoutStart } from './WorkoutStart'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({ api: { getFitnessOverview: vi.fn(), getFitnessSchema: vi.fn(), startWorkout: vi.fn() } }))

const schemaFor = person => ({ schema: person === 'rachel' ? {
  id: 1, naam: 'Schema december', workouts: [
    { id: 21, code: 'A', naam: null, onderdelen: [{ id: 1, soort: 'kracht', naam: 'Leg press', sets: 3, herhalingen: '10-12' }] },
    { id: 22, code: 'B', naam: null, onderdelen: [{ id: 2, soort: 'cardio', naam: 'Fiets', minuten: 10 }] },
  ] } : null })

describe('WorkoutStart', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.setItem('receptapp_user', 'michael')
    api.getFitnessOverview.mockResolvedValue({ personen: [
      { persoon: 'michael', schema: null, volgende: null, lopend: null },
      { persoon: 'rachel', schema: { id: 1 }, volgende: { id: 22, code: 'B' }, lopend: null },
    ] })
    api.getFitnessSchema.mockImplementation(async p => schemaFor(p))
    api.startWorkout.mockResolvedValue({ id: 77 })
  })

  it('defaults to the device person, can switch person and starts the next workout', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/fitness/start']}>
        <Routes>
          <Route path="/fitness/start" element={<WorkoutStart />} />
          <Route path="/fitness/workout/:id" element={<div>LOG</div>} />
        </Routes>
      </MemoryRouter>
    )
    expect(await screen.findByText(/Michael heeft nog geen schema/)).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Rachel' }))
    expect(await screen.findByRole('radio', { name: /B/ })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText('Fiets')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Start workout B/ }))
    expect(api.startWorkout).toHaveBeenCalledWith('rachel', 22)
    expect(await screen.findByText('LOG')).toBeInTheDocument()
  })
})
