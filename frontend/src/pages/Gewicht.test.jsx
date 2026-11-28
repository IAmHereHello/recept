import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Gewicht, parseKg, localTodayISO } from './Gewicht'
import { api } from '../lib/api'
import { setUser } from '../lib/user'

vi.mock('../lib/api', () => ({
  api: {
    getWeightOverview: vi.fn(),
    updateWeightProfile: vi.fn(),
    addWeight: vi.fn(),
    updateWeight: vi.fn(),
    deleteWeight: vi.fn(),
  },
}))

const emptyStats = {
  start_weight_kg: null, start_date: null, current_weight_kg: null, current_date: null,
  goal_weight_kg: null, to_go_kg: null, total_change_kg: null, pace_kg_per_week_4w: null,
  trend_kg_per_week_8w: null, trend_line: null, measurement_count: 0, bmi: null,
}
const emptyProfile = {
  height_cm: null, birth_year: null, age: null, sex: null, activity_level: null,
  goal_weight_kg: null, kcal_target: null, kcal_target_note: null, kcal_target_updated_at: null,
}

function overview({ michael = {}, rachel = {} } = {}) {
  const mk = (person, name, extra) => ({
    person, name, profile: { ...emptyProfile, ...(extra.profile || {}) },
    weighed_this_week: false, this_week_measurement: null,
    stats: { ...emptyStats, ...(extra.stats || {}) }, measurements: [],
    ...extra, ...(extra.profile ? { profile: { ...emptyProfile, ...extra.profile } } : {}),
    ...(extra.stats ? { stats: { ...emptyStats, ...extra.stats } } : {}),
  })
  return {
    today: '2026-11-28', current_week: { start: '2026-11-22', end: '2026-11-28' },
    people: [mk('michael', 'Michael', michael), mk('rachel', 'Rachel', rachel)],
  }
}

function renderPage() {
  return render(<MemoryRouter><Gewicht /></MemoryRouter>)
}

