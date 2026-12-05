import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Overzicht } from './Overzicht'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({ api: { getExport: vi.fn() } }))

const empty = (ws) => ({ week_start: ws, week_eind: ws, dagen: [], gegeten_en_beoordeeld: [] })

describe('Overzicht', () => {
  it('shows per-person deviations, freezer dishes without recipe and the freezer stock', async () => {
    api.getExport.mockResolvedValue({
      week: {
        week_start: '2026-11-29', week_eind: '2026-12-05', gegeten_en_beoordeeld: [],
        dagen: [{
          datum: '2026-11-30', dag: 'maandag',
          lunch: { recept: 'Bami', recept_id: null, vriezer_id: 4, michael: 1, rachel: 1, bijgerechten: [] },
          diner: {
            recept: 'Pasta', recept_id: 3, michael: 1.5, rachel: 0, bijgerechten: [],
            personen: { rachel: { soort: 'elders', label: 'Etentje', kcal: 900, geschat: true } },
          },
          ontbijt: null, snack: null,
          totaal: { kcal_michael: 1200, kcal_rachel: 500, eiwit_michael: 60, eiwit_rachel: 20, onvolledig: false },
          dagtotaal: {
            michael: { kcal_totaal: 1200, kcal_geschat: 0, onbekend: [] },
            rachel: { kcal_totaal: 1400, kcal_geschat: 900, onbekend: ['ontbijt'] },
          },
        }],
      },
      vorige_week: empty('2026-11-22'),
      voorkeuren: { niet_eten: [], geleerd: [] },
      recepten: [],
      vriezervoorraad: [{ id: 4, naam: 'Bami', hoeveelheid: 3, eenheid: 'portie', gereserveerd: 2, vrij: 1,
        houdbaar_tot: '2027-02-20', kcal_per_portie: 550, geschat: true }],
    })
    render(<MemoryRouter><Overzicht /></MemoryRouter>)
    expect(await screen.findByText('Rachel: elders: Etentje (ca. 900 kcal)')).toBeInTheDocument()
    expect(screen.getAllByText('Bami')[0].tagName).toBe('SPAN')  // no link to /recipes/null
    expect(screen.getByText(/R 1400 kcal \(waarvan 900 geschat\), onbekend: ontbijt/)).toBeInTheDocument()
    expect(screen.getByText(/2 ingepland, 1 vrij/)).toBeInTheDocument()
  })
})
