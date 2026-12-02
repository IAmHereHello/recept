import { describe, it, expect } from 'vitest'
import {
  stepSegments, plainStepText, scaleText, parseAmount, renameTag, unknownTags, wordForms,
} from './stepIngredients'

const ings = [
  { name: 'koude boter', amount: '200', unit: 'g' },
  { name: 'ui', amount: '1', unit: 'stuks' },
  { name: 'tomaat', amount: '4', unit: '' },
  { name: 'tomatenpuree', amount: '1', unit: 'el' },
  { name: 'peper', amount: '', unit: '' },
  { name: 'kipfilet in blokjes', amount: '300', unit: 'g' },
  { name: 'zout', amount: 'naar smaak', unit: '' },
]

const shown = segs => segs.map(s => (s.type === 'text' ? s.text : `[${s.text}${s.quantity ? ` (${s.quantity})` : ''}]`)).join('')

describe('stepSegments auto matching', () => {
  it('matches name parts and plurals', () => {
    expect(shown(stepSegments('Snipper de uien en smelt de boter.', ings)))
      .toBe('Snipper de [uien (1 stuks)] en smelt de [boter (200 g)].')
  })
  it('longest name wins and whole words only', () => {
    expect(shown(stepSegments('Roer de tomatenpuree door de tomaten.', ings)))
      .toBe('Roer de [tomatenpuree (1 el)] door de [tomaten (4)].')
    expect(shown(stepSegments('Voeg de paprikapeper toe.', ings))).toBe('Voeg de paprikapeper toe.')
  })
  it('one quantity per ingredient per step, no quantity when empty', () => {
    expect(shown(stepSegments('Ui erin, nog meer ui, peper erop.', ings)))
      .toBe('[Ui (1 stuks)] erin, nog meer ui, [peper] erop.')
  })
  it('descriptor after the noun', () => {
    expect(shown(stepSegments('Bak de kipfilet goudbruin.', ings))).toBe('Bak de [kipfilet (300 g)] goudbruin.')
  })
  it('scales numbers but not text', () => {
    expect(shown(stepSegments('Smelt de boter, voeg zout toe.', ings, 2.5)))
      .toBe('Smelt de [boter (500 g)], voeg [zout (naar smaak)] toe.')
  })
})

describe('tags', () => {
  it('uses tags only, with own amounts', () => {
    const t = 'Smelt @[koude boter|100 g] en voeg de ui toe met @[peper].'
    expect(shown(stepSegments(t, ings))).toBe('Smelt [koude boter (100 g)] en voeg de ui toe met [peper].')
    expect(shown(stepSegments(t, ings, 2))).toBe('Smelt [koude boter (200 g)] en voeg de ui toe met [peper].')
  })
  it('unknown tag shows plain name', () => {
    expect(shown(stepSegments('Voeg @[kaneel] toe.', ings))).toBe('Voeg kaneel toe.')
    expect(unknownTags([{ description: 'Voeg @[kaneel] en @[Ui] toe.' }], ings)).toEqual(['kaneel'])
  })
  it('plain text and rename', () => {
    expect(plainStepText('Voeg @[suiker|100 g] toe')).toBe('Voeg suiker toe')
    expect(renameTag('A @[Ui] b @[ui|2] c @[peper]', 'ui', 'rode ui')).toBe('A @[rode ui] b @[rode ui|2] c @[peper]')
  })
})

describe('amounts', () => {
  it('parses and scales', () => {
    expect(parseAmount('1/2')).toBe(0.5)
    expect(parseAmount('1½')).toBe(1.5)
    expect(parseAmount('0,5')).toBe(0.5)
    expect(parseAmount('2-3')).toBe(null)
    expect(scaleText('1', 2.5)).toBe('2½')
    expect(scaleText('2-3', 2)).toBe('2-3')
    expect(scaleText('100 g', 1.5)).toBe('150 g')
    expect(scaleText('0.3', 1)).toBe('0.3')
  })
  it('word forms', () => {
    expect(wordForms('tomaten')).toContain('tomaat')
    expect(wordForms('bonen')).toContain('boon')
    expect(wordForms('ei')).toContain('eieren')
    expect(wordForms('kip')).toContain('kippen')
  })
})
