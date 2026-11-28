import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { Planner } from './Planner'
import { api } from '../lib/api'

// jsdom's `navigator.share`/`navigator.clipboard` are read-only getters on
// Navigator.prototype, so they can't be reassigned directly. Stub the whole
// global with a prototype-linked object so unrelated navigator behavior
// (e.g. userEvent's userAgent checks) still falls through to the real one.
function stubNavigator({ share, clipboard } = {}) {
  vi.stubGlobal('navigator', Object.create(navigator, {
    share: { value: share, configurable: true },
    clipboard: { value: clipboard, configurable: true },
  }))
}

vi.mock('../lib/api', () => ({
  api: {
    getWeek: vi.fn(),
    getRecipes: vi.fn(),
    suggestWeek: vi.fn(),
    suggestDay: vi.fn(),
    setSlot: vi.fn(),
    clearSlot: vi.fn(),
    getGroceries: vi.fn(),
    addSideDish: vi.fn(),
    removeSideDish: vi.fn(),
    consumeFreezerItem: vi.fn(),
    logMeal: vi.fn(),
  },
}))

// The API week runs Sunday..Saturday; each day has four slots. Tests only
// fill the dinner slot: makeWeek({ mon: {...dinner entry} }).
const DAY_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
function makeWeek(dinners = {}, start = '2026-01-04') {
  const out = {}
  DAY_KEYS.forEach((day, i) => {
    const d = new Date(`${start}T12:00:00`)
    d.setDate(d.getDate() + i)
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    out[day] = { date: iso, ontbijt: null, lunch: null, diner: dinners[day] ?? null, snack: null }
  })
  return out
}
const EMPTY_WEEK = makeWeek()

function renderPlanner() {
  return render(
    <MemoryRouter>
      <Planner />
    </MemoryRouter>
  )
}

describe('Planner grocery share button', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
    api.getRecipes.mockResolvedValue([])
    api.getGroceries.mockResolvedValue({
      week_start: '2026-01-05',
      by_recipe: { Soup: [{ name: 'Tomato', amount: '2', unit: '' }] },
      items: [{ name: 'Tomato', quantity: '2', recipes: ['Soup'] }],
    })
    stubNavigator()
    vi.stubGlobal('isSecureContext', true)
    document.execCommand = vi.fn().mockReturnValue(false)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  async function openGroceryModal(user) {
    await screen.findByText('Maaltijdplanner')
    await user.click(screen.getByRole('button', { name: /Boodschappen/ }))
    await screen.findByText('Boodschappenlijst')
  }

  it('shows confirmation when navigator.share succeeds', async () => {
    const user = userEvent.setup()
    stubNavigator({ share: vi.fn().mockResolvedValue(undefined) })
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    expect(await screen.findByText('Gedeeld')).toBeInTheDocument()
  })

  it('silently does nothing when the user cancels the native share sheet', async () => {
    const user = userEvent.setup()
    const err = new Error('cancelled')
    err.name = 'AbortError'
    stubNavigator({ share: vi.fn().mockRejectedValue(err) })
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    await waitFor(() => expect(navigator.share).toHaveBeenCalled())
    expect(screen.queryByText('Delen mislukt')).not.toBeInTheDocument()
  })

  it('shows an error message when navigator.share fails for another reason', async () => {
    const user = userEvent.setup()
    stubNavigator({ share: vi.fn().mockRejectedValue(new Error('boom')) })
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    expect(await screen.findByText('Delen mislukt')).toBeInTheDocument()
  })

  it('falls back to clipboard and confirms when navigator.share is unavailable', async () => {
    const user = userEvent.setup()
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubNavigator({ clipboard: { writeText } })
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    expect(await screen.findByText('Gekopieerd naar klembord')).toBeInTheDocument()
    expect(writeText).toHaveBeenCalled()
  })

  it('falls back to execCommand copy on plain http, where navigator.clipboard is missing', async () => {
    const user = userEvent.setup()
    stubNavigator()
    vi.stubGlobal('isSecureContext', false)
    document.execCommand = vi.fn().mockReturnValue(true)
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    expect(await screen.findByText('Gekopieerd naar klembord')).toBeInTheDocument()
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })

  it('copies the combined list with the Kopieer button even when share is available', async () => {
    const user = userEvent.setup()
    const writeText = vi.fn().mockResolvedValue(undefined)
    const share = vi.fn()
    stubNavigator({ share, clipboard: { writeText } })
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Kopieer' }))

    expect(await screen.findByText('Gekopieerd naar klembord')).toBeInTheDocument()
    expect(writeText).toHaveBeenCalledWith('Boodschappen\n- 2 Tomato')
    expect(share).not.toHaveBeenCalled()
  })

  it('shows each combined ingredient once with the recipes it is for', async () => {
    const user = userEvent.setup()
    api.getGroceries.mockResolvedValue({
      week_start: '2026-01-05',
      by_recipe: {},
      items: [{ name: 'Gehakt', quantity: '1,25 kg', recipes: ['Chili', 'Lasagne'] }],
    })
    renderPlanner()
    await openGroceryModal(user)

    expect(screen.getByText('Gehakt')).toBeInTheDocument()
    expect(screen.getByText('1,25 kg')).toBeInTheDocument()
    expect(screen.getByText('Chili, Lasagne')).toBeInTheDocument()
  })

  it('shows an unsupported message when neither API is available', async () => {
    const user = userEvent.setup()
    // userEvent.setup() attaches its own clipboard stub to `navigator` as a
    // side effect, so (re-)stub after it runs to make sure both APIs are
    // genuinely absent for this assertion.
    stubNavigator()
    renderPlanner()
    await openGroceryModal(user)

    await user.click(screen.getByRole('button', { name: 'Deel' }))

    expect(await screen.findByText('Delen niet ondersteund op dit apparaat')).toBeInTheDocument()
  })
})

