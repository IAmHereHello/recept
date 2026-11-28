import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Routes, Route } from 'react-router-dom'
import { RecipeDetail } from './RecipeDetail'
import { api } from '../lib/api'
import { setUser } from '../lib/user'

vi.mock('../lib/api', () => ({
  api: {
    getRecipe: vi.fn(),
    getSessions: vi.fn(),
    createSession: vi.fn(),
    rateSession: vi.fn(),
    deleteRating: vi.fn(),
    uploadPhoto: vi.fn(),
    deletePhoto: vi.fn(),
    deleteRecipe: vi.fn(),
    getRecipes: vi.fn(),
    createSessionGroup: vi.fn(),
    healthReview: vi.fn(),
    logMeal: vi.fn(),
    setSlot: vi.fn(),
    getPrintStatus: vi.fn(),
    printRecipe: vi.fn(),
  },
}))

const RECIPE = {
  id: 1, name: 'Pasta', description: '', cook_time: 30, difficulty: 'easy',
  cuisine_type: '', is_vegetarian: false, is_vegan: false, avg_rating: 4,
  ingredients: [], steps: [], cover_photo: null,
}

const SESSION = {
  id: 5, recipe_id: 1, cooked_at: '2026-01-01T10:00:00', notes: null, cooked_by: 'michael',
  ratings: [
    { id: 1, user: 'michael', stars: 4 },
    { id: 2, user: 'rachel', stars: 3.5 },
  ],
  photos: [],
}

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={['/recipes/1']}>
      <Routes>
        <Route path="/recipes/:id" element={<RecipeDetail />} />
      </Routes>
    </MemoryRouter>
  )
}

describe('RecipeDetail rating edit/delete', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    api.getRecipe.mockResolvedValue(RECIPE)
    api.getSessions.mockResolvedValue([SESSION])
  })

  it('shows the measured cook time (rounded, ~-prefixed) once there is cook history', async () => {
    api.getRecipe.mockResolvedValue({ ...RECIPE, cook_time: 45, prep_time: 20, typical_cook_seconds: 3000 })
    renderDetail()

    expect(await screen.findByText(/~50 min · 20 min actief/)).toBeInTheDocument()
    expect(screen.getByText(/recept: 45 min/)).toBeInTheDocument()
  })

  it('falls back to the authored time when there is no cook history', async () => {
    api.getRecipe.mockResolvedValue({ ...RECIPE, cook_time: 45, prep_time: null, typical_cook_seconds: null })
    renderDetail()

    expect(await screen.findByText('45 min')).toBeInTheDocument()
    expect(screen.queryByText(/Gemiddelde van jullie/)).not.toBeInTheDocument()
  })

  it('shows edit/delete icons only for the current user\'s own rating', async () => {
    setUser('michael')
    renderDetail()
    await screen.findByText('Pasta')

    const michaelRow = screen.getByText('michael').closest('div')
    const rachelRow = screen.getByText('rachel').closest('div')

    expect(within(michaelRow).getAllByRole('button').length).toBeGreaterThan(5) // stars + pencil + trash
    // Rachel's row has only the readonly star buttons, no pencil/trash affordance
    expect(within(rachelRow).queryAllByRole('button').length).toBe(5)
  })

  it('edits own rating and saves the new value', async () => {
    const user = userEvent.setup()
    setUser('michael')
    api.rateSession.mockResolvedValue({})
    renderDetail()
    await screen.findByText('Pasta')

    const michaelRow = screen.getByText('michael').closest('div')
    const buttons = within(michaelRow).getAllByRole('button')
    const pencilButton = buttons[buttons.length - 2] // pencil precedes trash
    await user.click(pencilButton)

    await screen.findByText('Opslaan')
    await user.click(screen.getByText('Opslaan'))

    expect(api.rateSession).toHaveBeenCalledWith(5, { user: 'michael', stars: 4 })
  })

  it('cancels an in-progress edit without saving', async () => {
    const user = userEvent.setup()
    setUser('michael')
    renderDetail()
    await screen.findByText('Pasta')

    const michaelRow = screen.getByText('michael').closest('div')
    const buttons = within(michaelRow).getAllByRole('button')
    await user.click(buttons[buttons.length - 2])

    await screen.findByText('Annuleren')
    await user.click(screen.getByText('Annuleren'))

    expect(screen.queryByText('Annuleren')).not.toBeInTheDocument()
    expect(api.rateSession).not.toHaveBeenCalled()
  })

  it('deletes own rating after confirmation', async () => {
    const user = userEvent.setup()
    setUser('michael')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    api.deleteRating.mockResolvedValue(undefined)
    renderDetail()
    await screen.findByText('Pasta')

    const michaelRow = screen.getByText('michael').closest('div')
    const buttons = within(michaelRow).getAllByRole('button')
    await user.click(buttons[buttons.length - 1]) // trash is last

    expect(api.deleteRating).toHaveBeenCalledWith(5, 'michael')
  })

  it('does not delete when the confirmation is declined', async () => {
    const user = userEvent.setup()
    setUser('michael')
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderDetail()
    await screen.findByText('Pasta')

    const michaelRow = screen.getByText('michael').closest('div')
    const buttons = within(michaelRow).getAllByRole('button')
    await user.click(buttons[buttons.length - 1])

    expect(api.deleteRating).not.toHaveBeenCalled()
  })
})