describe('Gewicht', () => {
  beforeEach(() => {
    localStorage.clear()
    setUser('michael')
    vi.clearAllMocks()
    vi.restoreAllMocks()
  })

  it('parses Dutch decimal commas and rounds to one decimal', () => {
    expect(parseKg('82,46')).toBe(82.5)
    expect(parseKg('82.4')).toBe(82.4)
    expect(parseKg('abc')).toBe(null)
    expect(localTodayISO()).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it('shows the not-weighed signal per person and stats', async () => {
    const m = { id: 1, measured_on: '2026-11-28', week_start: '2026-11-22', weight_kg: 91 }
    api.getWeightOverview.mockResolvedValue(overview({
      michael: {
        weighed_this_week: true, this_week_measurement: m,
        measurements: [{ id: 0, measured_on: '2026-11-21', week_start: '2026-11-15', weight_kg: 92 }, m],
        profile: { goal_weight_kg: 85, kcal_target: 2100 },
        stats: { start_weight_kg: 92, start_date: '2026-11-21', current_weight_kg: 91, current_date: '2026-11-28', to_go_kg: 6, pace_kg_per_week_4w: -1,
          trend_line: { from_date: '2026-11-21', from_kg: 92, to_date: '2026-11-28', to_kg: 91 } },
      },
    }))
    renderPage()
    expect(await screen.findByText(/Deze week gewogen/)).toBeInTheDocument()
    expect(screen.getAllByText('Deze week nog niet gewogen')).toHaveLength(1)
    expect(screen.getByText('6,0 kg')).toBeInTheDocument()
    expect(screen.getByText('-1,00 kg/wk')).toBeInTheDocument()
    expect(screen.getByText('2100 kcal')).toBeInTheDocument()
    expect(screen.getByTestId('trend-michael')).toBeInTheDocument()
  })

  it('rejects unrealistic weights client-side', async () => {
    api.getWeightOverview.mockResolvedValue(overview())
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /^Wegen$/ }))
    await userEvent.type(screen.getByLabelText('Gewicht (kg)'), '350')
    await userEvent.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(screen.getByText(/tussen 30 en 300 kg/)).toBeInTheDocument()
    expect(api.addWeight).not.toHaveBeenCalled()
  })

  it('asks before overwriting a measurement in the same week', async () => {
    api.getWeightOverview.mockResolvedValue(overview())
    const conflict = Object.assign(new Error('Er is deze week al een meting'), {
      status: 409, detail: { existing: { id: 5, measured_on: '2026-11-22', weight_kg: 92 } },
    })
    api.addWeight.mockRejectedValueOnce(conflict).mockResolvedValueOnce({ id: 5 })
    const confirmSpy = vi.spyOn(window, 'confirm')
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /^Wegen$/ }))
    await userEvent.type(screen.getByLabelText('Gewicht (kg)'), '91,4')
    await userEvent.click(screen.getByRole('button', { name: 'Opslaan' }))
    expect(await screen.findByText(/Overschrijven met 91,4 kg/)).toBeInTheDocument()
    expect(api.addWeight).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Ja, overschrijven' }))
    await waitFor(() => expect(api.addWeight).toHaveBeenCalledTimes(2))
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(api.addWeight).toHaveBeenLastCalledWith('michael', expect.objectContaining({ weight_kg: 91.4, overwrite: true }))
  })

  it('does not overwrite when the confirmation is cancelled', async () => {
    api.getWeightOverview.mockResolvedValue(overview())
    api.addWeight.mockRejectedValueOnce(Object.assign(new Error('x'), {
      status: 409, detail: { existing: { id: 5, measured_on: '2026-11-22', weight_kg: 92 } },
    }))
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /^Wegen$/ }))
    await userEvent.type(screen.getByLabelText('Gewicht (kg)'), '91')
    await userEvent.click(screen.getByRole('button', { name: 'Opslaan' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Annuleer' }))
    expect(screen.queryByText(/Overschrijven met/)).toBeNull()
    expect(api.addWeight).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText('Gewicht (kg)')).toBeInTheDocument()
  })

  it('deletes a measurement only after confirmation', async () => {
    api.getWeightOverview.mockResolvedValue(overview({
      rachel: { measurements: [{ id: 9, measured_on: '2026-11-21', week_start: '2026-11-15', weight_kg: 70 }] },
    }))
    api.deleteWeight.mockResolvedValue(null)
    const confirmSpy = vi.spyOn(window, 'confirm')
    renderPage()
    await userEvent.click(await screen.findByText('Alle metingen (1)'))
    await userEvent.click(screen.getByLabelText('Meting verwijderen'))
    await userEvent.click(screen.getByRole('button', { name: 'Annuleer' }))
    expect(api.deleteWeight).not.toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('Meting verwijderen'))
    await userEvent.click(screen.getByRole('button', { name: 'Ja, verwijder' }))
    await waitFor(() => expect(api.deleteWeight).toHaveBeenCalledWith(9))
    expect(confirmSpy).not.toHaveBeenCalled()
  })

  it('saves the profile', async () => {
    api.getWeightOverview.mockResolvedValue(overview())
    api.updateWeightProfile.mockResolvedValue({})
    renderPage()
    await userEvent.click(await screen.findByLabelText('Profiel Rachel'))
    await userEvent.type(screen.getByLabelText('Lengte (cm)'), '170')
    await userEvent.type(screen.getByLabelText('Doelgewicht (kg)'), '62,5')
    await userEvent.selectOptions(screen.getByLabelText('Activiteitsniveau'), 'licht_actief')
    await userEvent.click(screen.getByRole('button', { name: 'Opslaan' }))
    await waitFor(() => expect(api.updateWeightProfile).toHaveBeenCalledWith('rachel', expect.objectContaining({
      height_cm: 170, goal_weight_kg: 62.5, activity_level: 'licht_actief', kcal_target: null,
    })))
  })
})