describe('Planner past days', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    // Only fake Date — leave real timers so testing-library's polling
    // (findBy/waitFor) keeps working normally.
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-07T12:00:00')) // Wednesday of the week starting Sunday 2026-01-04
    api.getWeek.mockResolvedValue(makeWeek({
      mon: { recipe_id: 1, locked: false },
      wed: { recipe_id: 2, locked: false },
    }))
    api.getRecipes.mockResolvedValue([
      { id: 1, name: 'Monday Dish' },
      { id: 2, name: 'Wednesday Dish' },
    ])
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('dims a past day, hides its edit affordances, but keeps the recipe link', async () => {
    renderPlanner()
    const mondayName = await screen.findByText('Monday Dish')
    const mondayCard = mondayName.closest('.rounded-xl')

    expect(mondayCard.className).toMatch(/opacity-50/)
    expect(within(mondayCard).queryByRole('button')).not.toBeInTheDocument() // no lock/clear icons
    expect(mondayName.closest('a')).toHaveAttribute('href', '/recipes/1')
  })

  it('does not dim today or future days and keeps their edit affordances', async () => {
    renderPlanner()
    const wedName = await screen.findByText('Wednesday Dish')
    const wedCard = wedName.closest('.rounded-xl')

    expect(wedCard.className).not.toMatch(/opacity-50/)
    expect(within(wedCard).getAllByRole('button').length).toBeGreaterThan(0) // lock + clear icons
  })

  it('offers "achteraf toevoegen" instead of "kies gerecht" for an empty past day', async () => {
    renderPlanner()
    await screen.findByText('Monday Dish')

    const tuesdayCard = screen.getByText('Dinsdag').closest('.rounded-xl')
    expect(within(tuesdayCard).getByText('Achteraf toevoegen')).toBeInTheDocument()
    expect(within(tuesdayCard).queryByText('+ Kies gerecht')).not.toBeInTheDocument()
  })

  it('logs a retroactive meal for a past day and refetches the week', async () => {
    api.logMeal.mockResolvedValue({ plan_conflict: null })
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Monday Dish')

    const tuesdayCard = screen.getByText('Dinsdag').closest('.rounded-xl')
    await user.click(within(tuesdayCard).getByText('Achteraf toevoegen'))
    const modal = (await screen.findByText('Wat hebben jullie gegeten? — Dinsdag')).closest('div.fixed')
    await user.click(within(modal).getByText('Monday Dish'))

    expect(api.logMeal).toHaveBeenCalledWith(
      expect.objectContaining({ recipe_id: 1, cooked_at: '2026-01-06' })
    )
  })
})