describe('RecipeDetail photo delete', () => {
  const SESSION_WITH_PHOTOS = {
    ...SESSION,
    photos: [
      { id: 10, file_path: '/uploads/mine.jpg', uploaded_by: 'michael' },
      { id: 11, file_path: '/uploads/theirs.jpg', uploaded_by: 'rachel' },
      { id: 12, file_path: '/uploads/unknown.jpg', uploaded_by: null },
    ],
  }

  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    api.getRecipe.mockResolvedValue(RECIPE)
    api.getSessions.mockResolvedValue([SESSION_WITH_PHOTOS])
  })

  it('only shows a delete affordance on photos uploaded by the current user', async () => {
    setUser('michael')
    const { container } = renderDetail()
    await screen.findByText('Pasta')

    const images = [...container.querySelectorAll('img[src*="/uploads/"]')]
    const mineWrapper = images.find(img => img.src.includes('mine.jpg')).closest('div')
    const theirsWrapper = images.find(img => img.src.includes('theirs.jpg')).closest('div')
    const unknownWrapper = images.find(img => img.src.includes('unknown.jpg')).closest('div')

    expect(within(mineWrapper).getByRole('button')).toBeInTheDocument()
    expect(within(theirsWrapper).queryByRole('button')).not.toBeInTheDocument()
    expect(within(unknownWrapper).queryByRole('button')).not.toBeInTheDocument()
  })

  it('deletes an own photo after confirmation', async () => {
    const user = userEvent.setup()
    setUser('michael')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    api.deletePhoto.mockResolvedValue(undefined)
    const { container } = renderDetail()
    await screen.findByText('Pasta')

    const images = [...container.querySelectorAll('img[src*="/uploads/"]')]
    const mineWrapper = images.find(img => img.src.includes('mine.jpg')).closest('div')
    await user.click(within(mineWrapper).getByRole('button'))

    expect(api.deletePhoto).toHaveBeenCalledWith(5, 10)
  })
})

