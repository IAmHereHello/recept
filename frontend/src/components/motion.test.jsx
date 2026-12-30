import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, act, fireEvent } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { ChevronDown, ChevronUp } from 'lucide-react'
import { EdgeGlow, ExpandingSearch, MorphText, Odometer, RingCheck, Spinner, Switch, SwapIcon } from './motion'
import { useBusyPhase, saveLabel, flyArc, genie } from '../lib/motion'

function fakeAnimationSupport({ reduce }) {
  Element.prototype.animate = vi.fn(() => ({ onfinish: null, oncancel: null }))
  window.matchMedia = vi.fn(q => ({ matches: reduce && q.includes('reduce'), addEventListener() {}, removeEventListener() {} }))
}

afterEach(() => {
  delete Element.prototype.animate
  delete window.matchMedia
  vi.useRealTimers()
})

describe('reduce motion', () => {
  it('the stylesheet switches every animation off for reduce-motion phones', () => {
    const css = readFileSync(resolve(__dirname, '../index.css'), 'utf8')
    const block = css.slice(css.indexOf('@media (prefers-reduced-motion: reduce)'))
    for (const sel of ['.stagger', '.morph-in', '.swap-in', '.switch.squash', '.pop-in', '.ring-check', '.xsearch', '.odo']) {
      expect(block).toContain(sel)
    }
  })

  it('text morph keeps no outgoing label on reduce-motion phones', () => {
    fakeAnimationSupport({ reduce: true })
    const { container, rerender } = render(<MorphText text="Opslaan" />)
    rerender(<MorphText text="Opslaan…" />)
    expect(container.querySelector('.morph-out')).toBeNull()
    expect(container.textContent).toBe('Opslaan…')
  })

  it('text morph blurs the old label out when motion is allowed', () => {
    vi.useFakeTimers()
    fakeAnimationSupport({ reduce: false })
    const { container, rerender } = render(<MorphText text="Opslaan" />)
    rerender(<MorphText text="Opgeslagen ✓" />)
    expect(container.querySelector('.morph-out').textContent).toBe('Opslaan')
    expect(container.querySelector('.morph-in').textContent).toBe('Opgeslagen ✓')
    act(() => vi.advanceTimersByTime(300))
    expect(container.querySelector('.morph-out')).toBeNull()
  })

  it('arc and genie do nothing on reduce-motion phones', async () => {
    fakeAnimationSupport({ reduce: true })
    const a = document.createElement('div'); const b = document.createElement('div')
    document.body.append(a, b)
    flyArc(a, b)
    await genie(a)
    expect(Element.prototype.animate).not.toHaveBeenCalled()
  })
})

describe('motion pieces', () => {
  it('odometer keeps the real number readable', () => {
    render(<p data-testid="n"><Odometer value="82,4 kg" /></p>)
    expect(screen.getByTestId('n')).toHaveTextContent('82,4 kg')
  })

  it('ring check reflects on/off', () => {
    const { container, rerender } = render(<RingCheck on={false} />)
    expect(container.querySelector('svg').dataset.on).toBe('false')
    rerender(<RingCheck on />)
    expect(container.querySelector('svg').dataset.on).toBe('true')
  })

  it('switch is still a labelled checkbox', () => {
    const onChange = vi.fn()
    render(<label><Switch checked={false} onChange={onChange} /> Vegetarisch</label>)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Vegetarisch' }))
    expect(onChange).toHaveBeenCalled()
  })

  it('icon swap shows the new icon', () => {
    const { container, rerender } = render(<SwapIcon icon={ChevronDown} size={16} />)
    rerender(<SwapIcon icon={ChevronUp} size={16} />)
    expect(container.querySelector('.lucide-chevron-up')).not.toBeNull()
  })

  it('search starts as a magnifier and opens on tap', () => {
    render(<ExpandingSearch value="" onChange={() => {}} placeholder="Zoek recept..." openLabel="Recept zoeken" />)
    const box = screen.getByPlaceholderText('Zoek recept...').parentElement
    expect(box.dataset.open).toBe('false')
    fireEvent.click(screen.getByRole('button', { name: 'Recept zoeken' }))
    expect(box.dataset.open).toBe('true')
  })

  it('search stays open while there is search text', () => {
    render(<ExpandingSearch value="pasta" onChange={() => {}} placeholder="Zoek recept..." />)
    expect(screen.getByPlaceholderText('Zoek recept...').parentElement.dataset.open).toBe('true')
  })

  it('edge glow shows while a spinner is on screen', () => {
    const { rerender } = render(<><EdgeGlow /><Spinner /></>)
    expect(screen.getByTestId('edge-glow')).toBeInTheDocument()
    rerender(<EdgeGlow />)
    expect(screen.queryByTestId('edge-glow')).toBeNull()
  })

  it('save label goes busy, then done or fail, then back', () => {
    vi.useFakeTimers()
    function Btn({ busy, failed }) { return <button>{saveLabel(useBusyPhase(busy, failed))}</button> }
    const { rerender } = render(<Btn busy={false} />)
    expect(screen.getByRole('button')).toHaveTextContent('Opslaan')
    rerender(<Btn busy />)
    expect(screen.getByRole('button')).toHaveTextContent('Opslaan…')
    rerender(<Btn busy={false} />)
    expect(screen.getByRole('button')).toHaveTextContent('Opgeslagen ✓')
    act(() => vi.advanceTimersByTime(1600))
    expect(screen.getByRole('button')).toHaveTextContent('Opslaan')
    rerender(<Btn busy />)
    rerender(<Btn busy={false} failed />)
    expect(screen.getByRole('button')).toHaveTextContent('Mislukt')
  })
})