describe('Planner side dishes', () => {
  const RECIPES = [
    { id: 1, name: 'Main Course' },
    { id: 2, name: 'Focaccia', is_side_dish: true },
    { id: 3, name: 'Sourdough Bread', is_baking: true },
  ]

  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-05T12:00:00')) // Monday of the displayed week: only Sunday is past
    api.getWeek.mockResolvedValue(makeWeek({
      mon: { recipe_id: 1, locked: false, sides: [] },
    }))
    api.getRecipes.mockResolvedValue(RECIPES)
    api.setSlot.mockResolvedValue({})
    api.addSideDish.mockResolvedValue({})
    api.removeSideDish.mockResolvedValue(undefined)
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  function dayCard(labelText) {
    return screen.getByText(labelText).closest('.rounded-xl')
  }

  it('excludes side-dish and baking recipes from the main-dish picker', async () => {
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Main Course')

    await user.click(within(dayCard('Dinsdag')).getByText('+ Kies gerecht'))
    await screen.findByText('Kies gerecht — Dinsdag')

    expect(screen.queryByText('Focaccia')).not.toBeInTheDocument()
    expect(screen.queryByText('Sourdough Bread')).not.toBeInTheDocument()
  })

  it('restricts the side-dish picker to recipes flagged as a side dish', async () => {
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Main Course')

    await user.click(within(dayCard('Maandag')).getByText('+ Bijgerecht'))
    const heading = await screen.findByText('Kies bijgerecht — Maandag')
    const modal = heading.closest('.rounded-t-2xl')

    expect(within(modal).getByText('Focaccia')).toBeInTheDocument()
    expect(within(modal).queryByText('Main Course')).not.toBeInTheDocument()
    expect(within(modal).queryByText('Sourdough Bread')).not.toBeInTheDocument()
  })

  it('adds a side dish and renders it as a chip', async () => {
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Main Course')

    await user.click(within(dayCard('Maandag')).getByText('+ Bijgerecht'))
    await screen.findByText('Focaccia')
    await user.click(screen.getByText('Focaccia'))

    expect(api.addSideDish).toHaveBeenCalledWith('2026-01-04', 'mon', 'diner', 2)
    expect(await screen.findByText('Focaccia')).toBeInTheDocument()
  })

  it('removes a side dish chip', async () => {
    api.getWeek.mockResolvedValue(makeWeek({
      mon: { recipe_id: 1, locked: false, sides: [{ recipe_id: 2, recipe_name: 'Focaccia' }] },
    }))
    const user = userEvent.setup()
    renderPlanner()
    const chipText = await screen.findByText('Focaccia')
    const chip = chipText.closest('span')

    await user.click(within(chip).getByRole('button'))

    expect(api.removeSideDish).toHaveBeenCalledWith('2026-01-04', 'mon', 'diner', 2)
    await waitFor(() => expect(screen.queryByText('Focaccia')).not.toBeInTheDocument())
  })
})