describe('RecipeDetail "Kook samen met..." pairing', () => {
  const RECIPE_WITH_STEPS = {
    ...RECIPE,
    steps: [{ sort_order: 1, description: 'Verwarm de oven', track: 'main' }],
  }
  const OTHER_RECIPE = { id: 2, name: 'Flatbread', cover_photo: null, steps: [{ sort_order: 1, description: 'Kneed', track: 'main' }] }
  const NO_STEPS_RECIPE = { id: 3, name: 'Lege placeholder', cover_photo: null, steps: [] }

  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setUser('michael')
    api.getRecipe.mockResolvedValue(RECIPE_WITH_STEPS)
    api.getSessions.mockResolvedValue([])
  })

  it('opens the picker and lists other recipes, excluding this one and step-less ones', async () => {
    const user = userEvent.setup()
    api.getRecipes.mockResolvedValue([RECIPE_WITH_STEPS, OTHER_RECIPE, NO_STEPS_RECIPE])
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText('Kook samen met...'))

    expect(await screen.findByText('Flatbread')).toBeInTheDocument()
    expect(screen.queryByText('Lege placeholder')).not.toBeInTheDocument()
  })

  it('filters candidates by search text', async () => {
    const user = userEvent.setup()
    api.getRecipes.mockResolvedValue([RECIPE_WITH_STEPS, OTHER_RECIPE])
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText('Kook samen met...'))
    await screen.findByText('Flatbread')
    await user.type(screen.getByPlaceholderText('Zoek recept...'), 'zzz')

    expect(screen.queryByText('Flatbread')).not.toBeInTheDocument()
  })

  it('starts a paired session and navigates to this recipe\'s cook page', async () => {
    const user = userEvent.setup()
    api.getRecipes.mockResolvedValue([RECIPE_WITH_STEPS, OTHER_RECIPE])
    api.createSessionGroup.mockResolvedValue({
      group_id: 9,
      sessions: [{ id: 50, recipe_id: 2 }, { id: 51, recipe_id: 1 }],
    })
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText('Kook samen met...'))
    await user.click(await screen.findByText('Flatbread'))

    expect(api.createSessionGroup).toHaveBeenCalledWith([1, 2], 'michael')
  })

  it('shows an error message when pairing fails (e.g. already cooking)', async () => {
    const user = userEvent.setup()
    api.getRecipes.mockResolvedValue([RECIPE_WITH_STEPS, OTHER_RECIPE])
    api.createSessionGroup.mockRejectedValue(new Error('Er is al een kooksessie in uitvoering.'))
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText('Kook samen met...'))
    await user.click(await screen.findByText('Flatbread'))

    expect(await screen.findByText('Er is al een kooksessie in uitvoering.')).toBeInTheDocument()
  })

  it('disables the pairing button when this recipe has no main steps', async () => {
    api.getRecipe.mockResolvedValue(RECIPE) // steps: []
    renderDetail()
    await screen.findByText('Pasta')

    expect(screen.getByText('Kook samen met...').closest('button')).toBeDisabled()
  })
})

describe('RecipeDetail healthiness', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setUser('michael')
    api.getSessions.mockResolvedValue([])
  })

  it('shows the grade and expands rationale + tip', async () => {
    const user = userEvent.setup()
    api.getRecipe.mockResolvedValue({
      ...RECIPE, health_score: 72, health_grade: 'B',
      health_rationale: 'Veel groente, maar witte pasta.', health_tip: 'Kies volkoren.',
      health_scored_at: '2026-08-29T10:00:00+00:00',
    })
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText(/Gezondheid/))
    expect(screen.getByText('Veel groente, maar witte pasta.')).toBeInTheDocument()
    expect(screen.getByText('Kies volkoren.')).toBeInTheDocument()
  })

  it('runs a review on demand and shows the new score', async () => {
    const user = userEvent.setup()
    api.getRecipe.mockResolvedValue({ ...RECIPE, health_score: null, health_grade: null })
    api.healthReview.mockResolvedValue({ ...RECIPE, health_score: 88, health_grade: 'A', health_rationale: 'Top.' })
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText(/Gezondheid/))
    await user.click(screen.getByText('Gezondheid beoordelen'))

    expect(api.healthReview).toHaveBeenCalledWith('1')
    expect(await screen.findByText(/88\/100/)).toBeInTheDocument()
  })
})

