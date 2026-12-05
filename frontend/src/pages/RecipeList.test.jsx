import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { RecipeList } from './RecipeList'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: { getRecipes: vi.fn(), unarchiveRecipe: vi.fn() },
}))

function renderList() {
  return render(
    <MemoryRouter>
      <RecipeList />
    </MemoryRouter>
  )
}

describe('RecipeList baking filter', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getRecipes.mockResolvedValue([])
  })

  it('requests recipes without a baking filter by default', async () => {
    renderList()
    await screen.findByText('Recepten')

    expect(api.getRecipes).toHaveBeenCalledWith({ vegetarian: null, baking: null, advent: null, difficulty: undefined })
  })

  it('toggles the baking filter on and off', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('Recepten')

    await user.click(screen.getByText('🍞 Bakken'))
    expect(api.getRecipes).toHaveBeenLastCalledWith({ vegetarian: null, baking: true, advent: null, difficulty: undefined })

    await user.click(screen.getByText('🍞 Bakken'))
    expect(api.getRecipes).toHaveBeenLastCalledWith({ vegetarian: null, baking: null, advent: null, difficulty: undefined })
  })

  it('shows archived recipes with "Toon archief" and restores one', async () => {
    const user = userEvent.setup()
    renderList()
    await screen.findByText('Recepten')
    api.getRecipes.mockResolvedValue([{ id: 4, name: 'Chili (uit de vriezer)', archived_at: '2026-12-10T10:00:00', tags: [] }])
    api.unarchiveRecipe.mockResolvedValue({})
    await user.click(screen.getByRole('button', { name: /Toon archief/ }))
    expect(api.getRecipes).toHaveBeenLastCalledWith({ vegetarian: null, baking: null, advent: null, difficulty: undefined, archived: true })
    await user.click(await screen.findByRole('button', { name: /Terugzetten/ }))
    expect(api.unarchiveRecipe).toHaveBeenCalledWith(4)
    expect(screen.queryByText('Chili (uit de vriezer)')).not.toBeInTheDocument()
  })
})