describe('Planner freezer integration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-05T12:00:00')) // Monday of the displayed week: only Sunday is past
    api.getRecipes.mockResolvedValue([{ id: 1, name: 'Chili' }])
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('renders a freezer suggestion chip with the sky-blue style, distinct from a normal green suggestion', async () => {
    const user = userEvent.setup()
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
    api.suggestWeek.mockResolvedValue({
      mon: { id: 1, name: 'Chili', from_freezer: true, freezer_item_id: 99, portions_remaining: 2 },
      tue: null, wed: null, thu: null, fri: null, sat: null, sun: null,
    })
    renderPlanner()
    await screen.findByText('Maandag')

    await user.click(screen.getByRole('button', { name: /Suggesties/ }))

    const chip = await screen.findByText('❄️ Chili')
    expect(chip.className).toContain('bg-sky-50')
    expect(chip.className).not.toContain('bg-green-50')
  })

  it('applying a freezer suggestion sends freezer_item_id and shows the freezer badge afterwards', async () => {
    const user = userEvent.setup()
    api.getWeek
      .mockResolvedValueOnce(EMPTY_WEEK)
      .mockResolvedValueOnce(makeWeek({
        mon: {
          recipe_id: 1, locked: false, freezer_item_id: 99,
          freezer: { portions_remaining: 2, portions_total: 3, expires_at: '2026-01-15' },
        },
    }))
    api.suggestWeek.mockResolvedValue({
      mon: { id: 1, name: 'Chili', from_freezer: true, freezer_item_id: 99, portions_remaining: 2 },
      tue: null, wed: null, thu: null, fri: null, sat: null, sun: null,
    })
    api.setSlot.mockResolvedValue({})
    renderPlanner()
    await screen.findByText('Maandag')

    await user.click(screen.getByRole('button', { name: /Suggesties/ }))
    await user.click(await screen.findByText('❄️ Chili'))

    await waitFor(() => {
      expect(api.setSlot).toHaveBeenCalledWith('2026-01-04', 'mon', 'diner',
        expect.objectContaining({ recipe_id: 1, freezer_item_id: 99 }))
    })
    expect(await screen.findByText('Uit de vriezer')).toBeInTheDocument()
  })

  it('shows the "Gegeten" action for a freezer-linked day and consumes portions on confirm', async () => {
    const user = userEvent.setup()
    api.getWeek.mockResolvedValue(makeWeek({
      mon: {
        recipe_id: 1, locked: false, freezer_item_id: 99,
        freezer: { portions_remaining: 2, portions_total: 3, expires_at: '2026-01-15' },
      },
    }))
    api.consumeFreezerItem.mockResolvedValue(null) // fully consumed
    renderPlanner()
    await screen.findByText('Uit de vriezer')

    await user.click(screen.getByText('Gegeten'))
    const input = screen.getByRole('spinbutton')
    expect(input).toHaveValue(2) // prefilled with portions_remaining
    await user.click(screen.getByRole('button', { name: 'Bevestigen' }))

    await waitFor(() => {
      expect(api.consumeFreezerItem).toHaveBeenCalledWith(99, { portions: 2 })
    })
    await waitFor(() => expect(screen.queryByText('Uit de vriezer')).not.toBeInTheDocument())
  })

  it('regression: toggling lock on a freezer-linked day preserves freezer_item_id', async () => {
    const user = userEvent.setup()
    api.getWeek.mockResolvedValue(makeWeek({
      mon: {
        recipe_id: 1, locked: false, freezer_item_id: 99,
        freezer: { portions_remaining: 2, portions_total: 3, expires_at: '2026-01-15' },
      },
    }))
    api.setSlot.mockResolvedValue({})
    renderPlanner()
    const mondayCard = (await screen.findByText('Chili')).closest('.rounded-xl')

    const lockButton = within(mondayCard).getByTitle('Vastzetten')
    await user.click(lockButton)

    expect(api.setSlot).toHaveBeenCalledWith('2026-01-04', 'mon', 'diner',
      expect.objectContaining({ recipe_id: 1, locked: true, freezer_item_id: 99 }))
  })
})

describe('Planner suggestion health grade', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-05T12:00:00'))
    api.getRecipes.mockResolvedValue([{ id: 7, name: 'Bowl' }])
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the grade letter on the suggestion chip when the recipe is scored', async () => {
    const user = userEvent.setup()
    api.suggestWeek.mockResolvedValue({
      mon: { id: 7, name: 'Bowl', from_freezer: false, health_grade: 'A' },
      tue: null, wed: null, thu: null, fri: null, sat: null, sun: null,
    })
    renderPlanner()
    await screen.findByText('Maandag')

    await user.click(screen.getByRole('button', { name: /Suggesties/ }))

    const chip = (await screen.findByText(/Bowl/)).closest('button')
    expect(within(chip).getByText('A')).toBeInTheDocument()
  })
})

