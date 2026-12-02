import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { useState } from 'react'
import { IngredientTagTextarea, tagOptions } from './IngredientTagTextarea'

function Harness({ onNew }) {
  const [v, setV] = useState('')
  return (
    <>
      <IngredientTagTextarea value={v} onChange={setV} recipeNames={['rode ui']} catalogNames={['ui', 'uienpoeder', 'boter']}
        onNewIngredient={onNew} aria-label="stap" />
      <output data-testid="val">{v}</output>
    </>
  )
}

describe('IngredientTagTextarea', () => {
  it('recipe names first, then catalog, then new', () => {
    expect(tagOptions('ui', ['rode ui'], ['ui', 'uienpoeder']).map(o => o.source)).toEqual(['recept', 'catalogus', 'catalogus'])
    expect(tagOptions('kaneel', [], ['ui']).map(o => o.source)).toEqual(['nieuw'])
  })

  it('inserts a tag and reports catalog picks as new ingredients', () => {
    const onNew = vi.fn()
    render(<Harness onNew={onNew} />)
    const ta = screen.getByLabelText('stap')
    fireEvent.change(ta, { target: { value: 'Bak de @bot', selectionStart: 11 } })
    fireEvent.mouseDown(screen.getByRole('option', { name: /boter/ }))
    expect(screen.getByTestId('val').textContent).toBe('Bak de @[boter] ')
    expect(onNew).toHaveBeenCalledWith('boter')
  })

  it('recipe ingredient pick does not add a new ingredient', () => {
    const onNew = vi.fn()
    render(<Harness onNew={onNew} />)
    const ta = screen.getByLabelText('stap')
    fireEvent.change(ta, { target: { value: 'Fruit @', selectionStart: 7 } })
    fireEvent.keyDown(ta, { key: 'Enter' })
    expect(screen.getByTestId('val').textContent).toBe('Fruit @[rode ui] ')
    expect(onNew).not.toHaveBeenCalled()
  })
})