describe('RecipeDetail retroactive meal log', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setUser('michael')
    api.getRecipe.mockResolvedValue(RECIPE)
    api.getSessions.mockResolvedValue([])
  })

  it('logs a past meal with the chosen date', async () => {
    const user = userEvent.setup()
    api.logMeal.mockResolvedValue({ plan_conflict: null })
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText(/Al gekookt/))
    const modal = (await screen.findByText(/Al gekookt — Pasta/)).closest('div.fixed')
    const dateInput = modal.querySelector('input[type="date"]')
    await user.clear(dateInput)
    await user.type(dateInput, '2026-08-20')
    await user.click(within(modal).getByText('Toevoegen'))

    expect(api.logMeal).toHaveBeenCalledWith(
      expect.objectContaining({ recipe_id: 1, cooked_at: '2026-08-20', cooked_by: 'michael' })
    )
  })

  it('shows the plan-conflict dialog when the day is taken', async () => {
    const user = userEvent.setup()
    api.logMeal.mockResolvedValue({
      plan_conflict: {
        week_start: '2026-08-17', day: 'thu',
        existing_recipe_id: 9, existing_recipe_name: 'Soep',
        cooked_recipe_id: 1, cooked_recipe_name: 'Pasta',
      },
    })
    renderDetail()
    await screen.findByText('Pasta')

    await user.click(screen.getByText(/Al gekookt/))
    const modal = (await screen.findByText(/Al gekookt — Pasta/)).closest('div.fixed')
    await user.click(within(modal).getByText('Toevoegen'))

    expect(await screen.findByText('Dag al gepland')).toBeInTheDocument()
    await user.click(screen.getByText('Vervangen'))
    expect(api.setSlot).toHaveBeenCalledWith('2026-08-17', 'thu', 'diner',
      expect.objectContaining({ recipe_id: 1 }))
  })
})

describe('RecipeDetail print button', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getRecipe.mockResolvedValue(RECIPE)
    api.getSessions.mockResolvedValue([])
    window.print = vi.fn()
  })

  it('prints directly on the Pi when a printer is set up, without a browser dialog', async () => {
    api.getPrintStatus.mockResolvedValue({ enabled: true, printer: 'recept-printer' })
    api.printRecipe.mockResolvedValue({ ok: true })
    renderDetail()
    await userEvent.click(await screen.findByRole('button', { name: 'Afdrukken' }))
    expect(await screen.findByText(/Naar de printer gestuurd/)).toBeInTheDocument()
    expect(api.printRecipe).toHaveBeenCalledWith('1')
    expect(window.print).not.toHaveBeenCalled()
  })

  it('falls back to the browser dialog with the recipe name as title when no printer is set up', async () => {
    api.getPrintStatus.mockResolvedValue({ enabled: false, printer: null })
    let titleDuringPrint
    window.print = vi.fn(() => { titleDuringPrint = document.title })
    document.title = 'ReceptApp'
    renderDetail()
    await userEvent.click(await screen.findByRole('button', { name: 'Afdrukken' }))
    await vi.waitFor(() => expect(window.print).toHaveBeenCalledOnce())
    expect(titleDuringPrint).toBe('Pasta')
    expect(screen.getByTestId('print-sheet')).toBeInTheDocument()
    window.dispatchEvent(new Event('afterprint'))
    await vi.waitFor(() => expect(screen.queryByTestId('print-sheet')).not.toBeInTheDocument())
    expect(document.title).toBe('ReceptApp')
    expect(api.printRecipe).not.toHaveBeenCalled()
  })

  it('shows the Pi error and offers the browser dialog instead', async () => {
    api.getPrintStatus.mockResolvedValue({ enabled: true, printer: 'recept-printer' })
    api.printRecipe.mockRejectedValue(new Error('De printer gaf een fout.'))
    renderDetail()
    await userEvent.click(await screen.findByRole('button', { name: 'Afdrukken' }))
    expect(await screen.findByText('De printer gaf een fout.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Via browser afdrukken' }))
    await vi.waitFor(() => expect(window.print).toHaveBeenCalledOnce())
  })
})