describe('Planner suggestion re-roll', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-05T12:00:00'))
    api.getRecipes.mockResolvedValue([{ id: 1, name: 'A' }, { id: 2, name: 'B' }])
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
  })
  afterEach(() => vi.useRealTimers())

  it('"Andere suggesties" re-requests excluding the recipes currently shown', async () => {
    const user = userEvent.setup()
    api.suggestWeek
      .mockResolvedValueOnce({ mon: { id: 1, name: 'A', from_freezer: false }, tue: null, wed: null, thu: null, fri: null, sat: null, sun: null })
      .mockResolvedValueOnce({ mon: { id: 2, name: 'B', from_freezer: false }, tue: null, wed: null, thu: null, fri: null, sat: null, sun: null })
    renderPlanner()
    await screen.findByText('Maandag')

    await user.click(screen.getByRole('button', { name: /Suggesties/ }))
    await screen.findByText(/✨ A/)
    await user.click(screen.getByRole('button', { name: /Andere suggesties/ }))

    expect(api.suggestWeek).toHaveBeenLastCalledWith('2026-01-04', false, [1])
    expect(await screen.findByText(/✨ B/)).toBeInTheDocument()
  })

  it('per-day 🔄 swaps a single day via suggestDay', async () => {
    const user = userEvent.setup()
    api.suggestWeek.mockResolvedValue({ mon: { id: 1, name: 'A', from_freezer: false }, tue: null, wed: null, thu: null, fri: null, sat: null, sun: null })
    api.suggestDay.mockResolvedValue({ id: 2, name: 'B', from_freezer: false })
    renderPlanner()
    await screen.findByText('Maandag')

    await user.click(screen.getByRole('button', { name: /Suggesties/ }))
    const monCard = (await screen.findByText(/✨ A/)).closest('.rounded-xl')
    await user.click(within(monCard).getByTitle('Andere suggestie voor deze dag'))

    expect(api.suggestDay).toHaveBeenCalledWith('2026-01-04', 'mon', false, [1])
    expect(await screen.findByText(/✨ B/)).toBeInTheDocument()
  })
})

describe('Planner slots and portions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-05T12:00:00'))
    api.getRecipes.mockResolvedValue([{ id: 1, name: 'Oats', tags: ['ontbijt'] }, { id: 2, name: 'Cake', is_baking: true }])
    api.setSlot.mockResolvedValue({})
  })
  afterEach(() => vi.useRealTimers())

  it('starts the week on Sunday and shows four slots per day', async () => {
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
    renderPlanner()
    const cards = (await screen.findAllByText(/^(Zondag|Maandag|Dinsdag|Woensdag|Donderdag|Vrijdag|Zaterdag)$/))
    expect(cards.map(c => c.textContent)).toEqual(['Zondag', 'Maandag', 'Dinsdag', 'Woensdag', 'Donderdag', 'Vrijdag', 'Zaterdag'])
    expect(api.getWeek).toHaveBeenCalledWith('2026-01-04')
    const monday = screen.getByText('Maandag').closest('.rounded-xl')
    for (const label of ['Ontbijt', 'Lunch', 'Diner', 'Snack']) expect(within(monday).getByText(label)).toBeInTheDocument()
  })

  it('saves a changed portion for Rachel', async () => {
    const week = EMPTY_WEEK
    api.getWeek.mockResolvedValue({
      ...week,
      mon: { ...week.mon, ontbijt: { recipe_id: 1, recipe_name: 'Oats', portions_michael: 1, portions_rachel: 1, locked: false, sides: [] } },
    })
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Oats')
    const slot = screen.getByTestId('slot-mon-ontbijt')
    const input = within(slot).getByLabelText('Porties Rachel')
    await user.clear(input)
    await user.type(input, '0,75')
    input.blur()
    await waitFor(() => expect(api.setSlot).toHaveBeenCalledWith('2026-01-04', 'mon', 'ontbijt',
      expect.objectContaining({ recipe_id: 1, portions_michael: 1, portions_rachel: 0.75 })))
  })

  it('allows a baking recipe for a snack slot', async () => {
    api.getWeek.mockResolvedValue(EMPTY_WEEK)
    const user = userEvent.setup()
    renderPlanner()
    await screen.findByText('Maandag')
    await user.click(within(screen.getByTestId('slot-mon-snack')).getByText('+ Kies'))
    const modal = (await screen.findByText('Kies snack — Maandag')).closest('.rounded-t-2xl')
    await user.click(within(modal).getByText('Cake'))
    expect(api.setSlot).toHaveBeenCalledWith('2026-01-04', 'mon', 'snack', expect.objectContaining({ recipe_id: 2 }))
  })
})
